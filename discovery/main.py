"""Run the standalone OPC UA Local Discovery Server."""

import asyncio
import logging
import os
import signal

from local_discovery import DiscoveryServer


async def main() -> None:
    host = os.environ.get("DISCOVERY_HOST", "127.0.0.1")
    port = int(os.environ.get("DISCOVERY_PORT", "4845"))
    path = os.environ.get("DISCOVERY_ENDPOINT_PATH", "/AdaptiveEnergySystem/Discovery")
    url = os.environ.get(
        "DISCOVERY_URL",
        f"opc.tcp://{host}:{port}{path}",
    )
    discovery = DiscoveryServer(host, port, url)
    await discovery.setup()

    loop = asyncio.get_running_loop()
    for signal_number in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signal_number, discovery.request_stop)
        except (NotImplementedError, RuntimeError):
            pass
    await discovery.run()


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
