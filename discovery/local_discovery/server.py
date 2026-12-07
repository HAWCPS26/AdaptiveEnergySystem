"""Small standalone OPC UA Local Discovery Server."""

from aes_opcua import DISCOVERY_APPLICATION_URI, OpcUaService
from asyncua import ua

APPLICATION_URI = DISCOVERY_APPLICATION_URI


class DiscoveryServer(OpcUaService):
    """AsyncUA's standard server registry exposed as a separate service."""

    APPLICATION_URI = APPLICATION_URI
    SERVER_NAME = "Adaptive Energy System Discovery"
    PRODUCT_NAME = "LocalDiscoveryServer"
    APPLICATION_TYPE = ua.ApplicationType.DiscoveryServer
    NAMESPACE = None
    REGISTER_WITH_LDS = False

    async def setup_address_space(self) -> None:
        """The standard discovery services need no custom address space."""
