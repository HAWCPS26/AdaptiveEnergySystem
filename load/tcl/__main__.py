"""Command-line entry point for the TCL heating unit OPC UA service."""

from __future__ import annotations

import asyncio
import logging
import signal

from .config import TCLConfig
from .server import TCLHeatingUnitServer

_log = logging.getLogger(__name__)


async def _run() -> None:
    """
    Load environment configuration, start the TCL OPC UA service, and wait for shutdown.

    Params:
        None
    Returns:
        None
    Raises:
        None
    """
    config: TCLConfig = TCLConfig.from_env()
    server = TCLHeatingUnitServer(config)
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    await server.start()
    server.start_sync()
    try:
        await stop_event.wait()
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
