"""OPC UA server that publishes aggregate power values."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from datetime import datetime, timezone
from typing import Any

from asyncua import Client, Node, Server, ua

from .clients import SourceClient, TickGenClient
from .config import AggregatorConfig
from .constants import APPLICATION_URI, NAMESPACE_URI, SOFTWARE_VERSION
from .model import PowerTotals

logger = logging.getLogger(__name__)

DISCOVERY_INTERVAL_SECONDS = 5.0
IGNORED_APPLICATION_URIS = {
    APPLICATION_URI,
    "urn:AdaptiveEnergySystem:Discovery",
    "urn:AdaptiveEnergySystem:TickGen",
}


class PowerAggregatorServer:
    """Aggregate subscribed sources and expose their totals over OPC UA."""

    def __init__(self, config: AggregatorConfig) -> None:
        self.config = config
        self.totals = PowerTotals()
        self.server = Server()
        self.ns = 0
        self.variables: dict[str, Node] = {}
        self._tickgen_connected = False
        self._stopped = asyncio.Event()
        self._tasks: set[asyncio.Task[None]] = set()
        self._source_tasks: dict[str, asyncio.Task[None]] = {}
        self._started = False
        self._sync_started = False

    async def setup(self) -> None:
        await self.server.init()
        await self.server.set_application_uri(APPLICATION_URI)
        self.server.product_uri = APPLICATION_URI
        self.server.set_server_name("Adaptive Energy System Power Aggregator")
        self.server.application_type = ua.ApplicationType.Server
        await self.server.set_build_info(
            APPLICATION_URI,
            "Adaptive Energy System",
            "PowerAggregator",
            SOFTWARE_VERSION,
            "1",
            datetime.now(timezone.utc),
        )
        self.server.set_endpoint(self.config.endpoint_url())
        self.server.socket_address = (self.config.host, self.config.port)
        self.server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
        self.server.set_identity_tokens([ua.AnonymousIdentityToken])
        self.server.set_match_discovery_endpoint_url(False)
        self.server.set_match_discovery_client_ip(False)

        self.ns = await self.server.register_namespace(NAMESPACE_URI)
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
        for name, value, variant_type, data_type, description in variable_specs:
            variable = await aggregate_object.add_variable(
                self._node_id(f"PowerAggregator.{name}"),
                self._qualified_name(name),
                ua.Variant(value, variant_type),
                datatype=ua.NodeId(data_type),
            )
            await variable.write_attribute(
                ua.AttributeIds.Description,
                ua.DataValue(ua.Variant(ua.LocalizedText(description))),
            )
            self.variables[name] = variable

    async def start_server(self) -> None:
        if self._started:
            return
        await self.server.start()
        for endpoint in self.server.iserver.endpoints:
            for token in endpoint.UserIdentityTokens:
                if token.TokenType == ua.UserTokenType.Anonymous:
                    token.PolicyId = "ANONYMOUS"
        self._started = True
        logger.info("Power aggregator endpoint: %s", self.config.endpoint_url())

    def start_sync(self) -> None:
        """Start all source subscriptions and the TickGen subscription."""
        if self._sync_started:
            return
        self._sync_started = True
        for url in self.config.source_urls:
            self._ensure_source(url)
        if self.config.lds_url:
            self._spawn(self._discover_sources(), "discovery")
        tickgen = TickGenClient(
            self.config.tickgen_url,
            self._on_tick,
            self._set_tickgen_connected,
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
                client = Client(self.config.lds_url)
                servers = await client.connect_and_find_servers()
                for description in servers:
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
        self._stopped.set()
        current = asyncio.current_task()
        tasks = [task for task in self._tasks if task is not current]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._source_tasks.clear()
        if self._started:
            await self.server.stop()
            self._started = False
        self._sync_started = False

    def request_stop(self) -> None:
        self._stopped.set()

    async def run(self) -> None:
        if not self._started:
            await self.start_server()
        try:
            await self._stopped.wait()
        finally:
            await self.stop()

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

    async def _on_tick(self, tick: int) -> None:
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

    def _spawn(
        self,
        coroutine: Coroutine[Any, Any, None],
        name: str,
    ) -> asyncio.Task[None]:
        task = asyncio.create_task(coroutine, name=f"power-aggregator-{name}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _node_id(self, identifier: str) -> ua.NodeId:
        return ua.NodeId(identifier, self.ns, ua.NodeIdType.String)

    def _qualified_name(self, name: str) -> ua.QualifiedName:
        return ua.QualifiedName(name, self.ns)
