"""OPC UA server exposing the shared adaptive-energy type model."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from asyncua import Server, ua

from .config import ServerConfig
from .constants import APPLICATION_URI, NAMESPACE_URI, SOFTWARE_VERSION
from .type_model import NodeMap, add_type_model

logger = logging.getLogger(__name__)


class MetaServer:
    """Serve shared OPC UA data types for network components to browse."""

    def __init__(self, config: ServerConfig) -> None:
        self.config = config
        self.server = Server()
        self.ns = 0
        self.type_nodes: NodeMap = {}
        self._stopped = asyncio.Event()
        self._started = False

    async def setup(self) -> None:
        """Initialize the endpoint and register the shared type model."""
        await self.server.init()
        await self.server.set_application_uri(APPLICATION_URI)
        self.server.product_uri = APPLICATION_URI
        self.server.set_server_name("Adaptive Energy System MetaServer")
        self.server.application_type = ua.ApplicationType.Server
        await self.server.set_build_info(
            APPLICATION_URI,
            "Adaptive Energy System",
            "MetaServer",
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
        self.type_nodes = await add_type_model(self.server, self.ns)

    async def start_server(self) -> None:
        """Open the OPC UA listener."""
        if self._started:
            return
        await self.server.start()
        for endpoint in self.server.iserver.endpoints:
            for token in endpoint.UserIdentityTokens:
                if token.TokenType == ua.UserTokenType.Anonymous:
                    token.PolicyId = "ANONYMOUS"
        self._started = True
        logger.info("MetaServer OPC UA endpoint: %s", self.config.endpoint_url())

    async def stop(self) -> None:
        """Close all OPC UA sessions and stop the listener."""
        self._stopped.set()
        if self._started:
            await self.server.stop()
            self._started = False

    def request_stop(self) -> None:
        """Ask run() to return; suitable for a process signal handler."""
        self._stopped.set()

    async def run(self) -> None:
        """Run until stop() is called or a process signal is received."""
        if not self._started:
            await self.start_server()
        try:
            await self._stopped.wait()
        finally:
            await self.stop()