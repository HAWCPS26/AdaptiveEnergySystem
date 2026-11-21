"""Gas connection of the gas power station."""

from asyncua import ua

NAME = "GasConnection"


async def build(station, ns: int):
    """Add this component as a sub-object of the station."""
    return await station.add_object(ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME)
