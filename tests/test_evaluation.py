import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.evaluation import (
    configure_controlled_rollout,
    run_evaluation,
)


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "evaluation.db"
        connection = sqlite3.connect(self.db_path)
        connection.executescript(
            """
            CREATE TABLE router_decisions (
                transaction_id TEXT PRIMARY KEY,
                risk_status TEXT
            );
            CREATE TABLE verified_outcomes (
                transaction_id TEXT PRIMARY KEY,
                outcome TEXT
            );
            """
        )
        connection.commit()
        connection.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_no_labels_remain_unavailable_and_shadow_is_default(self):
        result = run_evaluation(self.db_path)
        connection = sqlite3.connect(self.db_path)
        config = connection.execute(
            "SELECT mode, rollout_percent "
            "FROM rollout_config WHERE config_id=1"
        ).fetchone()
        run_status = connection.execute(
            "SELECT status, labeled_rows "
            "FROM evaluation_runs ORDER BY run_id DESC LIMIT 1"
        ).fetchone()
        connection.close()
        self.assertEqual(result["status"], "unavailable_no_labels")
        self.assertIsNone(result["precision"])
        self.assertEqual(config, ("shadow", 0))
        self.assertEqual(run_status, ("unavailable_no_labels", 0))

    def test_basic_precision_recall_metrics(self):
        connection = sqlite3.connect(self.db_path)
        connection.executemany(
            "INSERT INTO router_decisions VALUES (?, ?)",
            [
                ("TXN_TP", "suspected_fraud"),
                ("TXN_FP", "suspected_fraud"),
                ("TXN_TN", "not_flagged"),
                ("TXN_FN", "not_flagged"),
            ],
        )
        connection.executemany(
            "INSERT INTO verified_outcomes VALUES (?, ?)",
            [
                ("TXN_TP", "confirmed_fraud"),
                ("TXN_FP", "legitimate"),
                ("TXN_TN", "legitimate"),
                ("TXN_FN", "confirmed_fraud"),
            ],
        )
        connection.commit()
        connection.close()

        result = run_evaluation(self.db_path)
        self.assertEqual(result["labeled_rows"], 4)
        self.assertEqual(result["precision"], 0.5)
        self.assertEqual(result["recall"], 0.5)
        self.assertEqual(result["false_positive_rate"], 0.5)

    def test_controlled_rollout_is_blocked_without_enough_labels(self):
        with self.assertRaises(ValueError):
            configure_controlled_rollout(self.db_path, 10)

    def test_controlled_rollout_updates_only_with_evidence(self):
        connection = sqlite3.connect(self.db_path)
        connection.executemany(
            "INSERT INTO verified_outcomes VALUES (?, ?)",
            [
                *(("FRAUD_" + str(index), "confirmed_fraud") for index in range(10)),
                *(("LEGIT_" + str(index), "legitimate") for index in range(90)),
            ],
        )
        connection.commit()
        connection.close()
        result = configure_controlled_rollout(self.db_path, 25)
        connection = sqlite3.connect(self.db_path)
        config = connection.execute(
            "SELECT mode, rollout_percent "
            "FROM rollout_config WHERE config_id=1"
        ).fetchone()
        connection.close()
        self.assertEqual(result, {"mode": "controlled", "rollout_percent": 25})
        self.assertEqual(config, ("controlled", 25))


if __name__ == "__main__":
    unittest.main()
