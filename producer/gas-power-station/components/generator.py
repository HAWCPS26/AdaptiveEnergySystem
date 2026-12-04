"""Generator of the gas power station."""

import random

from asyncua import ua

NAME = "Generator"
MAX_POWER_MW = 500.0


class Generator:
    """Reacts to one tick at a time."""

    def apply_tick(self, tick) -> None:
        """Print time, interval and random power; a stand-in for the real model."""
        power_mw = random.uniform(0.0, MAX_POWER_MW)
        print(
            f"Generator produces {power_mw:.1f} MW "
            f"at {tick.simulation_time:%Y-%m-%d %H:%M} UTC (interval {tick.duration})"
        )


async def build(station, ns: int):
    """Add this component as a sub-object of the station."""
    return await station.add_object(ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME)
