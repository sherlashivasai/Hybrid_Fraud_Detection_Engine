import sqlite3
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


Disposition = Literal["legitimate", "suspicious", "confirmed_fraud", "unresolved"]
Outcome = Literal["legitimate", "confirmed_fraud", "unresolved"]
Action = Literal["allow", "step_up", "review", "hold", "block", "quarantine"]


class AnalystDisposition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_id: str = Field(min_length=1)
    analyst_id: str = Field(min_length=1)
    disposition: Disposition
    rationale: str = Field(min_length=1, max_length=4000)
    override_action: Action | None = None


class VerifiedOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transaction_id: str = Field(min_length=1)
    outcome: Outcome
    source: str = Field(min_length=1)
    authorized_by: str = Field(min_length=1)
    observed_at: str = Field(min_length=1)
    evidence: str = Field(min_length=1, max_length=4000)

    @model_validator(mode="after")
    def confirmed_requires_authority(self):
        if self.outcome == "confirmed_fraud":
            if not self.source or not self.authorized_by:
                raise ValueError(
                    "Confirmed fraud requires a source and authorized reviewer"
                )
        return self


FEEDBACK_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS analyst_dispositions (
    transaction_id TEXT PRIMARY KEY,
    analyst_id TEXT NOT NULL,
    disposition TEXT NOT NULL,
    rationale TEXT NOT NULL,
    override_action TEXT,
    recorded_at TEXT NOT NULL,
    FOREIGN KEY (transaction_id) REFERENCES transactions(transaction_id)
);

CREATE TABLE IF NOT EXISTS verified_outcomes (
    transaction_id TEXT PRIMARY KEY,
    outcome TEXT NOT NULL,
    source TEXT NOT NULL,
    authorized_by TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    evidence TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    FOREIGN KEY (transaction_id) REFERENCES transactions(transaction_id)
);
"""


def initialize_feedback_schema(db_path: str | Path) -> dict[str, int]:
    db_path = Path(db_path)
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(FEEDBACK_SCHEMA_SQL)
        connection.commit()
        return {
            "analyst_dispositions": connection.execute(
                "SELECT count(*) FROM analyst_dispositions"
            ).fetchone()[0],
            "verified_outcomes": connection.execute(
                "SELECT count(*) FROM verified_outcomes"
            ).fetchone()[0],
        }
    finally:
        connection.close()


def capture_disposition(
    db_path: str | Path,
    disposition: AnalystDisposition,
) -> dict[str, str]:
    db_path = Path(db_path)
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(FEEDBACK_SCHEMA_SQL)
        connection.execute(
            "INSERT INTO analyst_dispositions "
            "(transaction_id, analyst_id, disposition, rationale, "
            "override_action, recorded_at) "
            "VALUES (?, ?, ?, ?, ?, datetime('now')) "
            "ON CONFLICT(transaction_id) DO UPDATE SET "
            "analyst_id = excluded.analyst_id, "
            "disposition = excluded.disposition, "
            "rationale = excluded.rationale, "
            "override_action = excluded.override_action, "
            "recorded_at = excluded.recorded_at",
            (
                disposition.transaction_id,
                disposition.analyst_id,
                disposition.disposition,
                disposition.rationale,
                disposition.override_action,
            ),
        )
        connection.commit()
        return {
            "transaction_id": disposition.transaction_id,
            "disposition": disposition.disposition,
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def capture_verified_outcome(
    db_path: str | Path,
    outcome: VerifiedOutcome,
) -> dict[str, str]:
    db_path = Path(db_path)
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(FEEDBACK_SCHEMA_SQL)
        connection.execute(
            "INSERT INTO verified_outcomes "
            "(transaction_id, outcome, source, authorized_by, observed_at, "
            "evidence, recorded_at) "
            "VALUES (?, ?, ?, ?, ?, ?, datetime('now')) "
            "ON CONFLICT(transaction_id) DO UPDATE SET "
            "outcome = excluded.outcome, "
            "source = excluded.source, "
            "authorized_by = excluded.authorized_by, "
            "observed_at = excluded.observed_at, "
            "evidence = excluded.evidence, "
            "recorded_at = excluded.recorded_at",
            (
                outcome.transaction_id,
                outcome.outcome,
                outcome.source,
                outcome.authorized_by,
                outcome.observed_at,
                outcome.evidence,
            ),
        )
        connection.commit()
        return {
            "transaction_id": outcome.transaction_id,
            "outcome": outcome.outcome,
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
