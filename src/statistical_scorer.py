import json
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path


SCORER_VERSION = "statistical-risk-1.0.0"
POLICY_VERSION = "routing-policy-1.0.0"
INVESTIGATION_THRESHOLD = 40


@dataclass(frozen=True)
class ScoreComponent:
    component: str
    points: int
    maximum: int
    evidence: dict
    available: bool
    reason_code: str | None


@dataclass(frozen=True)
class RiskScore:
    transaction_id: str
    scorer_version: str
    policy_version: str
    score: int
    data_coverage: float
    investigation_required: bool
    bypassed_by_rule: bool
    components: tuple[ScoreComponent, ...]


SCORE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS risk_scores (
    transaction_id TEXT PRIMARY KEY,
    scorer_version TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    risk_score INTEGER,
    data_coverage REAL NOT NULL,
    investigation_required INTEGER NOT NULL,
    bypassed_by_rule INTEGER NOT NULL,
    components TEXT NOT NULL,
    scored_at TEXT NOT NULL,
    FOREIGN KEY (transaction_id) REFERENCES transactions(transaction_id)
);
"""


def _amount_component(row: sqlite3.Row) -> ScoreComponent:
    ratio = row["amount_to_account_avg_ratio"]
    if ratio is None:
        return ScoreComponent(
            "amount_deviation", 0, 35, {"ratio": None}, False,
            "AMOUNT_RATIO_MISSING",
        )
    ratio = float(ratio)
    if ratio >= 10:
        points = 35
        reason = "AMOUNT_RATIO_EXTREME"
    elif ratio >= 4:
        points = 24
        reason = "AMOUNT_RATIO_VERY_HIGH"
    elif ratio >= 2:
        points = 12
        reason = "AMOUNT_RATIO_HIGH"
    else:
        points = 0
        reason = None
    return ScoreComponent(
        "amount_deviation",
        points,
        35,
        {"ratio": ratio},
        True,
        reason,
    )


def _velocity_component(row: sqlite3.Row) -> ScoreComponent:
    count = row["txn_count_last_24h"]
    if count is None:
        return ScoreComponent(
            "velocity", 0, 25, {"txn_count_last_24h": None}, False,
            "VELOCITY_MISSING",
        )
    count = int(count)
    if count >= 4:
        points = 25
        reason = "HIGH_24H_VELOCITY"
    elif count >= 2:
        points = 15
        reason = "ELEVATED_24H_VELOCITY"
    elif count == 1:
        points = 5
        reason = "SINGLE_RECENT_TRANSACTION"
    else:
        points = 0
        reason = None
    return ScoreComponent(
        "velocity",
        points,
        25,
        {"txn_count_last_24h": count},
        True,
        reason,
    )


def _device_context_component(row: sqlite3.Row) -> ScoreComponent:
    evidence = {
        "is_new_device": row["is_new_device"],
        "transaction_hour": row["transaction_hour"],
        "is_foreign_transaction": row["is_foreign_transaction"],
    }
    available_fields = sum(value is not None for value in evidence.values())
    points = 0
    reasons = []
    if row["is_new_device"] == 1:
        points += 12
        reasons.append("NEW_DEVICE")
    hour = row["transaction_hour"]
    if hour is not None and 1 <= int(hour) <= 4:
        points += 8
        reasons.append("OFF_HOURS")
    if row["is_foreign_transaction"] == 1:
        points += 5
        reasons.append("FOREIGN_TRANSACTION")
    points = min(points, 25)
    return ScoreComponent(
        "device_off_hour",
        points,
        25,
        evidence,
        available_fields > 0,
        "+".join(reasons) if reasons else None,
    )


def _compliance_context_component(
    row: sqlite3.Row,
    account_status: str | None,
    kyc_status: str | None,
    pep: int | None,
) -> ScoreComponent:
    evidence = {
        "account_status": account_status,
        "kyc_status": kyc_status,
        "is_politically_exposed": pep,
    }
    available_fields = sum(
        value is not None
        for value in (account_status, kyc_status, pep)
    )
    points = 0
    reasons = []
    if kyc_status and kyc_status.upper() not in {"VERIFIED", "NOT_PROVIDED"}:
        points += 5
        reasons.append("KYC_CONTEXT")
    if pep == 1:
        points += 5
        reasons.append("PEP_CONTEXT")
    if account_status and account_status.upper() in {
        "DORMANT",
        "CLOSED",
        "FROZEN",
        "SUSPENDED",
    }:
        points += 5
        reasons.append("RESTRICTED_ACCOUNT_CONTEXT")
    points = min(points, 15)
    return ScoreComponent(
        "compliance_context",
        points,
        15,
        evidence,
        available_fields > 0,
        "+".join(reasons) if reasons else None,
    )


def score_transaction(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
) -> RiskScore:
    account = connection.execute(
        "SELECT account_status FROM customer_accounts WHERE account_id = ?",
        (row["account_id"],),
    ).fetchone()
    customer = connection.execute(
        "SELECT kyc_status, is_politically_exposed "
        "FROM customer_info WHERE customer_id = ?",
        (row["customer_id"],),
    ).fetchone()
    account_status = account["account_status"] if account else None
    kyc_status = customer["kyc_status"] if customer else None
    pep = customer["is_politically_exposed"] if customer else None

    rule = connection.execute(
        "SELECT bypass_normal_scoring "
        "FROM rule_evaluations WHERE transaction_id = ?",
        (row["transaction_id"],),
    ).fetchone()
    bypassed = bool(rule and rule["bypass_normal_scoring"])

    components = (
        _amount_component(row),
        _velocity_component(row),
        _device_context_component(row),
        _compliance_context_component(
            row,
            account_status,
            kyc_status,
            pep,
        ),
    )
    coverage = sum(component.available for component in components) / 4
    if bypassed:
        score = 0
    else:
        score = min(100, sum(component.points for component in components))

    return RiskScore(
        transaction_id=row["transaction_id"],
        scorer_version=SCORER_VERSION,
        policy_version=POLICY_VERSION,
        score=score,
        data_coverage=round(coverage, 4),
        investigation_required=(
            not bypassed and score >= INVESTIGATION_THRESHOLD
        ),
        bypassed_by_rule=bypassed,
        components=components,
    )


def score_all_transactions(db_path: str | Path) -> dict[str, int]:
    db_path = Path(db_path)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(SCORE_SCHEMA_SQL)
        rows = connection.execute(
            "SELECT transaction_id, account_id, customer_id, "
            "amount_to_account_avg_ratio, txn_count_last_24h, "
            "is_new_device, transaction_hour, is_foreign_transaction "
            "FROM transactions"
        ).fetchall()

        evaluated = 0
        investigation_count = 0
        bypass_count = 0
        for row in rows:
            risk = score_transaction(connection, row)
            investigation_count += int(risk.investigation_required)
            bypass_count += int(risk.bypassed_by_rule)
            connection.execute(
                "INSERT INTO risk_scores "
                "(transaction_id, scorer_version, policy_version, risk_score, "
                "data_coverage, investigation_required, bypassed_by_rule, "
                "components, scored_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now')) "
                "ON CONFLICT(transaction_id) DO UPDATE SET "
                "scorer_version = excluded.scorer_version, "
                "policy_version = excluded.policy_version, "
                "risk_score = excluded.risk_score, "
                "data_coverage = excluded.data_coverage, "
                "investigation_required = excluded.investigation_required, "
                "bypassed_by_rule = excluded.bypassed_by_rule, "
                "components = excluded.components, "
                "scored_at = excluded.scored_at",
                (
                    risk.transaction_id,
                    risk.scorer_version,
                    risk.policy_version,
                    risk.score,
                    risk.data_coverage,
                    int(risk.investigation_required),
                    int(risk.bypassed_by_rule),
                    json.dumps(
                        [asdict(component) for component in risk.components],
                        sort_keys=True,
                    ),
                ),
            )
            evaluated += 1

        connection.commit()
        return {
            "evaluated": evaluated,
            "investigation_required": investigation_count,
            "bypassed_by_rule": bypass_count,
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
