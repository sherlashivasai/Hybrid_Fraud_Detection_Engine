import hashlib
import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Iterable

import pandas as pd


MISSING = "NOT_PROVIDED"
NUMERIC_COLUMNS = (
    "amount",
    "distance_from_home_km",
    "time_since_prev_txn_mins",
    "txn_count_last_24h",
    "txn_count_last_7d",
    "amount_to_account_avg_ratio",
    "balance_after_txn",
)
TEXT_COLUMNS = (
    "transaction_id",
    "account_id",
    "customer_id",
    "currency",
    "transaction_type",
    "channel",
    "status",
    "merchant_id",
    "merchant_name",
    "merchant_category",
    "merchant_city",
    "merchant_country",
    "device_id",
    "device_type",
    "ip_address",
    "auth_method",
)


def normalize_text(value: object) -> str:
    if value is None or pd.isna(value):
        return MISSING
    text = str(value).strip()
    if not text or text.upper() in {"NAN", "NONE", "NULL", "NOT_AVAILABLE"}:
        return MISSING
    return text.upper()


def normalize_bool(value: object) -> int | None:
    if value is None or pd.isna(value):
        return None
    text = str(value).strip().lower()
    if text in {"1", "y", "yes", "true", "t"}:
        return 1
    if text in {"0", "n", "no", "false", "f"}:
        return 0
    if text in {"", "nan", "none", "null", "not_available"}:
        return None
    return None


def parse_number(value: object) -> float | None:
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    if not text or text.upper() in {"NAN", "NONE", "NULL", "NOT_AVAILABLE"}:
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def parse_timestamp(value: object) -> tuple[str | None, str, str | None]:
    if value is None or pd.isna(value):
        return None, "missing", None
    text = str(value).strip()
    if not text or text.upper() in {"NAN", "NONE", "NULL", "NOT_AVAILABLE"}:
        return None, "missing", None
    parsed = pd.to_datetime(text, errors="coerce", format="mixed")
    if pd.isna(parsed):
        return None, "invalid", text
    return parsed.isoformat(sep=" "), "valid", None


