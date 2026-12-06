"""Gas power station - OPC UA model.

Subscribes to TickGen and exposes the station and its components
(see the `components` package) on an own OPC UA server.
"""

import asyncio

from asyncua import Server

import components
import tick_client
from components.generator import Generator
from components.tank import Tank
from components.turbine import Turbine
from config import StationConfig

NAMESPACE_URI = "urn:AdaptiveEnergySystem"


async def main() -> None:
    config = StationConfig.from_env()
    server = Server()
    await server.init()
    server.set_server_name("Gas Power Station")
    server.set_endpoint(
        f"opc.tcp://{config.host}:{config.port}/AdaptiveEnergySystem/GasPowerStation"
    )
    ns = await server.register_namespace(NAMESPACE_URI)
    await components.build(server, ns, config)

    async with server:
        print(f"Gas power station listening on {config.host}:{config.port}")
        tank = Tank(server, ns, config)
        turbine = Turbine(server, ns, config)
        generator = Generator(server, ns, config, turbine.turning_rate)
        # TickGen may start later or go away; the station keeps its state and
        # connects again, which also restarts the ticks if TickGen stopped.
        while True:
            try:
                async for tick in tick_client.subscribe(
                    config.tickgen_url, config.ticks_to_run
                ):
                    print(
                        f"tick {tick.number}: {tick.simulation_time:%Y-%m-%d %H:%M} "
                        f"until {tick.end:%H:%M} UTC"
                    )
                    # The generator reads the rate the turbine wrote in this tick;
                    # the tank is emptied last, after the turbine decided on its level.
                    await turbine.apply_tick(tick)
                    await generator.apply_tick(tick)
                    await tank.apply_tick(tick)
            except ConnectionError as error:
                print(
                    f"TickGen is not available ({error}); "
                    f"retrying in {config.retry_seconds} seconds"
                )
                await asyncio.sleep(config.retry_seconds)


if __name__ == "__main__":
    asyncio.run(main())
