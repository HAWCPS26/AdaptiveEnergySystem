"""Generator of the gas power station."""

from asyncua import Node, Server, ua

from config import StationConfig

NAME = "Generator"
POWER = f"GasPowerStation.{NAME}.Power"
EXPECTED_POWER = f"GasPowerStation.{NAME}.ExpectedPower"


class Generator:
    """Reacts to one tick at a time."""

    def __init__(
        self, server: Server, ns: int, config: StationConfig, turning_rate: Node
    ) -> None:
        self._power = server.get_node(ua.NodeId(POWER, ns))
        self._expected_power = server.get_node(ua.NodeId(EXPECTED_POWER, ns))
        self._turning_rate = turning_rate
        self._config = config

    async def apply_tick(self, tick) -> None:
        """Produce power for the turning rate."""
        turning_rate_pc = await self._turning_rate.read_value()
        power_kw = power_kw_at(turning_rate_pc, self._config)
        # The write publishes the value to subscribers, but only if it changed.
        await self._power.write_value(ua.Variant(power_kw, ua.VariantType.Double))
        # Next tick's power if the turbine keeps turning as it does now.
        await self._expected_power.write_value(
            ua.Variant(power_kw, ua.VariantType.Double)
        )
        print(
            f"Generator produces {power_kw:.1f} kW "
            f"at {tick.simulation_time:%Y-%m-%d %H:%M} UTC (interval {tick.duration})"
        )


def power_kw_at(turning_rate_percent: float, config: StationConfig) -> float:
    """Power at a turning rate, as far as the tank outlet releases it."""
    return min(
        config.max_power_kw * turning_rate_percent / 100.0,
        config.max_outflow_rate_kw,
    )


async def build(station, ns: int, config: StationConfig):
    """Add this component as a sub-object of the station, with its power."""
    generator = await station.add_object(ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME)
    await generator.add_variable(
        ua.NodeId(POWER, ns),
        ua.QualifiedName("Power", ns),
        0.0,
        datatype=ua.ObjectIds.Double,
    )
    await generator.add_variable(
        ua.NodeId(EXPECTED_POWER, ns),
        ua.QualifiedName("ExpectedPower", ns),
        0.0,
        datatype=ua.ObjectIds.Double,
    )
