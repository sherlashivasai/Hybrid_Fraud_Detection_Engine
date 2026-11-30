import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.router import route_all_transactions, route_transaction


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "router.db"
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        connection.executescript(
            """
            CREATE TABLE transactions (
                transaction_id TEXT PRIMARY KEY
            );
            CREATE TABLE rule_evaluations (
                transaction_id TEXT PRIMARY KEY,
                rule_version TEXT,
                risk_status TEXT,
                action TEXT,
                bypass_normal_scoring INTEGER,
                findings TEXT
            );
            CREATE TABLE risk_scores (
                transaction_id TEXT PRIMARY KEY,
                scorer_version TEXT,
                risk_score INTEGER,
                data_coverage REAL,
                investigation_required INTEGER,
                bypassed_by_rule INTEGER,
                components TEXT
            );
            """
        )
        connection.commit()
        connection.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _add_transaction(self, transaction_id):
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "INSERT INTO transactions VALUES (?)",
            (transaction_id,),
        )
        connection.commit()
        connection.close()

    def test_hard_rule_cannot_be_overridden_by_score(self):
        self._add_transaction("TXN_HARD")
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        connection.execute(
            "INSERT INTO rule_evaluations VALUES "
            "(?,?,?,?,?,?)",
            (
                "TXN_HARD",
                "deterministic-1",
                "suspected_fraud",
                "quarantine",
                1,
                '[{"rule_id":"CONFLICTING_REPLAY_PAYLOAD"}]',
            ),
        )
        connection.execute(
            "INSERT INTO risk_scores VALUES (?,?,?,?,?,?,?)",
            (
                "TXN_HARD",
                "statistical-1",
                5,
                1.0,
                0,
                1,
                "[]",
            ),
        )
        connection.commit()
        decision = route_transaction(connection, "TXN_HARD")
        connection.close()
        self.assertEqual(decision.risk_status, "suspected_fraud")
        self.assertEqual(decision.action, "quarantine")
        self.assertEqual(decision.router_stage, "deterministic_terminal")

    def test_score_threshold_routes_to_review(self):
        self._add_transaction("TXN_SCORE")
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        connection.execute(
            "INSERT INTO rule_evaluations VALUES "
            "(?, ?, ?, ?, ?, ?)",
            (
                "TXN_SCORE",
                "deterministic-1",
                "not_flagged",
                "allow",
                0,
                "[]",
            ),
        )
        connection.execute(
            "INSERT INTO risk_scores VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "TXN_SCORE",
                "statistical-1",
                40,
                1.0,
                1,
                0,
                '[{"reason_code":"HIGH_24H_VELOCITY"}]',
            ),
        )
        connection.commit()
        decision = route_transaction(connection, "TXN_SCORE")
        connection.close()
        self.assertEqual(decision.risk_status, "suspected_fraud")
        self.assertEqual(decision.action, "review")
        self.assertIn("HIGH_24H_VELOCITY", decision.reason_codes)

    def test_missing_evidence_routes_to_unknown(self):
        self._add_transaction("TXN_ERROR")
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        decision = route_transaction(connection, "TXN_ERROR")
        connection.close()
        self.assertEqual(decision.risk_status, "unknown")
        self.assertEqual(decision.action, "quarantine")
        self.assertIn("ROUTER_MISSING_EVIDENCE", decision.reason_codes)

    def test_repeat_routing_is_idempotent(self):
        self._add_transaction("TXN_OK")
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "INSERT INTO rule_evaluations VALUES "
            "(?, ?, ?, ?, ?, ?)",
            ("TXN_OK", "deterministic-1", "not_flagged", "allow", 0, "[]"),
        )
        connection.execute(
            "INSERT INTO risk_scores VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("TXN_OK", "statistical-1", 10, 1.0, 0, 0, "[]"),
        )
        connection.commit()
        connection.close()

        first = route_all_transactions(self.db_path)
        second = route_all_transactions(self.db_path)
        connection = sqlite3.connect(self.db_path)
        counts = connection.execute(
            "SELECT count(*) FROM router_decisions"
        ).fetchone()[0]
        event_counts = connection.execute(
            "SELECT count(*) FROM router_events"
        ).fetchone()[0]
        connection.close()
        self.assertEqual(first, second)
        self.assertEqual(counts, 1)
        self.assertEqual(event_counts, 1)


if __name__ == "__main__":
    unittest.main()
