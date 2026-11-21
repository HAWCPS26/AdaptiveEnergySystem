"""Gas power station - OPC UA model.

Connects to TickGen, subscribes to CurrentTick and starts the
generator if it is not running yet. The station and its components
(see the `components` package) are exposed on an own OPC UA server.
"""

import asyncio
import os

from asyncua import Client, Server, ua

from components import COMPONENTS

TICKGEN_URL = os.environ.get(
    "TICKGEN_URL", "opc.tcp://127.0.0.1:4840/AdaptiveEnergySystem/TickGen"
)
STATION_HOST = os.environ.get("GAS_STATION_HOST", "0.0.0.0")
STATION_PORT = int(os.environ.get("GAS_STATION_PORT", "4841"))
NAMESPACE_URI = "urn:AdaptiveEnergySystem"
TICKS_TO_RUN = 96


async def build_address_space(server: Server, ns: int) -> None:
    """Add the station object with one sub-object per component."""
    station = await server.nodes.objects.add_object(
        ua.NodeId("GasPowerStation", ns), "GasPowerStation"
    )
    for component in COMPONENTS:
        await component.build(station, ns)


class TickHandler:
    """Receives a datachange notification for every new tick."""

    def datachange_notification(self, node, value, data):
        # The first notification carries the current server state, which is
        # not necessarily a newly emitted tick (see tickgen README).
        print(f"tick: {value}")


async def main() -> None:
    server = Server()
    await server.init()
    server.set_server_name("Gas Power Station")
    server.set_endpoint(
        f"opc.tcp://{STATION_HOST}:{STATION_PORT}/AdaptiveEnergySystem/GasPowerStation"
    )
    ns = await server.register_namespace(NAMESPACE_URI)
    await build_address_space(server, ns)

    async with server:
        print(f"Gas power station listening on {STATION_HOST}:{STATION_PORT}")
        async with Client(url=TICKGEN_URL) as client:
            ns = await client.get_namespace_index(NAMESPACE_URI)
            tickgen = client.get_node(ua.NodeId("TickGenerator", ns))
            current_tick = client.get_node(
                ua.NodeId("TickGenerator.CurrentTick", ns)
            )
            running = client.get_node(ua.NodeId("TickGenerator.Running", ns))
            print(f"Connected to {TICKGEN_URL}, namespace index {ns}")

            subscription = await client.create_subscription(100, TickHandler())
            await subscription.subscribe_data_change([current_tick])

            # Start(N) is rejected with BadInvalidState while a run is active,
            # and TickGen auto-starts 96 ticks a few seconds after boot.
            if not await running.read_value():
                # The server requires a UInt64 variant; a plain int would be
                # sent as Int64 and rejected with BadInvalidArgument.
                await tickgen.call_method(
                    ua.NodeId("TickGenerator.Start", ns),
                    ua.Variant(TICKS_TO_RUN, ua.VariantType.UInt64),
                )
                print(f"Started TickGen with {TICKS_TO_RUN} ticks")
            else:
                print("TickGen is already running, not starting again")

            await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
