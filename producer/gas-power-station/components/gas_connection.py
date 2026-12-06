"""Gas connection of the gas power station."""

from asyncua import ua

from . import generator

NAME = "GasConnection"
OUTLET = f"GasPowerStation.{NAME}.Outlet"
INFLOW = f"GasPowerStation.{NAME}.Inflow"
INFLOW_KW = generator.power_kw_at(60.0)


async def build(station, ns: int):
    """Add this component with its outlet and a constant inflow."""
    gas_connection = await station.add_object(
        ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME
    )
    await gas_connection.add_object(ua.NodeId(OUTLET, ns), "Outlet")
    await gas_connection.add_variable(
        ua.NodeId(INFLOW, ns), "Inflow", INFLOW_KW, datatype=ua.ObjectIds.Double
    )
    return gas_connection
