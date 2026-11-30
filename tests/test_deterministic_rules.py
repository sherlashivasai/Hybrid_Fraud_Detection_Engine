import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.deterministic_rules import (
    evaluate_all_transactions,
    evaluate_transaction,
)


class DeterministicRuleTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "rules.db"
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        connection.executescript(
            """
            CREATE TABLE customer_accounts (
                account_id TEXT PRIMARY KEY,
                customer_id TEXT,
                account_status TEXT
            );
            CREATE TABLE customer_info (
                customer_id TEXT PRIMARY KEY
            );
            CREATE TABLE transactions (
                transaction_id TEXT PRIMARY KEY,
                account_id TEXT,
                customer_id TEXT,
                amount REAL,
                transaction_timestamp_status TEXT,
                transaction_timestamp_raw TEXT,
                duplicate_count INTEGER,
                conflicting_payload INTEGER,
                first_seen_batch_id TEXT
            );
            INSERT INTO customer_accounts VALUES
                ('ACC_1', 'CUST_1', 'ACTIVE'),
                ('ACC_2', 'CUST_2', 'DORMANT');
            INSERT INTO customer_info VALUES ('CUST_1'), ('CUST_2');
            """
        )
        connection.commit()
        connection.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _transaction(self, **changes):
        values = {
            "transaction_id": "TXN_1",
            "account_id": "ACC_1",
            "customer_id": "CUST_1",
            "amount": 100.0,
            "transaction_timestamp_status": "valid",
            "transaction_timestamp_raw": None,
            "duplicate_count": 0,
            "conflicting_payload": 0,
            "first_seen_batch_id": None,
        }
        values.update(changes)
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT * FROM (SELECT ? AS transaction_id, ? AS account_id, "
            "? AS customer_id, ? AS amount, ? AS transaction_timestamp_status, "
            "? AS transaction_timestamp_raw, ? AS duplicate_count, "
            "? AS conflicting_payload, ? AS first_seen_batch_id)",
            tuple(values.values()),
        ).fetchone()
        connection.close()
        return row

    def test_non_match_allows_normal_scoring(self):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        evaluation = evaluate_transaction(connection, self._transaction())
        connection.close()
        self.assertEqual(evaluation.status, "not_flagged")
        self.assertEqual(evaluation.action, "allow")
        self.assertFalse(evaluation.bypass_normal_scoring)

    def test_conflicting_replay_quarantines_before_scoring(self):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        evaluation = evaluate_transaction(
            connection,
            self._transaction(
                duplicate_count=1,
                conflicting_payload=1,
                first_seen_batch_id="batch-1",
            ),
        )
        connection.close()
        rule_ids = {finding.rule_id for finding in evaluation.findings}
        self.assertIn("CONFLICTING_REPLAY_PAYLOAD", rule_ids)
        self.assertEqual(evaluation.status, "suspected_fraud")
        self.assertEqual(evaluation.action, "quarantine")
        self.assertTrue(evaluation.bypass_normal_scoring)

    def test_missing_account_mismatch_and_malformed_timestamp(self):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        evaluation = evaluate_transaction(
            connection,
            self._transaction(
                account_id="ACC_MISSING",
                transaction_timestamp_status="invalid",
                transaction_timestamp_raw="bad-date",
            ),
        )
        connection.close()
        rule_ids = {finding.rule_id for finding in evaluation.findings}
        self.assertIn("ACCOUNT_NOT_FOUND", rule_ids)
        self.assertIn("TIMESTAMP_INVALID", rule_ids)
        self.assertTrue(evaluation.bypass_normal_scoring)

    def test_account_customer_mismatch_is_quarantined(self):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        evaluation = evaluate_transaction(
            connection,
            self._transaction(customer_id="CUST_WRONG"),
        )
        connection.close()
        rule_ids = {finding.rule_id for finding in evaluation.findings}
        self.assertIn("ACCOUNT_CUSTOMER_MISMATCH", rule_ids)
        self.assertEqual(evaluation.action, "quarantine")

    def test_identical_replay_is_suppressed_and_persisted_once(self):
        connection = sqlite3.connect(self.db_path)
        connection.close()
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "INSERT INTO transactions VALUES "
            "('TXN_REPLAY','ACC_1','CUST_1',100.0,'valid',NULL,1,0,NULL)"
        )
        connection.commit()
        connection.close()

        result = evaluate_all_transactions(self.db_path)
        connection = sqlite3.connect(self.db_path)
        row = connection.execute(
            "SELECT risk_status, action, bypass_normal_scoring, findings "
            "FROM rule_evaluations WHERE transaction_id='TXN_REPLAY'"
        ).fetchone()
        connection.close()
        self.assertEqual(result["evaluated"], 1)
        self.assertIn("IDENTICAL_REPLAY", row[3])
        self.assertEqual(row[:3], ("not_flagged", "allow", 0))


if __name__ == "__main__":
    unittest.main()
