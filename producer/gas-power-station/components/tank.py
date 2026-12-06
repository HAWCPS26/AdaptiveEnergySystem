"""Fuel tank of the gas power station."""

from asyncua import Server, ua

from config import StationConfig

from . import gas_connection, generator

NAME = "Tank"
INLET = f"GasPowerStation.{NAME}.Inlet"
OUTLET = f"GasPowerStation.{NAME}.Outlet"
FILL_LEVEL = f"GasPowerStation.{NAME}.FillLevel"


class Tank:
    """Reacts to one tick at a time."""

    def __init__(self, server: Server, ns: int, config: StationConfig) -> None:
        self._fill_level = server.get_node(ua.NodeId(FILL_LEVEL, ns))
        self._power = server.get_node(ua.NodeId(generator.POWER, ns))
        self._inflow = server.get_node(ua.NodeId(gas_connection.INFLOW, ns))
        self._config = config

    async def apply_tick(self, tick) -> None:
        """Take in the inflow and lose what was produced; a full tank stays full."""
        inflow_kw = await self._inflow.read_value()
        power_kw = await self._power.read_value()
        fill_level_kwh = await self._fill_level.read_value()
        fill_level_kwh = min(
            self._config.max_fill_level_kwh,
            fill_level_kwh + (inflow_kw - power_kw) * tick.hours,
        )
        await self._fill_level.write_value(
            ua.Variant(fill_level_kwh, ua.VariantType.Double)
        )
        print(
            f"Tank holds {fill_level_kwh:.1f} kWh "
            f"at {tick.simulation_time:%Y-%m-%d %H:%M} UTC (interval {tick.duration})"
        )


async def build(station, ns: int, config: StationConfig):
    """Add this component with its inlet, outlet and its starting level."""
    tank = await station.add_object(ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME)
    await tank.add_object(ua.NodeId(INLET, ns), "Inlet")
    await tank.add_object(ua.NodeId(OUTLET, ns), "Outlet")
    await tank.add_variable(
        ua.NodeId(FILL_LEVEL, ns),
        "FillLevel",
        config.start_fill_level_kwh,
        datatype=ua.ObjectIds.Double,
    )
    return tank
