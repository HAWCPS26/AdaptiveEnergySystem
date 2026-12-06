"""Fuel tank of the gas power station."""

import random

from asyncua import Server, ua

from . import gas_connection, generator

NAME = "Tank"
INLET = f"GasPowerStation.{NAME}.Inlet"
OUTLET = f"GasPowerStation.{NAME}.Outlet"
FILL_LEVEL = f"GasPowerStation.{NAME}.FillLevel"
MAX_FILL_LEVEL_KWH = 4_000_000.0


class Tank:
    """Reacts to one tick at a time."""

    def __init__(self, server: Server, ns: int) -> None:
        self._fill_level = server.get_node(ua.NodeId(FILL_LEVEL, ns))
        self._power = server.get_node(ua.NodeId(generator.POWER, ns))
        self._inflow = server.get_node(ua.NodeId(gas_connection.INFLOW, ns))

    async def apply_tick(self, tick) -> None:
        """Take in the inflow and lose what was produced; a full tank stays full."""
        inflow_kw = await self._inflow.read_value()
        power_kw = await self._power.read_value()
        fill_level_kwh = await self._fill_level.read_value()
        fill_level_kwh = min(
            MAX_FILL_LEVEL_KWH, fill_level_kwh + (inflow_kw - power_kw) * tick.hours
        )
        await self._fill_level.write_value(
            ua.Variant(fill_level_kwh, ua.VariantType.Double)
        )
        print(
            f"Tank holds {fill_level_kwh:.1f} kWh "
            f"at {tick.simulation_time:%Y-%m-%d %H:%M} UTC (interval {tick.duration})"
        )


async def build(station, ns: int):
    """Add this component with its inlet, outlet and a random fill level."""
    tank = await station.add_object(ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME)
    await tank.add_object(ua.NodeId(INLET, ns), "Inlet")
    await tank.add_object(ua.NodeId(OUTLET, ns), "Outlet")
    await tank.add_variable(
        ua.NodeId(FILL_LEVEL, ns),
        "FillLevel",
        random.uniform(0.0, MAX_FILL_LEVEL_KWH),
        datatype=ua.ObjectIds.Double,
    )
    return tank
