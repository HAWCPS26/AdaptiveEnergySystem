"""Turbine of the gas power station."""

from asyncua import Server, ua

from config import StationConfig

from . import generator, tank

NAME = "Turbine"
INLET = f"GasPowerStation.{NAME}.Inlet"
TURNING_RATE = f"GasPowerStation.{NAME}.TurningRate"


class Turbine:
    """Reacts to one tick at a time."""

    def __init__(self, server: Server, ns: int, config: StationConfig) -> None:
        self.turning_rate = server.get_node(ua.NodeId(TURNING_RATE, ns))
        self._fill_level = server.get_node(ua.NodeId(tank.FILL_LEVEL, ns))
        self._config = config

    async def apply_tick(self, tick) -> None:
        """Turn at the running rate while the tank holds enough for a whole tick."""
        run_rate_pc = self._config.run_turning_rate_percent
        need_kwh = generator.power_kw_at(run_rate_pc, self._config) * tick.hours
        fill_level_kwh = await self._fill_level.read_value()
        turning_rate_pc = run_rate_pc if fill_level_kwh >= need_kwh else 0.0
        await self.turning_rate.write_value(
            ua.Variant(turning_rate_pc, ua.VariantType.Double)
        )
        print(
            f"Turbine turns at {turning_rate_pc:.1f} % "
            f"at {tick.simulation_time:%Y-%m-%d %H:%M} UTC (interval {tick.duration})"
        )


async def build(station, ns: int, config: StationConfig):
    """Add this component as a sub-object of the station, with its inlet and rate."""
    turbine = await station.add_object(ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME)
    await turbine.add_object(ua.NodeId(INLET, ns), "Inlet")
    await turbine.add_variable(
        ua.NodeId(TURNING_RATE, ns), "TurningRate", 0.0, datatype=ua.ObjectIds.Double
    )
