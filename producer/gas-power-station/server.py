"""The gas power station as an OPC UA service built on the shared framework."""

from __future__ import annotations

import logging
from datetime import datetime

from aes_opcua import OpcUaService

import components
from components.gas_connection import GasConnection
from components.generator import Generator
from components.tank import Tank
from components.station import Station
from components.turbine import Turbine
from config import StationConfig
from constants import APPLICATION_URI, SOFTWARE_VERSION

logger = logging.getLogger("gas_power_station")


class GasPowerStation(OpcUaService):
    """Exposes the station and its components; `step` runs one tick."""

    APPLICATION_URI = APPLICATION_URI
    SERVER_NAME = "Gas Power Station"
    PRODUCT_NAME = "gas-power-station"
    SOFTWARE_VERSION = SOFTWARE_VERSION

    def __init__(self, config: StationConfig) -> None:
        super().__init__(config)
        self.config = config

    async def setup_address_space(self) -> None:
        await components.build(self.server, self.ns, self.config)
        self.gas_connection = GasConnection(self.server, self.ns, self.config)
        self.tank = Tank(self.server, self.ns, self.config)
        self.turbine = Turbine(self.server, self.ns, self.config)
        self.generator = Generator(
            self.server, self.ns, self.config, self.tank, self.turbine
        )
        self.station = Station(
            self.server, self.ns, self.config, self.tank, self.turbine, self.generator
        )

    async def set_tickgen_connected(self, connected: bool) -> None:
        """Publish whether the station is subscribed to TickGen."""
        await self.station.set_tickgen_connected(connected)

    async def step(
        self, number: int, simulation_time: datetime, tick_minutes: int
    ) -> None:
        """Run one tick.

        The generator reads the rate the turbine wrote in this tick; the tank
        is emptied last, after the turbine decided on its level.
        """
        hours = tick_minutes / 60.0
        await self.turbine.apply_tick(simulation_time, hours)
        await self.generator.apply_tick(simulation_time, hours)
        await self.tank.apply_tick(simulation_time, hours)
        await self.station.apply_tick(number, simulation_time, hours)
        logger.info(
            "tick %s: station produces %.1f kW, state %s",
            number,
            await self.generator.power.read_value(),
            (await self.station.state_name()),
        )
