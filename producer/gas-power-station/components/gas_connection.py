"""Gas connection of the gas power station."""

from __future__ import annotations

import logging

from asyncua import Server, ua
from config import StationConfig

from . import methods

NAME = "GasConnection"
OUTLET = f"GasPowerStation.{NAME}.Outlet"
INFLOW = f"GasPowerStation.{NAME}.Inflow"
SET_INFLOW = f"GasPowerStation.{NAME}.SetInflow"

logger = logging.getLogger(f"gas_power_station.{NAME.lower()}")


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
        logger.info("Gas connection feeds %.1f kW", inflow_kw)
        return methods.GOOD


async def build(station, ns: int, config: StationConfig):
    """Add this component with its outlet and the configured inflow."""
    gas_connection = await station.add_object(
        ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME
    )
    await gas_connection.add_object(ua.NodeId(OUTLET, ns), "Outlet")
    await methods.add_variable(
        gas_connection,
        ns,
        INFLOW,
        "Inflow",
        config.max_inflow_rate_kw,
        ua.VariantType.Double,
        ua.ObjectIds.Double,
        "Gas the connection feeds into the tank, in kW",
    )
    await methods.add_method(gas_connection, ns, SET_INFLOW, "Inflow")
    return gas_connection
