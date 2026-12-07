"""Reusable AsyncUA server lifecycle and LDS registration."""

from __future__ import annotations

import asyncio
import logging
import signal
from collections.abc import Coroutine
from datetime import datetime, timezone
from typing import Any

from asyncua import Node, Server, ua

from .config import EndpointConfig
from .constants import NAMESPACE_URI

logger = logging.getLogger(__name__)


class OpcUaService:
    """Base class for an OPC UA server with managed background tasks."""

    APPLICATION_URI = ""
    SERVER_NAME = ""
    PRODUCT_NAME = ""
    SOFTWARE_VERSION = "0.1.0"
    APPLICATION_TYPE = ua.ApplicationType.Server
    NAMESPACE = NAMESPACE_URI
    REGISTER_WITH_LDS = True

    def __init__(self, config: EndpointConfig) -> None:
        self.config = config
        self.server = Server()
        self.ns = 0
        self.nodes: dict[str, ua.NodeId] = {}
        self.variables: dict[str, Node] = {}
        self._stopped = asyncio.Event()
        self._tasks: set[asyncio.Task[None]] = set()
        self._started = False

    async def setup(self) -> None:
        """Initialize the endpoint, then let the service add its address space."""
        await self.server.init()
        await self.server.set_application_uri(self.APPLICATION_URI)
        self.server.product_uri = self.APPLICATION_URI
        self.server.set_server_name(self.SERVER_NAME)
        self.server.application_type = self.APPLICATION_TYPE
        await self.server.set_build_info(
            self.APPLICATION_URI,
            "Adaptive Energy System",
            self.PRODUCT_NAME,
            self.SOFTWARE_VERSION,
            "1",
            datetime.now(timezone.utc),
        )
        self.server.set_endpoint(self.config.endpoint_url())
        self.server.socket_address = (self.config.host, self.config.port)
        self.server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
        self.server.set_identity_tokens([ua.AnonymousIdentityToken])
        self.server.set_match_discovery_endpoint_url(False)
        self.server.set_match_discovery_client_ip(False)
        if self.NAMESPACE is not None:
            self.ns = await self.server.register_namespace(self.NAMESPACE)
        await self.setup_address_space()

    async def setup_address_space(self) -> None:
        raise NotImplementedError

    async def start_server(self) -> None:
        if self._started:
            return
        await self.server.start()
        for endpoint in self.server.iserver.endpoints:
            for token in endpoint.UserIdentityTokens:
                if token.TokenType == ua.UserTokenType.Anonymous:
                    token.PolicyId = "ANONYMOUS"
        self._started = True
        if self.REGISTER_WITH_LDS and self.config.lds_url:
            self._spawn(self._register_to_discovery(), "discovery-registration")
        logger.info("%s endpoint: %s", self.SERVER_NAME, self.config.endpoint_url())

    async def stop(self) -> None:
        self._stopped.set()
        current = asyncio.current_task()
        tasks = [task for task in self._tasks if task is not current]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        if self._started:
            await self.server.stop()
            self._started = False

    def request_stop(self) -> None:
        self._stopped.set()

    async def run(self) -> None:
        if not self._started:
            await self.start_server()
        try:
            await self._stopped.wait()
        finally:
            await self.stop()

    async def add_variables(
        self,
        parent: Node,
        object_name: str,
        specs: tuple[tuple[str, Any, ua.VariantType, int, str], ...],
    ) -> None:
        for name, value, variant_type, data_type, description in specs:
            node_id = self._node_id(f"{object_name}.{name}")
            variable = await parent.add_variable(
                node_id,
                self._qualified_name(name),
                ua.Variant(value, variant_type),
                datatype=ua.NodeId(data_type),
            )
            await variable.write_attribute(
                ua.AttributeIds.Description,
                ua.DataValue(ua.Variant(ua.LocalizedText(description))),
            )
            self.nodes[name] = node_id
            self.variables[name] = variable

    async def _register_to_discovery(self) -> None:
        while not self._stopped.is_set():
            try:
                await self.server.register_to_discovery(self.config.lds_url, period=30)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - the LDS may not be ready yet
                logger.warning("LDS registration failed (%s); retrying", error)
                await asyncio.sleep(1.0)
            else:
                logger.info("Registered %s with the LDS", self.APPLICATION_URI)
                return

    def _spawn(
        self,
        coroutine: Coroutine[Any, Any, None],
        name: str,
    ) -> asyncio.Task[None]:
        task = asyncio.create_task(coroutine, name=f"{self.PRODUCT_NAME}-{name}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _node_id(self, identifier: str) -> ua.NodeId:
        return ua.NodeId(identifier, self.ns, ua.NodeIdType.String)

    def _qualified_name(self, name: str) -> ua.QualifiedName:
        return ua.QualifiedName(name, self.ns)


async def run_service(service: OpcUaService) -> None:
    """Install common signal handlers and run a service until stopped."""
    loop = asyncio.get_running_loop()
    for signal_number in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signal_number, service.request_stop)
        except (NotImplementedError, RuntimeError):
            pass
    await service.run()
