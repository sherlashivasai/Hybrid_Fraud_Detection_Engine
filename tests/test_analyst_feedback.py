import sqlite3
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from src.analyst_feedback import (
    AnalystDisposition,
    VerifiedOutcome,
    capture_disposition,
    capture_verified_outcome,
)


class AnalystFeedbackTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "feedback.db"
        connection = sqlite3.connect(self.db_path)
        connection.executescript(
            """
            CREATE TABLE transactions (
                transaction_id TEXT PRIMARY KEY
            );
            INSERT INTO transactions VALUES ('TXN_1');
            """
        )
        connection.commit()
        connection.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_disposition_is_persisted_and_idempotent(self):
        disposition = AnalystDisposition(
            transaction_id="TXN_1",
            analyst_id="ANALYST_1",
            disposition="suspicious",
            rationale="Velocity and amount both require review.",
            override_action="review",
        )
        first = capture_disposition(self.db_path, disposition)
        disposition_updated = disposition.model_copy(
            update={"disposition": "legitimate", "override_action": "allow"}
        )
        second = capture_disposition(self.db_path, disposition_updated)
        connection = sqlite3.connect(self.db_path)
        row = connection.execute(
            "SELECT disposition, override_action "
            "FROM analyst_dispositions WHERE transaction_id='TXN_1'"
        ).fetchone()
        count = connection.execute(
            "SELECT count(*) FROM analyst_dispositions"
        ).fetchone()[0]
        connection.close()
        self.assertEqual(first["disposition"], "suspicious")
        self.assertEqual(second["disposition"], "legitimate")
        self.assertEqual(row, ("legitimate", "allow"))
        self.assertEqual(count, 1)

    def test_confirmed_fraud_requires_provenance(self):
        with self.assertRaises(ValidationError):
            VerifiedOutcome(
                transaction_id="TXN_1",
                outcome="confirmed_fraud",
                source="",
                authorized_by="",
                observed_at="2026-11-30",
                evidence="Chargeback verified",
            )

    def test_authorized_confirmed_outcome_is_persisted_separately(self):
        outcome = VerifiedOutcome(
            transaction_id="TXN_1",
            outcome="confirmed_fraud",
            source="verified-chargeback",
            authorized_by="FRAUD_MANAGER_1",
            observed_at="2026-11-30",
            evidence="Chargeback and case evidence verified.",
        )
        result = capture_verified_outcome(self.db_path, outcome)
        disposition = AnalystDisposition(
            transaction_id="TXN_1",
            analyst_id="ANALYST_1",
            disposition="confirmed_fraud",
            rationale="Confirmed from governed outcome source.",
            override_action="hold",
        )
        capture_disposition(self.db_path, disposition)
        connection = sqlite3.connect(self.db_path)
        outcome_row = connection.execute(
            "SELECT outcome, source, authorized_by "
            "FROM verified_outcomes WHERE transaction_id='TXN_1'"
        ).fetchone()
        disposition_row = connection.execute(
            "SELECT disposition FROM analyst_dispositions "
            "WHERE transaction_id='TXN_1'"
        ).fetchone()
        connection.close()
        self.assertEqual(result["outcome"], "confirmed_fraud")
        self.assertEqual(
            outcome_row,
            ("confirmed_fraud", "verified-chargeback", "FRAUD_MANAGER_1"),
        )
        self.assertEqual(disposition_row, ("confirmed_fraud",))


if __name__ == "__main__":
    unittest.main()
