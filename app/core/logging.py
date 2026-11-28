import logging

import logfire


_logfire_configured = False


def configure_logging(service_name: str) -> None:
    global _logfire_configured
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    if not _logfire_configured:
        logfire.configure(
            service_name=service_name,
            send_to_logfire="if-token-present",
        )
        _logfire_configured = True
