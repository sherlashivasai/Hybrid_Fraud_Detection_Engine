import logging
from pathlib import Path

LOG_FILE = Path(__file__).resolve().parent.parent / "logs" / "observability.log"


def get_logger(name: str) -> logging.Logger:
    """Return a named application logger that writes to the observability log."""
    app_logger = logging.getLogger("fraud_detection")
    app_logger.setLevel(logging.INFO)
    app_logger.propagate = False

    if not any(
        isinstance(handler, logging.FileHandler)
        and Path(handler.baseFilename) == LOG_FILE
        for handler in app_logger.handlers
    ):
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
        file_handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s: %(message)s"
            )
        )
        app_logger.addHandler(file_handler)

    logger = logging.getLogger(f"fraud_detection.{name}")
    logger.setLevel(logging.INFO)
    return logger
