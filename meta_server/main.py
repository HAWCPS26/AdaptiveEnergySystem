# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "asyncua==2.1.0",
# ]
# ///
"""Run MetaServer with dependencies supplied by uv's PEP 723 support."""

import asyncio
import logging
import os
import signal

from meta_server import ServerConfig, MetaServer

logger = logging.getLogger(__name__)


async def main() -> None:
    config = ServerConfig.from_env()
    meta_server = MetaServer(config)
    await meta_server.setup()

    loop = asyncio.get_running_loop()
    for signal_number in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signal_number, meta_server.request_stop)
        except (NotImplementedError, RuntimeError):
            pass

    await meta_server.run()


if __name__ == "__main__":
    logging.basicConfig(
        level=os.environ.get("META_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
