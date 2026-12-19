"""Gas connection of the gas power station."""

from asyncua import Server, ua
from config import StationConfig

from . import methods

NAME = "GasConnection"
OUTLET = f"GasPowerStation.{NAME}.Outlet"
INFLOW = f"GasPowerStation.{NAME}.Inflow"
SET_INFLOW = f"GasPowerStation.{NAME}.SetInflow"


class GasConnection:
    """Feeds the tank with the inflow that was set."""

    def __init__(self, server: Server, ns: int, config: StationConfig) -> None:
        self.inflow = server.get_node(ua.NodeId(INFLOW, ns))
        self._config = config
        server.link_method(server.get_node(ua.NodeId(SET_INFLOW, ns)), self._set_inflow)

    async def _set_inflow(
        self, parent: ua.NodeId, *arguments: ua.Variant
    ) -> ua.StatusCode:
        inflow_kw = methods.double_argument(arguments)
        if inflow_kw is None:
            return methods.BAD_ARGUMENT
        if not 0 <= inflow_kw <= self._config.max_inflow_rate_kw:
            return methods.BAD_RANGE
        await self.inflow.write_value(ua.Variant(inflow_kw, ua.VariantType.Double))
        print(f"Gas connection feeds {inflow_kw:.1f} kW")
        return methods.GOOD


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
    await methods.add_method(gas_connection, ns, SET_INFLOW, "Inflow")
    return gas_connection
