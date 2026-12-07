"""Run TickGen as part of the Adaptive Energy System workspace."""

import asyncio
import logging
import os

from aes_opcua import run_service

from tickgen import ServerConfig, TickGenServer

logger = logging.getLogger(__name__)


async def main() -> None:
    config = ServerConfig.from_env()
    tickgen = TickGenServer(config)
    await tickgen.setup()

    if config.start_ticks > 0:
        if config.start_delay == 0.0:
            await tickgen.start_ticks(config.start_ticks)
            logger.info("Automatically started %s ticks", config.start_ticks)
        else:
            tickgen.start_after(config.start_ticks, config.start_delay)
            logger.info(
                "Starting %s ticks in %s seconds",
                config.start_ticks,
                config.start_delay,
            )
    await run_service(tickgen)


if __name__ == "__main__":
    logging.basicConfig(
        level=os.environ.get("TICKGEN_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
