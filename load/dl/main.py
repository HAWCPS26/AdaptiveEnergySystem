# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "asyncua==2.1.0",
# ]
# ///
"""Run the deferrable load with dependencies supplied by uv's PEP 723 support."""

import asyncio
import logging
import os
import signal

from deferrable_load import DeferrableLoadServer, LoadConfig

logger = logging.getLogger(__name__)


async def main() -> None:
    config = LoadConfig.from_env()
    load = DeferrableLoadServer(config)
    await load.setup()
    load.start_sync()

    loop = asyncio.get_running_loop()
    for signal_number in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signal_number, load.request_stop)
        except (NotImplementedError, RuntimeError):
            pass

    logger.info("Washing machine OPC UA endpoint: %s", config.endpoint_url())
    await load.run()


if __name__ == "__main__":
    logging.basicConfig(
        level=os.environ.get("DL_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