def normalize_row(row: dict[str, object]) -> dict[str, object]:
    normalized = {}
    for column in TEXT_COLUMNS:
        normalized[column] = normalize_text(row.get(column))

    timestamp, timestamp_status, timestamp_raw_invalid = parse_timestamp(
        row.get("transaction_timestamp")
    )
    normalized["transaction_timestamp"] = timestamp
    normalized["transaction_timestamp_status"] = timestamp_status
    normalized["transaction_timestamp_raw"] = timestamp_raw_invalid

    for column in NUMERIC_COLUMNS:
        normalized[column] = parse_number(row.get(column))

    for column in (
        "transaction_hour",
        "txn_count_last_24h",
        "txn_count_last_7d",
    ):
        normalized[column] = (
            int(number)
            if (number := parse_number(row.get(column))) is not None
            and float(number).is_integer()
            else None
        )

    normalized["is_weekend"] = normalize_bool(row.get("is_weekend"))
    normalized["is_new_device"] = normalize_bool(row.get("is_new_device"))
    normalized["is_card_present"] = normalize_bool(row.get("is_card_present"))
    normalized["is_foreign_transaction"] = normalize_bool(
        row.get("is_foreign_transaction")
    )

    missing_fields = [
        column
        for column, value in row.items()
        if value is None
        or (isinstance(value, float) and pd.isna(value))
        or str(value).strip() == ""
        or str(value).strip().upper() in {"NOT_AVAILABLE", "NAN"}
    ]
    normalized["missing_fields"] = json.dumps(sorted(missing_fields))
    normalized["raw_payload"] = json.dumps(
        {key: None if pd.isna(value) else str(value) for key, value in row.items()},
        sort_keys=True,
    )
    normalized["payload_hash"] = hashlib.sha256(
        normalized["raw_payload"].encode("utf-8")
    ).hexdigest()
    return normalized


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS ingestion_batches (
    batch_id TEXT PRIMARY KEY,
    source_path TEXT NOT NULL,
    source_sha256 TEXT NOT NULL UNIQUE,
    source_row_count INTEGER NOT NULL,
    imported_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transaction_events (
    batch_id TEXT NOT NULL,
    source_row_number INTEGER NOT NULL,
    transaction_id TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    raw_payload TEXT NOT NULL,
    transaction_timestamp TEXT,
    transaction_timestamp_status TEXT NOT NULL,
    transaction_timestamp_raw TEXT,
    account_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    amount REAL,
    currency TEXT NOT NULL,
    transaction_type TEXT NOT NULL,
    channel TEXT NOT NULL,
    status TEXT NOT NULL,
    merchant_id TEXT,
    merchant_name TEXT,
    merchant_category TEXT,
    merchant_city TEXT,
    merchant_country TEXT,
    device_id TEXT,
    device_type TEXT,
    is_new_device INTEGER,
    ip_address TEXT,
    auth_method TEXT,
    is_card_present INTEGER,
    is_foreign_transaction INTEGER,
    distance_from_home_km REAL,
    time_since_prev_txn_mins REAL,
    transaction_hour INTEGER,
    is_weekend INTEGER,
    txn_count_last_24h INTEGER,
    txn_count_last_7d INTEGER,
    amount_to_account_avg_ratio REAL,
    balance_after_txn REAL,
    missing_fields TEXT NOT NULL,
    enrichment_status TEXT NOT NULL,
    reason_codes TEXT NOT NULL,
    PRIMARY KEY (batch_id, source_row_number)
);

CREATE TABLE IF NOT EXISTS transactions (
    transaction_id TEXT PRIMARY KEY,
    payload_hash TEXT NOT NULL,
    raw_payload TEXT NOT NULL,
    transaction_timestamp TEXT,
    transaction_timestamp_status TEXT NOT NULL,
    transaction_timestamp_raw TEXT,
    account_id TEXT NOT NULL,
    customer_id TEXT NOT NULL,
    amount REAL,
    currency TEXT NOT NULL,
    transaction_type TEXT NOT NULL,
    channel TEXT NOT NULL,
    status TEXT NOT NULL,
    merchant_id TEXT,
    merchant_name TEXT,
    merchant_category TEXT,
    merchant_city TEXT,
    merchant_country TEXT,
    device_id TEXT,
    device_type TEXT,
    is_new_device INTEGER,
    ip_address TEXT,
    auth_method TEXT,
    is_card_present INTEGER,
    is_foreign_transaction INTEGER,
    distance_from_home_km REAL,
    time_since_prev_txn_mins REAL,
    transaction_hour INTEGER,
    is_weekend INTEGER,
    txn_count_last_24h INTEGER,
    txn_count_last_7d INTEGER,
    amount_to_account_avg_ratio REAL,
    balance_after_txn REAL,
    missing_fields TEXT NOT NULL,
    enrichment_status TEXT NOT NULL,
    reason_codes TEXT NOT NULL,
    duplicate_count INTEGER NOT NULL DEFAULT 0,
    conflicting_payload INTEGER NOT NULL DEFAULT 0,
    first_seen_batch_id TEXT,
    first_seen_source_row INTEGER
);

CREATE INDEX IF NOT EXISTS idx_transaction_events_transaction_id
ON transaction_events(transaction_id);
CREATE INDEX IF NOT EXISTS idx_transactions_account_id
ON transactions(account_id);
CREATE INDEX IF NOT EXISTS idx_transactions_customer_id
ON transactions(customer_id);
"""


def _event_reason_codes(
    connection: sqlite3.Connection,
    normalized: dict[str, object],
) -> tuple[str, list[str]]:
    reasons: list[str] = []
    account_id = str(normalized["account_id"])
    customer_id = str(normalized["customer_id"])

    if account_id == MISSING:
        reasons.append("ACCOUNT_ID_MISSING")
    else:
        account = connection.execute(
            "SELECT customer_id FROM customer_accounts WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        if account is None:
            reasons.append("ACCOUNT_NOT_FOUND")
        elif customer_id != MISSING and account[0] != customer_id:
            reasons.append("ACCOUNT_CUSTOMER_MISMATCH")

    if customer_id == MISSING:
        reasons.append("CUSTOMER_ID_MISSING")
    elif not connection.execute(
        "SELECT 1 FROM customer_info WHERE customer_id = ?", (customer_id,)
    ).fetchone():
        reasons.append("CUSTOMER_NOT_FOUND")

    if normalized["transaction_timestamp_status"] != "valid":
        reasons.append(
            "TIMESTAMP_MISSING"
            if normalized["transaction_timestamp_status"] == "missing"
            else "TIMESTAMP_INVALID"
        )
    if normalized["amount"] is None:
        reasons.append("AMOUNT_MISSING")

    status = "MISMATCH" if reasons else "ENRICHED"
    return status, reasons


def ingest_transactions(
    csv_path: str | Path,
    db_path: str | Path = "data.db",
) -> dict[str, int | str]:
    csv_path = Path(csv_path)
    db_path = Path(db_path)
    source_bytes = csv_path.read_bytes()
    source_hash = hashlib.sha256(source_bytes).hexdigest()
    frame = pd.read_csv(csv_path, keep_default_na=False)

    connection = sqlite3.connect(db_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(SCHEMA_SQL)
        existing = connection.execute(
            "SELECT batch_id FROM ingestion_batches WHERE source_sha256 = ?",
            (source_hash,),
        ).fetchone()
        if existing:
            counts = connection.execute(
                "SELECT COUNT(*) FROM transaction_events WHERE batch_id = ?", existing
            ).fetchone()[0]
            canonical = connection.execute(
                "SELECT COUNT(*) FROM transactions"
            ).fetchone()[0]
            return {
                "status": "already_imported",
                "batch_id": existing[0],
                "staged_rows": counts,
                "canonical_rows": canonical,
            }

        batch_id = str(uuid.uuid4())
        connection.execute(
            "INSERT INTO ingestion_batches "
            "(batch_id, source_path, source_sha256, source_row_count, imported_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                batch_id,
                str(csv_path),
                source_hash,
                len(frame),
                datetime.now().isoformat(timespec="seconds"),
            ),
        )

        event_columns = (
            "batch_id", "source_row_number", "transaction_id", "payload_hash",
            "raw_payload", "transaction_timestamp", "transaction_timestamp_status",
            "transaction_timestamp_raw", "account_id", "customer_id", "amount",
            "currency", "transaction_type", "channel", "status", "merchant_id",
            "merchant_name", "merchant_category", "merchant_city", "merchant_country",
            "device_id", "device_type", "is_new_device", "ip_address", "auth_method",
            "is_card_present", "is_foreign_transaction", "distance_from_home_km",
            "time_since_prev_txn_mins", "transaction_hour", "is_weekend",
            "txn_count_last_24h", "txn_count_last_7d",
            "amount_to_account_avg_ratio", "balance_after_txn", "missing_fields",
            "enrichment_status", "reason_codes",
        )

        for source_row_number, (_, row) in enumerate(frame.iterrows(), start=1):
            normalized = normalize_row(row.to_dict())
            enrichment_status, reasons = _event_reason_codes(
                connection, normalized
            )
            normalized["enrichment_status"] = enrichment_status
            normalized["reason_codes"] = json.dumps(reasons)

            event_values = (
                batch_id,
                source_row_number,
                normalized["transaction_id"],
                normalized["payload_hash"],
                normalized["raw_payload"],
                normalized["transaction_timestamp"],
                normalized["transaction_timestamp_status"],
                normalized["transaction_timestamp_raw"],
                normalized["account_id"],
                normalized["customer_id"],
                normalized["amount"],
                normalized["currency"],
                normalized["transaction_type"],
                normalized["channel"],
                normalized["status"],
                normalized["merchant_id"],
                normalized["merchant_name"],
                normalized["merchant_category"],
                normalized["merchant_city"],
                normalized["merchant_country"],
                normalized["device_id"],
                normalized["device_type"],
                normalized["is_new_device"],
                normalized["ip_address"],
                normalized["auth_method"],
                normalized["is_card_present"],
                normalized["is_foreign_transaction"],
                normalized["distance_from_home_km"],
                normalized["time_since_prev_txn_mins"],
                normalized["transaction_hour"],
                normalized["is_weekend"],
                normalized["txn_count_last_24h"],
                normalized["txn_count_last_7d"],
                normalized["amount_to_account_avg_ratio"],
                normalized["balance_after_txn"],
                normalized["missing_fields"],
                normalized["enrichment_status"],
                normalized["reason_codes"],
            )
            placeholders = ",".join("?" for _ in event_columns)
            connection.execute(
                f"INSERT INTO transaction_events "
                f"({','.join(event_columns)}) VALUES ({placeholders})",
                event_values,
            )

            existing_transaction = connection.execute(
                "SELECT payload_hash, duplicate_count FROM transactions "
                "WHERE transaction_id = ?",
                (normalized["transaction_id"],),
            ).fetchone()
            if existing_transaction:
                conflicting = int(
                    existing_transaction[0] != normalized["payload_hash"]
                )
                connection.execute(
                    "UPDATE transactions SET "
                    "duplicate_count = duplicate_count + 1, "
                    "conflicting_payload = MAX(conflicting_payload, ?) "
                    "WHERE transaction_id = ?",
                    (conflicting, normalized["transaction_id"]),
                )
            else:
                canonical_values = event_values[2:]
                canonical_columns = event_columns[2:]
                canonical_insert_columns = canonical_columns + (
                    "duplicate_count",
                    "conflicting_payload",
                    "first_seen_batch_id",
                    "first_seen_source_row",
                )
                canonical_values = canonical_values + (
                    0,
                    0,
                    batch_id,
                    source_row_number,
                )
                placeholders = ",".join("?" for _ in canonical_insert_columns)
                connection.execute(
                    f"INSERT INTO transactions "
                    f"({','.join(canonical_insert_columns)}) "
                    f"VALUES ({placeholders})",
                    canonical_values,
                )

        connection.commit()
        staged_count = connection.execute(
            "SELECT COUNT(*) FROM transaction_events WHERE batch_id = ?", (batch_id,)
        ).fetchone()[0]
        canonical_count = connection.execute(
            "SELECT COUNT(*) FROM transactions"
        ).fetchone()[0]
        return {
            "status": "imported",
            "batch_id": batch_id,
            "staged_rows": staged_count,
            "canonical_rows": canonical_count,
        }
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
