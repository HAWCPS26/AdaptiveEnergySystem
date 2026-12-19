"""Components of the gas power station, one module per component."""

from asyncua import Server, ua

from config import StationConfig

from . import gas_connection, generator, piping, station, tank, turbine

COMPONENTS = [gas_connection, generator, tank, turbine]


async def build(server: Server, ns: int, config: StationConfig) -> None:
    """Add the station object with its components and piping."""
    station_object = await server.nodes.objects.add_object(
        ua.NodeId("GasPowerStation", ns), ua.QualifiedName("GasPowerStation", ns)
    )
    for component in COMPONENTS:
        await component.build(station_object, ns, config)
    await station.build(server, station_object, ns, config)
    await piping.build(server, ns)
    await piping.connect(server, ns)
