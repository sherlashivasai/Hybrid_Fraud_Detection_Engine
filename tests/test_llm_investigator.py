import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.llm_investigator import (
    DEFAULT_OLLAMA_MODEL,
    _invoke_ollama,
    get_bounded_history,
    investigate_all_transactions,
)


class LLMInvestigatorTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "investigator.db"
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        connection.executescript(
            """
            CREATE TABLE transactions (
                transaction_id TEXT PRIMARY KEY,
                account_id TEXT,
                customer_id TEXT,
                transaction_timestamp TEXT,
                transaction_timestamp_status TEXT,
                amount REAL,
                currency TEXT,
                transaction_type TEXT,
                channel TEXT,
                status TEXT,
                merchant_category TEXT,
                is_new_device INTEGER,
                is_foreign_transaction INTEGER,
                transaction_hour INTEGER,
                enrichment_status TEXT,
                reason_codes TEXT
            );
            CREATE TABLE customer_accounts (
                account_id TEXT PRIMARY KEY,
                account_status TEXT,
                account_type TEXT,
                currency TEXT,
                current_balance REAL,
                overdraft_enabled TEXT,
                num_linked_devices INTEGER
            );
            CREATE TABLE customer_info (
                customer_id TEXT PRIMARY KEY,
                customer_segment TEXT,
                kyc_status TEXT,
                risk_rating TEXT,
                is_politically_exposed INTEGER
            );
            CREATE TABLE router_decisions (
                transaction_id TEXT PRIMARY KEY,
                action TEXT,
                reason_codes TEXT
            );
            CREATE TABLE rule_evaluations (
                transaction_id TEXT PRIMARY KEY,
                findings TEXT
            );
            CREATE TABLE risk_scores (
                transaction_id TEXT PRIMARY KEY,
                risk_score INTEGER,
                data_coverage REAL,
                components TEXT
            );
            INSERT INTO customer_accounts VALUES
                ('ACC_1','ACTIVE','SAVINGS','INR',1000.0,'N',1);
            INSERT INTO customer_info VALUES
                ('CUST_1','RETAIL','VERIFIED','LOW',0);
            INSERT INTO transactions VALUES
                ('TXN_1','ACC_1','CUST_1','2026-01-01 10:00','valid',
                 500.0,'INR','PAYMENT','MOBILE_APP','SUCCESS','P2P',
                 0,0,10,'ENRICHED','[]');
            INSERT INTO router_decisions VALUES
                ('TXN_1','review','["HIGH_24H_VELOCITY"]');
            INSERT INTO rule_evaluations VALUES
                ('TXN_1','[]');
            INSERT INTO risk_scores VALUES
                ('TXN_1',45,1.0,'[]');
            """
        )
        connection.commit()
        connection.close()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_bounded_history_is_read_only_and_row_limited(self):
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        history = get_bounded_history(connection, "ACC_1", limit=100)
        connection.close()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["amount"], 500.0)

    def test_valid_advisory_output_is_persisted(self):
        def invoke(prompt):
            return (
                '{"summary":"The transaction has elevated velocity.",'
                '"assessment":"needs_review",'
                '"confidence":"medium","recommendation":"review",'
                '"evidence_refs":["rule.HIGH_24H_VELOCITY"],'
                '"uncertainty":"No verified fraud label is available."}'
            )

        call_count = 0

        def counted_invoke(prompt):
            nonlocal call_count
            call_count += 1
            return invoke(prompt)

        first = investigate_all_transactions(self.db_path, counted_invoke)
        second = investigate_all_transactions(self.db_path, counted_invoke)
        connection = sqlite3.connect(self.db_path)
        row = connection.execute(
            "SELECT provider_status, recommendation, confidence, assessment "
            "FROM llm_investigations WHERE transaction_id='TXN_1'"
        ).fetchone()
        count = connection.execute(
            "SELECT count(*) FROM llm_investigations"
        ).fetchone()[0]
        connection.close()
        self.assertEqual(first["advisory"], 1)
        self.assertEqual(second["skipped_current"], 1)
        self.assertEqual(call_count, 1)
        self.assertEqual(row, ("advisory", "review", "medium", "needs_review"))
        self.assertEqual(count, 1)

    def test_invalid_output_routes_to_review(self):
        def invoke(prompt):
            return (
                '{"summary":"Unsupported evidence",'
                '"assessment":"likely_fraud","confidence":"high",'
                '"recommendation":"hold","evidence_refs":["forged"],'
                '"uncertainty":"Unknown source."}'
            )

        result = investigate_all_transactions(self.db_path, invoke)
        connection = sqlite3.connect(self.db_path)
        row = connection.execute(
            "SELECT provider_status, recommendation "
            "FROM llm_investigations WHERE transaction_id='TXN_1'"
        ).fetchone()
        connection.close()
        self.assertGreater(result["invalid"], 0)
        self.assertEqual(row, ("invalid_output", "review"))

    def test_provider_outage_routes_to_review(self):
        def invoke(prompt):
            raise RuntimeError("provider unavailable")

        result = investigate_all_transactions(self.db_path, invoke)
        connection = sqlite3.connect(self.db_path)
        row = connection.execute(
            "SELECT provider_status, recommendation "
            "FROM llm_investigations WHERE transaction_id='TXN_1'"
        ).fetchone()
        connection.close()
        self.assertGreater(result["unavailable"], 0)
        self.assertEqual(row, ("provider_unavailable", "review"))

    def test_quarantine_and_hold_cases_are_selected(self):
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "INSERT INTO transactions VALUES "
            "('TXN_Q','ACC_1','CUST_1','2026-01-02 10:00','valid',100,'INR',"
            "'PAYMENT','MOBILE_APP','SUCCESS','P2P',0,0,10,'ENRICHED','[]')"
        )
        connection.execute(
            "INSERT INTO transactions VALUES "
            "('TXN_H','ACC_1','CUST_1','2026-01-03 10:00','valid',100,'INR',"
            "'PAYMENT','MOBILE_APP','SUCCESS','P2P',0,0,10,'ENRICHED','[]')"
        )
        connection.execute(
            "INSERT INTO transactions VALUES "
            "('TXN_A','ACC_1','CUST_1','2026-01-04 10:00','valid',100,'INR',"
            "'PAYMENT','MOBILE_APP','SUCCESS','P2P',0,0,10,'ENRICHED','[]')"
        )
        connection.executemany(
            "INSERT INTO router_decisions VALUES (?, ?, ?)",
            [
                ("TXN_Q", "quarantine", '["ACCOUNT_NOT_FOUND"]'),
                ("TXN_H", "hold", '["POLICY_HOLD"]'),
                ("TXN_A", "allow", "[]"),
            ],
        )
        connection.executemany(
            "INSERT INTO rule_evaluations VALUES (?, ?)",
            [("TXN_Q", "[]"), ("TXN_H", "[]"), ("TXN_A", "[]")],
        )
        connection.executemany(
            "INSERT INTO risk_scores VALUES (?, ?, ?, ?)",
            [("TXN_Q", 0, 1.0, "[]"), ("TXN_H", 0, 1.0, "[]"),
             ("TXN_A", 0, 1.0, "[]")],
        )
        connection.commit()
        connection.close()

        result = investigate_all_transactions(
            self.db_path,
            lambda prompt: (
                '{"assessment":"needs_review","summary":"Review needed.",'
                '"confidence":"low","recommendation":"review",'
                '"evidence_refs":["transaction.amount"],'
                '"uncertainty":"Limited context."}'
            ),
        )
        connection = sqlite3.connect(self.db_path)
        ids = {
            row[0]
            for row in connection.execute(
                "SELECT transaction_id FROM llm_investigations"
            )
        }
        connection.close()
        self.assertEqual(result["target_cases"], 3)
        self.assertEqual(ids, {"TXN_1", "TXN_Q", "TXN_H"})

    def test_ollama_rejects_non_loopback_endpoint(self):
        with patch.dict(
            "os.environ",
            {"OLLAMA_BASE_URL": "https://example.invalid"},
        ):
            with self.assertRaises(ValueError):
                _invoke_ollama("synthetic test prompt")

    def test_default_model_is_local_model(self):
        self.assertEqual(DEFAULT_OLLAMA_MODEL, "gemma4:e2b")


if __name__ == "__main__":
    unittest.main()
