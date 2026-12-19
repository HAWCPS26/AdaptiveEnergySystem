"""Turbine of the gas power station."""

from __future__ import annotations

import logging
from datetime import datetime

from asyncua import Server, ua
from config import StationConfig

from . import generator, methods, tank

NAME = "Turbine"

INLET = f"GasPowerStation.{NAME}.Inlet"
TURNING_RATE = f"GasPowerStation.{NAME}.TurningRate"
SETPOINT = f"GasPowerStation.{NAME}.TurningRateSetpoint"
SET_TURNING_RATE = f"GasPowerStation.{NAME}.SetTurningRate"

DESCRIPTION = (
    "Turning rate the turbine runs at in the current tick, in %; lowered when "
    "the tank holds too little for the setpoint"
)
SETPOINT_DESCRIPTION = (
    "Turning rate requested with SetTurningRate, in %; the turbine returns to it "
    "once the tank holds enough"
)

logger = logging.getLogger(f"gas_power_station.{NAME.lower()}")


def turning_rate_at(
    setpoint_percent: float,
    fill_level_kwh: float,
    hours: float,
    config: StationConfig,
) -> float:
    """The setpoint, as far as the tank can feed it for a whole tick.

    The rate is lowered to what the tank holds; below the minimum turning
    rate the turbine stands still.
    """
    available_kw = fill_level_kwh / hours
    power_kw = min(generator.power_kw_at(setpoint_percent, config), available_kw)
    minimum_kw = generator.power_kw_at(config.min_turning_rate_percent, config)
    if power_kw < minimum_kw - 1e-9:
        return 0.0
    return min(setpoint_percent, 100.0 * power_kw / config.max_power_kw)


def valid_setpoint(percent: float, config: StationConfig) -> bool:
    """Zero stops the turbine; otherwise the rate lies between minimum and maximum."""
    return percent == 0.0 or (
        config.min_turning_rate_percent <= percent <= config.max_turning_rate_percent
    )


class Turbine:
    """Reacts to one tick at a time."""

    def __init__(self, server: Server, ns: int, config: StationConfig) -> None:
        self.turning_rate = server.get_node(ua.NodeId(TURNING_RATE, ns))
        self.setpoint = server.get_node(ua.NodeId(SETPOINT, ns))
        self.fill_level = server.get_node(ua.NodeId(tank.FILL_LEVEL, ns))
        self._config = config
        server.link_method(
            server.get_node(ua.NodeId(SET_TURNING_RATE, ns)), self._set_turning_rate
        )

    async def apply_tick(self, simulation_time: datetime, hours: float) -> None:
        """Turn at the setpoint as far as the tank feeds it for a whole tick."""
        setpoint_pc = await self.setpoint.read_value()
        fill_level_kwh = await self.fill_level.read_value()
        turning_rate_pc = turning_rate_at(setpoint_pc, fill_level_kwh, hours, self._config)
        await self.turning_rate.write_value(
            ua.Variant(turning_rate_pc, ua.VariantType.Double)
        )
        logger.debug(
            "Turbine turns at %.1f %% at %s UTC",
            turning_rate_pc,
            simulation_time.strftime("%Y-%m-%d %H:%M"),
        )

    async def _set_turning_rate(
        self, parent: ua.NodeId, *arguments: ua.Variant
    ) -> ua.StatusCode:
        percent = methods.double_argument(arguments)
        if percent is None:
            return methods.BAD_ARGUMENT
        if not valid_setpoint(percent, self._config):
            return methods.BAD_RANGE
        await self.setpoint.write_value(ua.Variant(percent, ua.VariantType.Double))
        logger.info("Turbine set to %.1f %%", percent)
        return methods.GOOD


async def build(station, ns: int, config: StationConfig):
    """Add this component as a sub-object of the station, with its inlet and rate."""
    turbine = await station.add_object(ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME)
    await turbine.add_object(ua.NodeId(INLET, ns), "Inlet")
    await methods.add_variable(
        turbine,
        ns,
        TURNING_RATE,
        "TurningRate",
        0.0,
        ua.VariantType.Double,
        ua.ObjectIds.Double,
        DESCRIPTION,
    )
    await methods.add_variable(
        turbine,
        ns,
        SETPOINT,
        "TurningRateSetpoint",
        config.run_turning_rate_percent,
        ua.VariantType.Double,
        ua.ObjectIds.Double,
        SETPOINT_DESCRIPTION,
    )
    await methods.add_method(turbine, ns, SET_TURNING_RATE, "TurningRate")
