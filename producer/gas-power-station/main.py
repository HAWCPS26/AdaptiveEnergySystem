"""Gas power station - OPC UA model.

Subscribes to TickGen and exposes the station and its components
(see the `components` package) on an own OPC UA server.
"""

import asyncio
import os

from asyncua import Server

import components
import tick_client
from components.generator import Generator
from components.turbine import Turbine

STATION_HOST = os.environ.get("GAS_STATION_HOST", "0.0.0.0")
STATION_PORT = int(os.environ.get("GAS_STATION_PORT", "4841"))
NAMESPACE_URI = "urn:AdaptiveEnergySystem"


async def main() -> None:
    server = Server()
    await server.init()
    server.set_server_name("Gas Power Station")
    server.set_endpoint(
        f"opc.tcp://{STATION_HOST}:{STATION_PORT}/AdaptiveEnergySystem/GasPowerStation"
    )
    ns = await server.register_namespace(NAMESPACE_URI)
    await components.build(server, ns)

    async with server:
        print(f"Gas power station listening on {STATION_HOST}:{STATION_PORT}")
        turbine = Turbine(server, ns)
        generator = Generator(server, ns)
        async for tick in tick_client.subscribe():
            print(
                f"tick {tick.number}: {tick.simulation_time:%Y-%m-%d %H:%M} "
                f"until {tick.end:%H:%M} UTC"
            )
            # The generator reads the rate the turbine wrote in this tick.
            await turbine.apply_tick(tick)
            await generator.apply_tick(tick)


if __name__ == "__main__":
    asyncio.run(main())
