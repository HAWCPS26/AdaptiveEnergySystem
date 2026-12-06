"""Generator of the gas power station."""

from asyncua import Node, Server, ua

NAME = "Generator"
POWER = f"GasPowerStation.{NAME}.Power"
MAX_POWER_KW = 500_000.0


class Generator:
    """Reacts to one tick at a time."""

    def __init__(self, server: Server, ns: int, turning_rate: Node) -> None:
        self._power = server.get_node(ua.NodeId(POWER, ns))
        self._turning_rate = turning_rate

    async def apply_tick(self, tick) -> None:
        """Produce power for the turning rate."""
        turning_rate_pc = await self._turning_rate.read_value()
        power_kw = power_kw_at(turning_rate_pc)
        # The write publishes the value to subscribers, but only if it changed.
        await self._power.write_value(ua.Variant(power_kw, ua.VariantType.Double))
        print(
            f"Generator produces {power_kw:.1f} kW "
            f"at {tick.simulation_time:%Y-%m-%d %H:%M} UTC (interval {tick.duration})"
        )


def power_kw_at(turning_rate_percent: float) -> float:
    """Power at a turning rate; a stand-in for the real model."""
    return MAX_POWER_KW * turning_rate_percent / 100.0


async def build(station, ns: int):
    """Add this component as a sub-object of the station, with its power."""
    generator = await station.add_object(ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME)
    await generator.add_variable(
        ua.NodeId(POWER, ns), "Power", 0.0, datatype=ua.ObjectIds.Double
    )
