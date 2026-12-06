"""Generator of the gas power station."""

import random

from asyncua import Server, ua

NAME = "Generator"
POWER = f"GasPowerStation.{NAME}.Power"
MAX_POWER_KW = 500_000.0


class Generator:
    """Reacts to one tick at a time."""

    def __init__(self, server: Server, ns: int) -> None:
        self._power = server.get_node(ua.NodeId(POWER, ns))

    async def apply_tick(self, tick) -> None:
        """Write random power; a stand-in for the real model."""
        power_kw = random.uniform(0.0, MAX_POWER_KW)
        # The write publishes the value to subscribers, but only if it changed.
        await self._power.write_value(ua.Variant(power_kw, ua.VariantType.Double))
        print(
            f"Generator produces {power_kw:.1f} kW "
            f"at {tick.simulation_time:%Y-%m-%d %H:%M} UTC (interval {tick.duration})"
        )


async def build(station, ns: int):
    """Add this component as a sub-object of the station, with its power."""
    generator = await station.add_object(ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME)
    await generator.add_variable(
        ua.NodeId(POWER, ns), "Power", 0.0, datatype=ua.ObjectIds.Double
    )
