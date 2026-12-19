"""Generator of the gas power station."""

from __future__ import annotations

import logging
from datetime import datetime

from asyncua import Server, ua
from config import StationConfig

from . import methods, tank, turbine

NAME = "Generator"
POWER = f"GasPowerStation.{NAME}.Power"
EXPECTED_POWER = f"GasPowerStation.{NAME}.ExpectedPower"

logger = logging.getLogger(f"gas_power_station.{NAME.lower()}")


class Generator:
    """Reacts to one tick at a time."""

    def __init__(
        self,
        server: Server,
        ns: int,
        config: StationConfig,
        tank: tank.Tank,
        turbine: turbine.Turbine,
    ) -> None:
        self.power = server.get_node(ua.NodeId(POWER, ns))
        self._expected_power = server.get_node(ua.NodeId(EXPECTED_POWER, ns))
        self._tank = tank
        self._turbine = turbine
        self._config = config

    async def apply_tick(self, simulation_time: datetime, hours: float) -> None:
        """Produce power for the turning rate."""
        turning_rate_pc = await self._turbine.turning_rate.read_value()
        power_kw = power_kw_at(turning_rate_pc, self._config)
        # The write publishes the value to subscribers, but only if it changed.
        await self.power.write_value(ua.Variant(power_kw, ua.VariantType.Double))
        # Next tick's power: the tank is emptied by this tick's power first,
        # and the turbine then turns at the setpoint as far as it still holds.
        setpoint_pc = await self._turbine.setpoint.read_value()
        fill_level_kwh = await self._turbine.fill_level.read_value()
        inflow_kw = await self._tank.inflow.read_value()
        fill_level_kwh = min(
            self._config.max_fill_level_kwh,
            fill_level_kwh + (inflow_kw - power_kw) * hours,
        )
        next_rate_pc = turbine.turning_rate_at(
            setpoint_pc, fill_level_kwh, hours, self._config
        )
        await self._expected_power.write_value(
            ua.Variant(power_kw_at(next_rate_pc, self._config), ua.VariantType.Double)
        )
        logger.debug(
            "Generator produces %.1f kW at %s UTC",
            power_kw,
            simulation_time.strftime("%Y-%m-%d %H:%M"),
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
    await methods.add_variable(
        generator,
        ns,
        POWER,
        "Power",
        0.0,
        ua.VariantType.Double,
        ua.ObjectIds.Double,
        "Power the station feeds into the grid in the current tick, in kW; "
        "positive values produce",
    )
    await methods.add_variable(
        generator,
        ns,
        EXPECTED_POWER,
        "ExpectedPower",
        0.0,
        ua.VariantType.Double,
        ua.ObjectIds.Double,
        "Power of the next tick in kW, for the setpoint and the tank level "
        "after the current tick; positive values produce",
    )
