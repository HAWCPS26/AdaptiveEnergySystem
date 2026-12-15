"""Run the standalone OPC UA Local Discovery Server."""

import asyncio
import logging
import os

from aes_opcua import EndpointConfig, run_service
from local_discovery import DiscoveryServer


async def main() -> None:
    host = os.environ.get("DISCOVERY_HOST", "127.0.0.1")
    port = int(os.environ.get("DISCOVERY_PORT", "4845"))
    path = os.environ.get("DISCOVERY_ENDPOINT_PATH", "/AdaptiveEnergySystem/Discovery")
    config = EndpointConfig(
        host=host,
        port=port,
        endpoint_path=path,
        discovery_url=os.environ.get("DISCOVERY_URL"),
    )
    discovery = DiscoveryServer(config)
    await discovery.setup()
    await run_service(discovery)


if __name__ == "__main__":
    logging.basicConfig(
        level=os.environ.get("DISCOVERY_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
