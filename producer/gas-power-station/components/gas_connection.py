"""Gas connection of the gas power station."""

from asyncua import ua

NAME = "GasConnection"
OUTLET = f"GasPowerStation.{NAME}.Outlet"


async def build(station, ns: int):
    """Add this component with its outlet to the address space."""
    gas_connection = await station.add_object(
        ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME
    )
    await gas_connection.add_object(ua.NodeId(OUTLET, ns), "Outlet")
    return gas_connection
