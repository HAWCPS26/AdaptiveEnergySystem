"""Small standalone OPC UA Local Discovery Server."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from asyncua import Server, ua

APPLICATION_URI = "urn:AdaptiveEnergySystem:Discovery"
logger = logging.getLogger(__name__)


class DiscoveryServer:
    """AsyncUA's standard server registry exposed as a separate service."""

    def __init__(self, host: str, port: int, endpoint_url: str) -> None:
        self.host = host
        self.port = port
        self.endpoint_url = endpoint_url
        self.server = Server()
        self._stopped = asyncio.Event()
        self._started = False

    async def setup(self) -> None:
        await self.server.init()
        await self.server.set_application_uri(APPLICATION_URI)
        self.server.product_uri = APPLICATION_URI
        self.server.set_server_name("Adaptive Energy System Discovery")
        self.server.application_type = ua.ApplicationType.DiscoveryServer
        await self.server.set_build_info(
            APPLICATION_URI,
            "Adaptive Energy System",
            "LocalDiscoveryServer",
            "0.1.0",
            "1",
            datetime.now(timezone.utc),
        )
        self.server.set_endpoint(self.endpoint_url)
        self.server.socket_address = (self.host, self.port)
        self.server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
        self.server.set_identity_tokens([ua.AnonymousIdentityToken])
        self.server.set_match_discovery_endpoint_url(False)
        self.server.set_match_discovery_client_ip(False)

    async def start_server(self) -> None:
        if self._started:
            return
        await self.server.start()
        self._started = True
        logger.info("OPC UA discovery endpoint: %s", self.endpoint_url)

    async def stop(self) -> None:
        self._stopped.set()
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
