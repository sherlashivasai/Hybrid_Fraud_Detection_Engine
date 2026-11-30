import sqlite3
from pathlib import Path


EVALUATION_VERSION = "evaluation-1.0.0"


EVALUATION_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS evaluation_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    evaluation_version TEXT NOT NULL,
    status TEXT NOT NULL,
    labeled_rows INTEGER NOT NULL,
    confirmed_fraud_rows INTEGER NOT NULL,
    legitimate_rows INTEGER NOT NULL,
    true_positives INTEGER,
    false_positives INTEGER,
    true_negatives INTEGER,
    false_negatives INTEGER,
    precision REAL,
    recall REAL,
    false_positive_rate REAL,
    evaluated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rollout_config (
    config_id INTEGER PRIMARY KEY CHECK (config_id = 1),
    mode TEXT NOT NULL,
    score_threshold INTEGER NOT NULL,
    rollout_percent INTEGER NOT NULL,
    evaluation_version TEXT,
    updated_at TEXT NOT NULL
);

INSERT OR IGNORE INTO rollout_config
(config_id, mode, score_threshold, rollout_percent, evaluation_version, updated_at)
VALUES (1, 'shadow', 40, 0, 'disabled-until-evaluated', datetime('now'));
"""


def run_evaluation(db_path: str | Path) -> dict[str, int | float | str | None]:
    db_path = Path(db_path)
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(EVALUATION_SCHEMA_SQL)
        labeled = connection.execute(
            "SELECT transaction_id, outcome "
            "FROM verified_outcomes"
        ).fetchall()
        predicted_positive = {}
        for transaction_id, in connection.execute(
            "SELECT transaction_id FROM router_decisions "
            "WHERE risk_status = 'suspected_fraud'"
        ).fetchall():
            predicted_positive[transaction_id] = True

        tp = fp = tn = fn = 0
        confirmed = 0
        legitimate = 0
        for transaction_id, outcome in labeled:
            if outcome == "confirmed_fraud":
                confirmed += 1
                if predicted_positive.get(transaction_id):
                    tp += 1
                else:
                    fn += 1
            elif outcome == "legitimate":
                legitimate += 1
                if predicted_positive.get(transaction_id):
                    fp += 1
                else:
                    tn += 1

        labeled_count = len(labeled)
        if labeled_count == 0:
            status = "unavailable_no_labels"
            precision = recall = false_positive_rate = None
        else:
            status = "evaluated"
            precision = tp / (tp + fp) if tp + fp else 0.0
            recall = tp / (tp + fn) if tp + fn else 0.0
            false_positive_rate = fp / (fp + tn) if fp + tn else 0.0

        connection.execute(
            "INSERT INTO evaluation_runs "
            "(evaluation_version, status, labeled_rows, confirmed_fraud_rows, "
            "legitimate_rows, true_positives, false_positives, true_negatives, "
            "false_negatives, precision, recall, false_positive_rate, "
            "evaluated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))",
            (
                EVALUATION_VERSION,
                status,
                labeled_count,
                confirmed,
                legitimate,
                tp,
                fp,
                tn,
                fn,
                precision,
                recall,
                false_positive_rate,
            ),
        )
        connection.commit()
        return {
            "status": status,
            "labeled_rows": labeled_count,
            "confirmed_fraud_rows": confirmed,
            "legitimate_rows": legitimate,
            "precision": precision,
            "recall": recall,
            "false_positive_rate": false_positive_rate,
        }
    finally:
        connection.close()


def configure_controlled_rollout(
    db_path: str | Path,
    rollout_percent: int,
) -> dict[str, str | int]:
    if not 1 <= rollout_percent <= 100:
        raise ValueError("rollout_percent must be between 1 and 100")

    db_path = Path(db_path)
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(EVALUATION_SCHEMA_SQL)
        confirmed = connection.execute(
            "SELECT count(*) FROM verified_outcomes "
            "WHERE outcome = 'confirmed_fraud'"
        ).fetchone()[0]
        labeled = connection.execute(
            "SELECT count(*) FROM verified_outcomes"
        ).fetchone()[0]
        if confirmed < 10 or labeled < 100:
            raise ValueError(
                "Controlled rollout requires at least 100 labeled rows "
                "and 10 confirmed-fraud outcomes"
            )

        connection.execute(
            "UPDATE rollout_config SET "
            "mode = 'controlled', rollout_percent = ?, "
            "evaluation_version = ?, updated_at = datetime('now') "
            "WHERE config_id = 1",
            (rollout_percent, EVALUATION_VERSION),
        )
        connection.commit()
        return {
            "mode": "controlled",
            "rollout_percent": rollout_percent,
        }
    finally:
        connection.close()
