import logging

_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def configure_logging(level: str = "INFO") -> None:
    """Configure root logging once for the API / worker process."""
    logging.basicConfig(level=level, format=_LOG_FORMAT, force=True)
