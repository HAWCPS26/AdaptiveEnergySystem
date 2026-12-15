"""Run EnergyStorage as part of the Adaptive Energy System workspace."""

import asyncio
import logging
import os

from aes_opcua import run_service
from energystorage import EnergyStorageServer, ServerConfig


async def main() -> None:
    server = EnergyStorageServer(ServerConfig.from_env())
    await server.setup()
    await server.start_server()
    server.start_sync()
    await run_service(server)


if __name__ == "__main__":
    logging.basicConfig(
        level=os.environ.get("ENERGY_STORAGE_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
