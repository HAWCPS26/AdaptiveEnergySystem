"""Components of the gas power station, one module per component."""

from asyncua import Server, ua

from . import boiler, gas_connection, generator, piping, tank, turbine

COMPONENTS = [boiler, generator, gas_connection, tank, turbine]


async def build(server: Server, ns: int) -> None:
    """Add the station object with its components and piping."""
    station = await server.nodes.objects.add_object(
        ua.NodeId("GasPowerStation", ns), "GasPowerStation"
    )
    for component in COMPONENTS:
        await component.build(station, ns)
    await piping.build(server, ns)
    await piping.connect(server, ns)
