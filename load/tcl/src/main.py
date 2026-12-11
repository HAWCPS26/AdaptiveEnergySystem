"""Command-line entry point for the TCL heating unit OPC UA service."""

from __future__ import annotations

import asyncio
import logging

from aes_opcua import run_service

from tcl_heating_unit.config import TCLConfig
from tcl_heating_unit.server import TCLHeatingUnitServer

_log = logging.getLogger(__name__)


async def _run() -> None:
    """
    Initialize, start, and run the TCL OPC UA service until shutdown.

    Params:
        None
    Returns:
        None
    Raises:
        None
    """
    config: TCLConfig = TCLConfig.from_env()
    server = TCLHeatingUnitServer(config)

    # Initialize endpoint, security policy, namespace, and address space
    await server.setup()
    try:
        # Start OPC UA listener, LDS registration, and TickGen subscription
        await server.start_server()
        server.start_sync()
        await run_service(server)
    finally:
        await server.stop()


def main() -> None:
    """
    Configure logging and run the asynchronous TCL heating unit service.

    Params:
        None
    Returns:
        None
    Raises:
        None
    """
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        _log.info("TCL heating unit service interrupted by user.")


if __name__ == "__main__":
    main()