import sqlite3
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src.transaction_ingestion import (
    ingest_transactions,
    normalize_bool,
    parse_timestamp,
)


class TransactionIngestionTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test.db"
        connection = sqlite3.connect(self.db_path)
        connection.executescript(
            """
            CREATE TABLE customer_accounts (
                account_id TEXT PRIMARY KEY,
                customer_id TEXT
            );
            CREATE TABLE customer_info (
                customer_id TEXT PRIMARY KEY
            );
            INSERT INTO customer_accounts VALUES ('ACC_1', 'CUST_1');
            INSERT INTO customer_info VALUES ('CUST_1');
            """
        )
        connection.commit()
        connection.close()

        self.csv_path = Path(self.temp_dir.name) / "transactions.csv"
        pd.DataFrame(
            [
                {
                    "transaction_id": "TXN_1",
                    "account_id": "ACC_1",
                    "customer_id": "CUST_1",
                    "transaction_timestamp": "29/07/2026 18:07",
                    "amount": "100.25",
                    "is_foreign_transaction": "yes",
                    "currency": "inr",
                },
                {
                    "transaction_id": "TXN_1",
                    "account_id": "ACC_1",
                    "customer_id": "CUST_1",
                    "transaction_timestamp": "NOT_AVAILABLE",
                    "amount": "",
                    "is_foreign_transaction": "no",
                    "currency": "INR",
                },
                {
                    "transaction_id": "TXN_2",
                    "account_id": "ACC_MISSING",
                    "customer_id": "CUST_2",
                    "transaction_timestamp": "2026-08-13 06:18:18",
                    "amount": "-5",
                    "is_foreign_transaction": "FALSE",
                    "currency": "INR",
                },
            ]
        ).to_csv(self.csv_path, index=False)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_timestamp_and_boolean_normalization(self):
        timestamp, status, raw = parse_timestamp("29/07/2026 18:07")
        self.assertIsNotNone(timestamp)
        self.assertEqual(status, "valid")
        self.assertIsNone(raw)
        self.assertEqual(normalize_bool("yes"), 1)
        self.assertEqual(normalize_bool("FALSE"), 0)
        self.assertIsNone(normalize_bool("NOT_AVAILABLE"))

    def test_import_is_idempotent_and_preserves_duplicates(self):
        first = ingest_transactions(self.csv_path, self.db_path)
        second = ingest_transactions(self.csv_path, self.db_path)
        self.assertEqual(first["staged_rows"], 3)
        self.assertEqual(first["canonical_rows"], 2)
        self.assertEqual(second["status"], "already_imported")

        connection = sqlite3.connect(self.db_path)
        duplicate = connection.execute(
            "SELECT duplicate_count, conflicting_payload "
            "FROM transactions WHERE transaction_id = 'TXN_1'"
        ).fetchone()
        reason_codes = connection.execute(
            "SELECT reason_codes FROM transaction_events "
            "WHERE transaction_id = 'TXN_2'"
        ).fetchone()[0]
        table_names = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        ]
        connection.close()

        self.assertEqual(duplicate, (1, 1))
        self.assertIn("ACCOUNT_NOT_FOUND", reason_codes)
        self.assertIn("customer_accounts", table_names)
        self.assertIn("customer_info", table_names)
        self.assertIn("transactions", table_names)

    def test_missing_account_and_timestamp_are_represented(self):
        ingest_transactions(self.csv_path, self.db_path)
        connection = sqlite3.connect(self.db_path)
        row = connection.execute(
            "SELECT transaction_timestamp_status, reason_codes "
            "FROM transaction_events WHERE transaction_id = 'TXN_2'"
        ).fetchone()
        missing_amount = connection.execute(
            "SELECT reason_codes FROM transaction_events "
            "WHERE transaction_id = 'TXN_1' AND source_row_number = 2"
        ).fetchone()[0]
        connection.close()
        self.assertEqual(row[0], "valid")
        self.assertIn("ACCOUNT_NOT_FOUND", row[1])
        self.assertIn("AMOUNT_MISSING", missing_amount)


if __name__ == "__main__":
    unittest.main()
