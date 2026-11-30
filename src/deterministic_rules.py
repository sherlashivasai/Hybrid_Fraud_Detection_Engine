import json
import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable


RULE_VERSION = "deterministic-triage-1.0.0"


@dataclass(frozen=True)
class RuleFinding:
    rule_id: str
    severity: str
    evidence: dict
    status: str
    action: str
    bypass_normal_scoring: bool


@dataclass(frozen=True)
class RuleEvaluation:
    transaction_id: str
    rule_version: str
    status: str
    action: str
    bypass_normal_scoring: bool
    findings: tuple[RuleFinding, ...]


RULE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS rule_evaluations (
    transaction_id TEXT PRIMARY KEY,
    rule_version TEXT NOT NULL,
    risk_status TEXT NOT NULL,
    action TEXT NOT NULL,
    bypass_normal_scoring INTEGER NOT NULL,
    findings TEXT NOT NULL,
    evaluated_at TEXT NOT NULL,
    FOREIGN KEY (transaction_id) REFERENCES transactions(transaction_id)
);
"""


def _table_columns(connection: sqlite3.Connection, table_name: str) -> set[str]:
    return {
        row[1]
        for row in connection.execute(f'PRAGMA table_info("{table_name}")').fetchall()
    }


def evaluate_transaction(
    connection: sqlite3.Connection,
    transaction: sqlite3.Row,
) -> RuleEvaluation:
    findings: list[RuleFinding] = []
    transaction_id = transaction["transaction_id"]
    account_id = transaction["account_id"]
    customer_id = transaction["customer_id"]

    if not transaction_id or transaction_id == "NOT_PROVIDED":
        findings.append(
            RuleFinding(
                "MISSING_TRANSACTION_ID",
                "high",
                {"transaction_id": transaction_id},
                "unknown",
                "quarantine",
                True,
            )
        )
    if not account_id or account_id == "NOT_PROVIDED":
        findings.append(
            RuleFinding(
                "MISSING_ACCOUNT_ID",
                "high",
                {"account_id": account_id},
                "suspected_fraud",
                "quarantine",
                True,
            )
        )
    if not customer_id or customer_id == "NOT_PROVIDED":
        findings.append(
            RuleFinding(
                "MISSING_CUSTOMER_ID",
                "high",
                {"customer_id": customer_id},
                "suspected_fraud",
                "quarantine",
                True,
            )
        )

    account = None
    if account_id and account_id != "NOT_PROVIDED":
        account_columns = _table_columns(connection, "customer_accounts")
        selected_columns = ["customer_id"]
        if "account_status" in account_columns:
            selected_columns.append("account_status")
        account = connection.execute(
            f"SELECT {','.join(selected_columns)} "
            "FROM customer_accounts WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        if account is None:
            findings.append(
                RuleFinding(
                    "ACCOUNT_NOT_FOUND",
                    "high",
                    {"account_id": account_id},
                    "suspected_fraud",
                    "quarantine",
                    True,
                )
            )
        else:
            account_customer_id = account["customer_id"]
            if customer_id and customer_id != "NOT_PROVIDED":
                if account_customer_id != customer_id:
                    findings.append(
                        RuleFinding(
                            "ACCOUNT_CUSTOMER_MISMATCH",
                            "high",
                            {
                                "account_id": account_id,
                                "account_customer_id": account_customer_id,
                                "transaction_customer_id": customer_id,
                            },
                            "suspected_fraud",
                            "quarantine",
                            True,
                        )
                    )

            if "account_status" in account_columns:
                account_status = str(account["account_status"] or "").strip().upper()
                if account_status in {"DORMANT", "CLOSED", "FROZEN", "SUSPENDED"}:
                    findings.append(
                        RuleFinding(
                            "ACCOUNT_LIFECYCLE_RESTRICTION",
                            "medium",
                            {
                                "account_id": account_id,
                                "account_status": account_status,
                            },
                            "suspicious",
                            "review",
                            False,
                        )
                    )

    timestamp_status = transaction["transaction_timestamp_status"]
    if timestamp_status != "valid":
        findings.append(
            RuleFinding(
                "TIMESTAMP_INVALID",
                "medium",
                {
                    "transaction_timestamp_status": timestamp_status,
                    "transaction_timestamp_raw": transaction["transaction_timestamp_raw"],
                },
                "unknown",
                "quarantine",
                True,
            )
        )

    if transaction["amount"] is None:
        findings.append(
            RuleFinding(
                "AMOUNT_MISSING",
                "low",
                {"amount": None},
                "unknown",
                "review",
                False,
            )
        )
    elif float(transaction["amount"]) < 0:
        findings.append(
            RuleFinding(
                "NEGATIVE_AMOUNT",
                "medium",
                {"amount": transaction["amount"]},
                "suspicious",
                "review",
                False,
            )
        )

    if transaction["conflicting_payload"]:
        findings.append(
            RuleFinding(
                "CONFLICTING_REPLAY_PAYLOAD",
                "critical",
                {
                    "transaction_id": transaction_id,
                    "first_seen_batch_id": transaction["first_seen_batch_id"],
                    "duplicate_count": transaction["duplicate_count"],
                },
                "suspected_fraud",
                "quarantine",
                True,
            )
        )
    elif transaction["duplicate_count"]:
        findings.append(
            RuleFinding(
                "IDENTICAL_REPLAY",
                "low",
                {
                    "transaction_id": transaction_id,
                    "duplicate_count": transaction["duplicate_count"],
                },
                "not_flagged",
                "allow",
                False,
            )
        )

    if not findings:
        return RuleEvaluation(
            transaction_id,
            RULE_VERSION,
            "not_flagged",
            "allow",
            False,
            (),
        )

    severity_rank = {
        "low": 1,
        "medium": 2,
        "high": 3,
        "critical": 4,
    }
    ranked = max(
        findings,
        key=lambda finding: (
            severity_rank[finding.severity],
            1 if finding.bypass_normal_scoring else 0,
        ),
    )
    bypass = any(finding.bypass_normal_scoring for finding in findings)

    return RuleEvaluation(
        transaction_id,
        RULE_VERSION,
        ranked.status,
        ranked.action,
        bypass,
        tuple(findings),
    )


def evaluate_all_transactions(db_path: str | Path) -> dict[str, int]:
    db_path = Path(db_path)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(RULE_SCHEMA_SQL)

        transaction_columns = _table_columns(connection, "transactions")
        required = {
            "transaction_id",
            "account_id",
            "customer_id",
            "amount",
            "transaction_timestamp_status",
            "transaction_timestamp_raw",
            "duplicate_count",
            "conflicting_payload",
            "first_seen_batch_id",
        }
        missing = required - transaction_columns
        if missing:
            raise RuntimeError(
                "Transaction ingestion schema is missing columns: "
                + ", ".join(sorted(missing))
            )

        transaction_rows = connection.execute(
            "SELECT transaction_id, account_id, customer_id, amount, "
            "transaction_timestamp_status, transaction_timestamp_raw, "
            "duplicate_count, conflicting_payload, first_seen_batch_id "
            "FROM transactions"
        ).fetchall()

        evaluated = 0
        findings_count = 0
        for transaction in transaction_rows:
            evaluation = evaluate_transaction(connection, transaction)
            findings_count += len(evaluation.findings)
            connection.execute(
                "INSERT INTO rule_evaluations "
                "(transaction_id, rule_version, risk_status, action, "
                "bypass_normal_scoring, findings, evaluated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, datetime('now')) "
                "ON CONFLICT(transaction_id) DO UPDATE SET "
                "rule_version = excluded.rule_version, "
                "risk_status = excluded.risk_status, "
                "action = excluded.action, "
                "bypass_normal_scoring = excluded.bypass_normal_scoring, "
                "findings = excluded.findings, "
                "evaluated_at = excluded.evaluated_at",
                (
                    evaluation.transaction_id,
                    evaluation.rule_version,
                    evaluation.status,
                    evaluation.action,
                    int(evaluation.bypass_normal_scoring),
                    json.dumps([asdict(finding) for finding in evaluation.findings]),
                ),
            )
            evaluated += 1

        connection.commit()
        return {
            "evaluated": evaluated,
            "findings": findings_count,
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
