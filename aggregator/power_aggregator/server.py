"""OPC UA server that publishes aggregate power values."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from aes_opcua import (
    DISCOVERY_APPLICATION_URI,
    TICKGEN_APPLICATION_URI,
    OpcUaService,
    TickGenClient,
    find_servers,
)
from asyncua import ua

from .clients import SourceClient
from .config import AggregatorConfig
from .constants import APPLICATION_URI, SOFTWARE_VERSION
from .model import PowerTotals

logger = logging.getLogger(__name__)

DISCOVERY_INTERVAL_SECONDS = 5.0
IGNORED_APPLICATION_URIS = {
    APPLICATION_URI,
    DISCOVERY_APPLICATION_URI,
    TICKGEN_APPLICATION_URI,
}


class PowerAggregatorServer(OpcUaService):
    """Aggregate subscribed sources and expose their totals over OPC UA."""

    APPLICATION_URI = APPLICATION_URI
    SERVER_NAME = "Adaptive Energy System Power Aggregator"
    PRODUCT_NAME = "PowerAggregator"
    SOFTWARE_VERSION = SOFTWARE_VERSION

    def __init__(self, config: AggregatorConfig) -> None:
        super().__init__(config)
        self.totals = PowerTotals()
        self._tickgen_connected = False
        self._source_tasks: dict[str, asyncio.Task[None]] = {}
        self._sync_started = False

    async def setup_address_space(self) -> None:
        aggregate_object = await self.server.nodes.objects.add_object(
            self._node_id("PowerAggregator"),
            self._qualified_name("PowerAggregator"),
        )
        snapshot = self.totals.snapshot()
        variable_specs = (
            (
                "Power",
                snapshot.power,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Sum of Power from all connected sources in kW",
            ),
            (
                "ExpectedPower",
                snapshot.expected_power,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Sum of ExpectedPower from all connected sources in kW",
            ),
            (
                "SourceCount",
                snapshot.connected_sources,
                ua.VariantType.Int32,
                ua.ObjectIds.Int32,
                "Number of sources with active power subscriptions",
            ),
            (
                "TickGenConnected",
                self._tickgen_connected,
                ua.VariantType.Boolean,
                ua.ObjectIds.Boolean,
                "Whether the aggregator is subscribed to TickGen",
            ),
        )
        await self.add_variables(aggregate_object, "PowerAggregator", variable_specs)

    def start_sync(self) -> None:
        """Discover power sources and follow TickGen."""
        if self._sync_started:
            return
        self._sync_started = True
        self._spawn(self._discover_sources(), "discovery")
        tickgen = TickGenClient(
            lds_url=self.config.lds_url,
            on_tick=self._on_tick,
            on_connection_change=self._set_tickgen_connected,
            client_name="Power Aggregator TickGen Client",
            client_application_uri="urn:AdaptiveEnergySystem:PowerAggregator:TickGenClient",
        )
        self._spawn(tickgen.run(), "tickgen")

    def _ensure_source(self, url: str) -> None:
        if url in self._source_tasks:
            return
        source = SourceClient(url, self._on_source_values, self._on_source_removed)
        self._source_tasks[url] = self._spawn(source.run(), f"source-{url}")

    async def _discover_sources(self) -> None:
        while True:
            try:
                for description in await find_servers(self.config.lds_url):
                    if description.ApplicationUri in IGNORED_APPLICATION_URIS:
                        continue
                    for url in description.DiscoveryUrls or []:
                        self._ensure_source(url)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - the LDS may not be ready yet
                logger.warning("LDS lookup failed (%s); retrying", error)
            await asyncio.sleep(DISCOVERY_INTERVAL_SECONDS)

    async def stop(self) -> None:
        await super().stop()
        self._source_tasks.clear()
        self._sync_started = False

    async def _on_source_values(
        self,
        source: str,
        power: float,
        expected_power: float,
    ) -> None:
        self.totals.update(source, power, expected_power)
        await self._publish_snapshot()

    async def _on_source_removed(self, source: str) -> None:
        self.totals.remove(source)
        await self._publish_snapshot()

    async def _set_tickgen_connected(self, connected: bool) -> None:
        self._tickgen_connected = connected
        await self._publish_snapshot()

    async def _on_tick(
        self,
        tick: int,
        _simulation_time: datetime,
        _tick_minutes: int,
    ) -> None:
        await self._publish_snapshot()
        snapshot = self.totals.snapshot()
        logger.info(
            "Aggregate tick %s: power=%.3f kW expected_power=%.3f kW sources=%s",
            tick,
            snapshot.power,
            snapshot.expected_power,
            snapshot.connected_sources,
        )

    async def _publish_snapshot(self) -> None:
        snapshot = self.totals.snapshot()
        now = datetime.now(timezone.utc)
        values = (
            ("Power", snapshot.power, ua.VariantType.Double),
            ("ExpectedPower", snapshot.expected_power, ua.VariantType.Double),
            ("SourceCount", snapshot.connected_sources, ua.VariantType.Int32),
            (
                "TickGenConnected",
                self._tickgen_connected,
                ua.VariantType.Boolean,
            ),
        )
        for name, value, variant_type in values:
            await self.variables[name].write_value(
                ua.DataValue(
                    Value=ua.Variant(value, variant_type),
                    SourceTimestamp=now,
                )
            )
