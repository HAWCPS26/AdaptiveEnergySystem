"""Turbine of the gas power station."""

import random

from asyncua import Server, ua

NAME = "Turbine"
TURNING_RATE = f"GasPowerStation.{NAME}.TurningRate"
MIN_TURNING_RATE_PERCENT = 60.0
MAX_TURNING_RATE_PERCENT = 100.0


class Turbine:
    """Reacts to one tick at a time."""

    def __init__(self, server: Server, ns: int) -> None:
        self._turning_rate = server.get_node(ua.NodeId(TURNING_RATE, ns))

    async def apply_tick(self, tick) -> None:
        """Turn at zero or a random rate; a stand-in for the real model."""
        turning_rate_pc = random.choice(
            (0.0, random.uniform(MIN_TURNING_RATE_PERCENT, MAX_TURNING_RATE_PERCENT))
        )
        await self._turning_rate.write_value(
            ua.Variant(turning_rate_pc, ua.VariantType.Double)
        )
        print(
            f"Turbine turns at {turning_rate_pc:.1f} % "
            f"at {tick.simulation_time:%Y-%m-%d %H:%M} UTC (interval {tick.duration})"
        )


async def build(station, ns: int):
    """Add this component as a sub-object of the station, with its turning rate."""
    turbine = await station.add_object(ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME)
    await turbine.add_variable(
        ua.NodeId(TURNING_RATE, ns), "TurningRate", 0.0, datatype=ua.ObjectIds.Double
    )
