import os
import hashlib
import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

import pandas as pd
import pdfplumber
from sqlalchemy import create_engine

if __package__:
    from .observability import get_logger
else:
    from observability import get_logger

logger = get_logger(__name__)


class DataIngestion:
    """Ingest CSV and PDF files into a SQL database."""

    def parse_csv(self, file_path: str) -> pd.DataFrame:
        """Read a CSV file into a DataFrame."""
        return pd.read_csv(file_path)

    def parse_pdf(self, file_path: str) -> pd.DataFrame:
        """Extract tables from a PDF, using the first row as the column headers."""
        all_rows = []

        with pdfplumber.open(file_path) as pdf:
            for page in pdf.pages:
                for table in page.extract_tables():
                    for row in table:
                        all_rows.append(
                            [cell.strip() if cell else None for cell in row]
                        )

        if not all_rows:
            raise ValueError("No table data found in the PDF.")

        headers = [
            column if column else f"col_{index}"
            for index, column in enumerate(all_rows[0])
        ]
        rows = all_rows[1:]
        if any(len(row) != len(headers) for row in rows):
            raise ValueError("PDF tables contain inconsistent numbers of columns.")

        return pd.DataFrame(rows, columns=headers)

    def clean_column_names(self, df: pd.DataFrame) -> pd.DataFrame:
        """Standardize column names for SQL compatibility."""
        df.columns = (
            df.columns.astype(str)
            .str.strip()
            .str.lower()
            .str.replace(r"[^\w\s]", "", regex=True)
            .str.replace(r"\s+", "_", regex=True)
        )
        return df

    def ingest_to_sql(
        self,
        file_path: str,
        db_url: str = "sqlite:///data.db",
        table_name: str | None = None,
    ) -> None:
        """Ingest a CSV or PDF file into a SQL table."""
        file_extension = os.path.splitext(file_path)[1].lower()
        if not table_name:
            table_name = (
                os.path.splitext(os.path.basename(file_path))[0]
                .lower()
                .replace(" ", "_")
            )

        logger.info("Reading input file %s", file_path)
        try:
            if file_extension == ".csv":
                df = self.parse_csv(file_path)
            elif file_extension == ".pdf":
                df = self.parse_pdf(file_path)
            else:
                raise ValueError(
                    f"Unsupported file format '{file_extension}'. "
                    "Please provide a .csv or .pdf file."
                )
        except Exception:
            logger.exception("Could not read input file %s", file_path)
            raise

        df = self.clean_column_names(df)
        logger.info(
            "Parsed input: rows=%d, columns=%s",
            len(df),
            list(df.columns),
        )

        engine = create_engine(db_url)
        try:
            df.to_sql(name=table_name, con=engine, if_exists="replace", index=False)
        except Exception:
            logger.exception("Could not write data to SQL table %s", table_name)
            raise
        finally:
            engine.dispose()

        logger.info("Stored %d rows in SQL table %s", len(df), table_name)



