import logging


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        force=True,
    )
    # The HTTP client logs every request URL at INFO, and n8n resume URLs carry a
    # signature that should not be written to the log.
    logging.getLogger("httpx2").setLevel(logging.WARNING)
