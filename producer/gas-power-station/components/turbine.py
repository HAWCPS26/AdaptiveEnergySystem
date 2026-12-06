"""Turbine of the gas power station."""

from asyncua import Server, ua

from . import generator, tank

NAME = "Turbine"
INLET = f"GasPowerStation.{NAME}.Inlet"
TURNING_RATE = f"GasPowerStation.{NAME}.TurningRate"
RUN_TURNING_RATE_PERCENT = 90.0


class Turbine:
    """Reacts to one tick at a time."""

    def __init__(self, server: Server, ns: int) -> None:
        self.turning_rate = server.get_node(ua.NodeId(TURNING_RATE, ns))
        self._fill_level = server.get_node(ua.NodeId(tank.FILL_LEVEL, ns))

    async def apply_tick(self, tick) -> None:
        """Turn at the running rate while the tank holds enough for a whole tick."""
        need_kwh = generator.power_kw_at(RUN_TURNING_RATE_PERCENT) * tick.hours
        fill_level_kwh = await self._fill_level.read_value()
        turning_rate_pc = RUN_TURNING_RATE_PERCENT if fill_level_kwh >= need_kwh else 0.0
        await self.turning_rate.write_value(
            ua.Variant(turning_rate_pc, ua.VariantType.Double)
        )
        print(
            f"Turbine turns at {turning_rate_pc:.1f} % "
            f"at {tick.simulation_time:%Y-%m-%d %H:%M} UTC (interval {tick.duration})"
        )


async def build(station, ns: int):
    """Add this component as a sub-object of the station, with its inlet and rate."""
    turbine = await station.add_object(ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME)
    await turbine.add_object(ua.NodeId(INLET, ns), "Inlet")
    await turbine.add_variable(
        ua.NodeId(TURNING_RATE, ns), "TurningRate", 0.0, datatype=ua.ObjectIds.Double
    )
