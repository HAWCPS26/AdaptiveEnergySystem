"""Run the power aggregator as part of the Adaptive Energy System workspace."""

import asyncio
import logging
import os

from aes_opcua import run_service
from power_aggregator import AggregatorConfig, PowerAggregatorServer

logger = logging.getLogger(__name__)


async def main() -> None:
    config = AggregatorConfig.from_env()
    aggregator = PowerAggregatorServer(config)
    await aggregator.setup()
    aggregator.start_sync()

    logger.info("Power aggregator OPC UA endpoint: %s", config.endpoint_url())
    await run_service(aggregator)


if __name__ == "__main__":
    logging.basicConfig(
        level=os.environ.get("AGGREGATOR_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
