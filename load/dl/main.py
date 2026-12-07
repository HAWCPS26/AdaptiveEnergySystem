"""Run the deferrable load as part of the Adaptive Energy System workspace."""

import asyncio
import logging
import os

from aes_opcua import run_service
from deferrable_load import DeferrableLoadServer, LoadConfig

logger = logging.getLogger(__name__)


async def main() -> None:
    config = LoadConfig.from_env()
    load = DeferrableLoadServer(config)
    await load.setup()
    load.start_sync()

    logger.info("Washing machine OPC UA endpoint: %s", config.endpoint_url())
    await run_service(load)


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
