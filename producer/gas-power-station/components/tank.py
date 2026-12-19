"""Fuel tank of the gas power station."""

from __future__ import annotations

import logging
from datetime import datetime

from asyncua import Server, ua
from config import StationConfig

from . import gas_connection, generator, methods

NAME = "Tank"
INLET = f"GasPowerStation.{NAME}.Inlet"
OUTLET = f"GasPowerStation.{NAME}.Outlet"
FILL_LEVEL = f"GasPowerStation.{NAME}.FillLevel"
SET_FILL_LEVEL = f"GasPowerStation.{NAME}.SetFillLevel"

logger = logging.getLogger(f"gas_power_station.{NAME.lower()}")


class Tank:
    """Reacts to one tick at a time."""

    def __init__(self, server: Server, ns: int, config: StationConfig) -> None:
        self._fill_level = server.get_node(ua.NodeId(FILL_LEVEL, ns))
        self._power = server.get_node(ua.NodeId(generator.POWER, ns))
        self.inflow = server.get_node(ua.NodeId(gas_connection.INFLOW, ns))
        self._config = config
        server.link_method(
            server.get_node(ua.NodeId(SET_FILL_LEVEL, ns)), self._set_fill_level
        )

    async def apply_tick(self, simulation_time: datetime, hours: float) -> None:
        """Take in the inflow and lose what was produced; a full tank stays full."""
        inflow_kw = await self.inflow.read_value()
        power_kw = await self._power.read_value()
        fill_level_kwh = await self._fill_level.read_value()
        fill_level_kwh = min(
            self._config.max_fill_level_kwh,
            fill_level_kwh + (inflow_kw - power_kw) * hours,
        )
        await self._fill_level.write_value(
            ua.Variant(fill_level_kwh, ua.VariantType.Double)
        )
        logger.debug(
            "Tank holds %.1f kWh at %s UTC",
            fill_level_kwh,
            simulation_time.strftime("%Y-%m-%d %H:%M"),
        )

    async def _set_fill_level(
        self, parent: ua.NodeId, *arguments: ua.Variant
    ) -> ua.StatusCode:
        fill_level_kwh = methods.double_argument(arguments)
        if fill_level_kwh is None:
            return methods.BAD_ARGUMENT
        if not 0 <= fill_level_kwh <= self._config.max_fill_level_kwh:
            return methods.BAD_RANGE
        await self._fill_level.write_value(
            ua.Variant(fill_level_kwh, ua.VariantType.Double)
        )
        logger.info("Tank set to %.1f kWh", fill_level_kwh)
        return methods.GOOD


async def build(station, ns: int, config: StationConfig):
    """Add this component with its inlet, outlet and its starting level."""
    tank = await station.add_object(ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME)
    await tank.add_object(ua.NodeId(INLET, ns), "Inlet")
    await tank.add_object(ua.NodeId(OUTLET, ns), "Outlet")
    await methods.add_variable(
        tank,
        ns,
        FILL_LEVEL,
        "FillLevel",
        config.start_fill_level_kwh,
        ua.VariantType.Double,
        ua.ObjectIds.Double,
        "Gas the tank holds, in kWh",
    )
    await methods.add_method(tank, ns, SET_FILL_LEVEL, "FillLevel")
    return tank
