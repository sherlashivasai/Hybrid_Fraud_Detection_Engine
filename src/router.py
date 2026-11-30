import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path


ROUTER_VERSION = "router-1.0.0"
POLICY_VERSION = "routing-policy-1.0.0"


@dataclass(frozen=True)
class RouterDecision:
    decision_id: str
    transaction_id: str
    router_version: str
    router_stage: str
    risk_status: str
    action: str
    risk_score: int | None
    rule_version: str | None
    scorer_version: str | None
    reason_codes: tuple[str, ...]
    data_quality_flags: tuple[str, ...]


ROUTER_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS router_decisions (
    decision_id TEXT PRIMARY KEY,
    transaction_id TEXT NOT NULL UNIQUE,
    router_version TEXT NOT NULL,
    router_stage TEXT NOT NULL,
    risk_status TEXT NOT NULL,
    action TEXT NOT NULL,
    risk_score INTEGER,
    rule_version TEXT,
    scorer_version TEXT,
    reason_codes TEXT NOT NULL,
    data_quality_flags TEXT NOT NULL,
    decided_at TEXT NOT NULL,
    FOREIGN KEY (transaction_id) REFERENCES transactions(transaction_id)
);

CREATE TABLE IF NOT EXISTS router_events (
    event_id TEXT PRIMARY KEY,
    decision_id TEXT NOT NULL,
    transaction_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    outcome TEXT NOT NULL,
    detail TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    FOREIGN KEY (decision_id) REFERENCES router_decisions(decision_id),
    FOREIGN KEY (transaction_id) REFERENCES transactions(transaction_id)
);
"""


def route_transaction(
    connection: sqlite3.Connection,
    transaction_id: str,
) -> RouterDecision:
    rule = connection.execute(
        "SELECT rule_version, risk_status, action, bypass_normal_scoring, findings "
        "FROM rule_evaluations WHERE transaction_id = ?",
        (transaction_id,),
    ).fetchone()
    score = connection.execute(
        "SELECT scorer_version, risk_score, data_coverage, "
        "investigation_required, bypassed_by_rule, components "
        "FROM risk_scores WHERE transaction_id = ?",
        (transaction_id,),
    ).fetchone()

    reason_codes: list[str] = []
    data_quality_flags: list[str] = []
    rule_version = rule["rule_version"] if rule else None
    scorer_version = score["scorer_version"] if score else None
    risk_score = score["risk_score"] if score else None

    if rule:
        findings = json.loads(rule["findings"] or "[]")
        reason_codes.extend(
            finding["rule_id"]
            for finding in findings
        )
        data_quality_flags.extend(
            finding["rule_id"]
            for finding in findings
            if finding["rule_id"] in {
                "AMOUNT_MISSING",
                "TIMESTAMP_INVALID",
                "MISSING_TRANSACTION_ID",
                "MISSING_ACCOUNT_ID",
                "MISSING_CUSTOMER_ID",
            }
        )
    if score:
        components = json.loads(score["components"] or "[]")
        reason_codes.extend(
            component["reason_code"]
            for component in components
            if component["reason_code"]
        )

    if rule is None or score is None:
        risk_status = "unknown"
        action = "quarantine"
        router_stage = "error"
        reason_codes.append("ROUTER_MISSING_EVIDENCE")
    elif rule["bypass_normal_scoring"]:
        risk_status = rule["risk_status"]
        action = rule["action"]
        router_stage = "deterministic_terminal"
    elif rule["risk_status"] in {"unknown", "suspicious"}:
        risk_status = rule["risk_status"]
        action = rule["action"]
        router_stage = "deterministic_terminal"
    elif score["investigation_required"]:
        risk_status = "suspected_fraud"
        action = "review"
        router_stage = "statistical_investigation"
    else:
        risk_status = "not_flagged"
        action = "allow"
        router_stage = "statistical_terminal"

    unique_reasons = tuple(dict.fromkeys(reason_codes))
    unique_flags = tuple(dict.fromkeys(data_quality_flags))
    decision_seed = (
        f"{transaction_id}|{ROUTER_VERSION}|{POLICY_VERSION}|"
        f"{risk_status}|{action}|{risk_score}"
    )
    decision_id = "DEC_" + hashlib.sha256(
        decision_seed.encode("utf-8")
    ).hexdigest()[:20]

    return RouterDecision(
        decision_id,
        transaction_id,
        ROUTER_VERSION,
        router_stage,
        risk_status,
        action,
        risk_score,
        rule_version,
        scorer_version,
        unique_reasons,
        unique_flags,
    )


def route_all_transactions(db_path: str | Path) -> dict[str, int]:
    db_path = Path(db_path)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(ROUTER_SCHEMA_SQL)
        transaction_ids = [
            row["transaction_id"]
            for row in connection.execute(
                "SELECT transaction_id FROM transactions"
            ).fetchall()
        ]

        outcome_counts = {
            "allow": 0,
            "review": 0,
            "hold": 0,
            "quarantine": 0,
        }
        for transaction_id in transaction_ids:
            decision = route_transaction(connection, transaction_id)
            connection.execute(
                "INSERT INTO router_decisions "
                "(decision_id, transaction_id, router_version, router_stage, "
                "risk_status, action, risk_score, rule_version, scorer_version, "
                "reason_codes, data_quality_flags, decided_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now')) "
                "ON CONFLICT(transaction_id) DO UPDATE SET "
                "decision_id = excluded.decision_id, "
                "router_version = excluded.router_version, "
                "router_stage = excluded.router_stage, "
                "risk_status = excluded.risk_status, "
                "action = excluded.action, "
                "risk_score = excluded.risk_score, "
                "rule_version = excluded.rule_version, "
                "scorer_version = excluded.scorer_version, "
                "reason_codes = excluded.reason_codes, "
                "data_quality_flags = excluded.data_quality_flags, "
                "decided_at = excluded.decided_at",
                (
                    decision.decision_id,
                    decision.transaction_id,
                    decision.router_version,
                    decision.router_stage,
                    decision.risk_status,
                    decision.action,
                    decision.risk_score,
                    decision.rule_version,
                    decision.scorer_version,
                    json.dumps(decision.reason_codes),
                    json.dumps(decision.data_quality_flags),
                ),
            )

            event_id = hashlib.sha256(
                (
                    f"{decision.decision_id}|{decision.router_stage}|"
                    f"{decision.risk_status}|{decision.action}"
                ).encode("utf-8")
            ).hexdigest()
            connection.execute(
                "INSERT INTO router_events "
                "(event_id, decision_id, transaction_id, stage, outcome, "
                "detail, occurred_at) "
                "VALUES (?, ?, ?, ?, ?, ?, datetime('now')) "
                "ON CONFLICT(event_id) DO UPDATE SET "
                "detail = excluded.detail",
                (
                    event_id,
                    decision.decision_id,
                    decision.transaction_id,
                    decision.router_stage,
                    decision.risk_status,
                    json.dumps(
                        {
                            "action": decision.action,
                            "risk_score": decision.risk_score,
                            "reason_codes": decision.reason_codes,
                            "data_quality_flags": decision.data_quality_flags,
                        }
                    ),
                ),
            )
            if decision.action in outcome_counts:
                outcome_counts[decision.action] += 1

        connection.commit()
        return {
            "decisions": len(transaction_ids),
            **outcome_counts,
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
