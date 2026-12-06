"""Gas connection of the gas power station."""

from asyncua import ua

from config import StationConfig

NAME = "GasConnection"
OUTLET = f"GasPowerStation.{NAME}.Outlet"
INFLOW = f"GasPowerStation.{NAME}.Inflow"


async def build(station, ns: int, config: StationConfig):
    """Add this component with its outlet and the configured inflow."""
    gas_connection = await station.add_object(
        ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME
    )
    await gas_connection.add_object(ua.NodeId(OUTLET, ns), "Outlet")
    await gas_connection.add_variable(
        ua.NodeId(INFLOW, ns),
        "Inflow",
        config.max_inflow_rate_kw,
        datatype=ua.ObjectIds.Double,
    )
    return gas_connection
