"""Example OPC UA server importing its Kilowatt DataType from MetaServer."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from asyncua import Client, Node, Server, ua

from .config import ServerConfig
from .constants import (
    APPLICATION_URI,
    CURRENT_POWER_OUTPUT_ID,
    EXAMPLE_POWER_PLANT_ID,
    EXAMPLE_POWER_PLANT_TYPE_ID,
    KILOWATT_DATA_TYPE_NAME,
    NAMESPACE_URI,
    SOFTWARE_VERSION,
)

logger = logging.getLogger(__name__)
CONNECT_RETRY_SECONDS = 1.0


@dataclass(frozen=True, slots=True)
class ImportedDataType:
    node_id: ua.NodeId
    name: str
    description: str
    base_type: ua.NodeId


class ExampleServer:
    """Publish an example object type whose power member uses MetaServer's Kilowatt."""

    def __init__(self, config: ServerConfig) -> None:
        self.config = config
        self.server = Server()
        self.ns = 0
        self.kilowatt_node_id = ua.NodeId()
        self.power_variable: Node | None = None
        self._stopped = asyncio.Event()
        self._started = False

    async def setup(self) -> None:
        """Import Kilowatt, then build the example model without opening the listener."""
        await self.server.init()
        await self.server.set_application_uri(APPLICATION_URI)
        self.server.product_uri = APPLICATION_URI
        self.server.set_server_name("Adaptive Energy System Example Server")
        self.server.application_type = ua.ApplicationType.Server
        await self.server.set_build_info(
            APPLICATION_URI,
            "Adaptive Energy System",
            "ExampleServer",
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

        remote_type = await self._fetch_kilowatt_type()
        self.ns = await self.server.register_namespace(NAMESPACE_URI)
        local_type_id = ua.NodeId(
            remote_type.node_id.Identifier,
            self.ns,
            remote_type.node_id.NodeIdType,
        )
        local_type = await self.server.get_node(remote_type.base_type).add_data_type(
            local_type_id,
            ua.QualifiedName(remote_type.name, self.ns),
            remote_type.description,
        )
        self.kilowatt_node_id = local_type.nodeid

        power_plant_type = await self.server.nodes.base_object_type.add_object_type(
            self._node_id(EXAMPLE_POWER_PLANT_TYPE_ID),
            self._qualified_name("ExamplePowerPlantType"),
        )
        self.power_variable = await power_plant_type.add_variable(
            self._node_id(CURRENT_POWER_OUTPUT_ID),
            self._qualified_name("CurrentPowerOutput"),
            ua.Variant(0.0, ua.VariantType.Double),
            datatype=self.kilowatt_node_id,
        )
        await self.power_variable.set_modelling_rule(True)

        await self.server.nodes.objects.add_object(
            self._node_id(EXAMPLE_POWER_PLANT_ID),
            self._qualified_name("ExamplePowerPlant"),
            objecttype=power_plant_type.nodeid,
        )

    async def _fetch_kilowatt_type(self) -> ImportedDataType| None:
        """Read and validate the shared type from MetaServer, retrying its startup."""
        while True:
            client = Client(self.config.meta_server_url)
            try:
                await client.connect()
            except Exception as error:
                logger.warning(
                    "MetaServer is not available at %s (%s); retrying in %.1f seconds",
                    self.config.meta_server_url,
                    error,
                    CONNECT_RETRY_SECONDS,
                )
                await asyncio.sleep(CONNECT_RETRY_SECONDS)
                continue
            try:
                return await self._read_kilowatt_type(client)
            finally:
                await client.disconnect()

    async def _read_kilowatt_type(self, client: Client) -> ImportedDataType| None:
        namespace_index = await client.get_namespace_index(NAMESPACE_URI)
        double_type = client.get_node(ua.ObjectIds.Double)
        subtypes = await double_type.get_references(
            ua.ObjectIds.HasSubtype,
            ua.BrowseDirection.Forward,
            nodeclassmask=ua.NodeClass.DataType,
        )
        matches = [
            reference
            for reference in subtypes
            if reference.BrowseName.Name == KILOWATT_DATA_TYPE_NAME
            and reference.BrowseName.NamespaceIndex == namespace_index
        ]
        if len(matches) != 1:
            raise RuntimeError(
                f"MetaServer must expose exactly one {KILOWATT_DATA_TYPE_NAME} subtype of Double; "
                f"found {len(matches)}"
            )

        type_node = client.get_node(matches[0].NodeId)
        if await type_node.read_node_class() != ua.NodeClass.DataType:
            raise RuntimeError(f"MetaServer node {type_node.nodeid} is not a DataType")
        is_abstract = await type_node.read_attribute(ua.AttributeIds.IsAbstract)
        if is_abstract.Value.Value:
            raise RuntimeError(f"MetaServer's {KILOWATT_DATA_TYPE_NAME} DataType is abstract")

        parent_refs = await type_node.get_references(
            ua.ObjectIds.HasSubtype,
            ua.BrowseDirection.Inverse,
            nodeclassmask=ua.NodeClass.DataType,
        )
        double_node_id = ua.NodeId(ua.ObjectIds.Double)
        if double_node_id not in [reference.NodeId for reference in parent_refs]:
            raise RuntimeError(f"MetaServer's {KILOWATT_DATA_TYPE_NAME} is not derived from Double")

        description_value = await type_node.read_attribute(ua.AttributeIds.Description)
        localized_description = description_value.Value.Value
        description = localized_description.Text if localized_description else ""
        return ImportedDataType(
            node_id=type_node.nodeid,
            name=(await type_node.read_browse_name()).Name,
            description=description,
            base_type=double_node_id,
        )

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
        logger.info("ExampleServer OPC UA endpoint: %s", self.config.endpoint_url())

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

    def _node_id(self, identifier: int) -> ua.NodeId:
        return ua.NodeId(identifier, self.ns, ua.NodeIdType.Numeric)

    def _qualified_name(self, name: str) -> ua.QualifiedName:
        return ua.QualifiedName(name, self.ns)