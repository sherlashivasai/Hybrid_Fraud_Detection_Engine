import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.statistical_scorer import (
    INVESTIGATION_THRESHOLD,
    _amount_component,
    _velocity_component,
    score_all_transactions,
    score_transaction,
)


class StatisticalScorerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "scores.db"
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
                customer_id TEXT PRIMARY KEY,
                kyc_status TEXT,
                is_politically_exposed INTEGER
            );
            CREATE TABLE transactions (
                transaction_id TEXT PRIMARY KEY,
                account_id TEXT,
                customer_id TEXT,
                amount_to_account_avg_ratio REAL,
                txn_count_last_24h INTEGER,
                is_new_device INTEGER,
                transaction_hour INTEGER,
                is_foreign_transaction INTEGER
            );
            CREATE TABLE rule_evaluations (
                transaction_id TEXT PRIMARY KEY,
                bypass_normal_scoring INTEGER NOT NULL
            );
            INSERT INTO customer_accounts VALUES
                ('ACC_1', 'CUST_1', 'ACTIVE'),
                ('ACC_2', 'CUST_2', 'DORMANT');
            INSERT INTO customer_info VALUES
                ('CUST_1', 'VERIFIED', 0),
                ('CUST_2', 'PENDING', 1);
            """
        )
        connection.commit()
        connection.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _insert_transaction(self, transaction_id, **changes):
        values = {
            "transaction_id": transaction_id,
            "account_id": "ACC_1",
            "customer_id": "CUST_1",
            "amount_to_account_avg_ratio": 1.0,
            "txn_count_last_24h": 0,
            "is_new_device": 0,
            "transaction_hour": 12,
            "is_foreign_transaction": 0,
        }
        values.update(changes)
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "INSERT INTO transactions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            tuple(values.values()),
        )
        connection.execute(
            "INSERT INTO rule_evaluations VALUES (?, 0)",
            (transaction_id,),
        )
        connection.commit()
        connection.close()

    def test_amount_and_velocity_boundaries(self):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT 10.0 AS amount_to_account_avg_ratio, "
            "4 AS txn_count_last_24h"
        ).fetchone()
        connection.close()
        amount = _amount_component(row)
        velocity = _velocity_component(row)
        self.assertEqual(amount.points, 35)
        self.assertEqual(velocity.points, 25)

    def test_missing_values_reduce_coverage_without_max_risk(self):
        self._insert_transaction(
            "TXN_MISSING",
            amount_to_account_avg_ratio=None,
            txn_count_last_24h=None,
        )
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT * FROM transactions WHERE transaction_id='TXN_MISSING'"
        ).fetchone()
        risk = score_transaction(connection, row)
        connection.close()
        self.assertEqual(risk.score, 0)
        self.assertLess(risk.data_coverage, 1.0)
        self.assertFalse(risk.investigation_required)

    def test_threshold_boundary_requires_investigation(self):
        self._insert_transaction(
            "TXN_HIGH",
            amount_to_account_avg_ratio=10.0,
            txn_count_last_24h=4,
            is_new_device=1,
            transaction_hour=2,
            is_foreign_transaction=1,
        )
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            "SELECT * FROM transactions WHERE transaction_id='TXN_HIGH'"
        ).fetchone()
        risk = score_transaction(connection, row)
        connection.close()
        self.assertGreaterEqual(risk.score, INVESTIGATION_THRESHOLD)
        self.assertTrue(risk.investigation_required)

    def test_bypass_and_persistence_are_deterministic(self):
        self._insert_transaction(
            "TXN_NORMAL",
            amount_to_account_avg_ratio=10.0,
            txn_count_last_24h=4,
        )
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "INSERT INTO transactions VALUES "
            "('TXN_BYPASS','ACC_2','CUST_2',10.0,4,1,2,1)"
        )
        connection.execute(
            "INSERT INTO rule_evaluations VALUES ('TXN_BYPASS', 1)"
        )
        connection.commit()
        connection.close()

        first = score_all_transactions(self.db_path)
        second = score_all_transactions(self.db_path)
        connection = sqlite3.connect(self.db_path)
        normal = connection.execute(
            "SELECT risk_score, investigation_required "
            "FROM risk_scores WHERE transaction_id='TXN_NORMAL'"
        ).fetchone()
        bypass = connection.execute(
            "SELECT risk_score, bypassed_by_rule "
            "FROM risk_scores WHERE transaction_id='TXN_BYPASS'"
        ).fetchone()
        connection.close()
        self.assertEqual(first, second)
        self.assertGreaterEqual(normal[0], INVESTIGATION_THRESHOLD)
        self.assertEqual(normal[1], 1)
        self.assertEqual(bypass, (0, 1))


if __name__ == "__main__":
    unittest.main()
