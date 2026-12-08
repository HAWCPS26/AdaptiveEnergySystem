"""OPC UA type-model tests using an independent client session."""

import socket
import unittest

from asyncua import Client, ua
from meta_server import NAMESPACE_URI, MetaServer, ServerConfig

KILOWATT_DATA_TYPE_ID = 2001


class TypeModelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.url = f"opc.tcp://127.0.0.1:{port}/AdaptiveEnergySystem/MetaServer"
        self.meta_server = MetaServer(
            ServerConfig(
                host="127.0.0.1",
                port=port,
                discovery_url=self.url,
            )
        )
        await self.meta_server.setup()
        await self.meta_server.start_server()
        self.client = Client(self.url)
        await self.client.connect()
        self.ns = await self.client.get_namespace_index(NAMESPACE_URI)

    async def asyncTearDown(self) -> None:
        await self.client.disconnect()
        await self.meta_server.stop()

    async def test_server_exposes_only_kilowatt_data_type(self) -> None:
        endpoints = await self.client.get_endpoints()
        self.assertEqual(len(endpoints), 1)
        self.assertEqual(endpoints[0].EndpointUrl, self.url)
        self.assertEqual(
            endpoints[0].Server.ApplicationUri,
            "urn:AdaptiveEnergySystem:MetaServer",
        )

        base_object_type = self.client.get_node(ua.ObjectIds.BaseObjectType)
        object_type_children = await base_object_type.get_references(
            ua.ObjectIds.HasSubtype,
            ua.BrowseDirection.Forward,
            nodeclassmask=ua.NodeClass.ObjectType,
        )
        self.assertFalse(
            any(reference.NodeId.NamespaceIndex == self.ns for reference in object_type_children)
        )

        kilowatt = self.client.get_node(ua.NodeId(KILOWATT_DATA_TYPE_ID, self.ns))
        self.assertEqual(await kilowatt.read_browse_name(), ua.QualifiedName("Kilowatt", self.ns))
        self.assertEqual(await kilowatt.read_node_class(), ua.NodeClass.DataType)
        is_abstract = await kilowatt.read_attribute(ua.AttributeIds.IsAbstract)
        self.assertFalse(is_abstract.Value.Value)

        parents = await kilowatt.get_references(
            ua.ObjectIds.HasSubtype,
            ua.BrowseDirection.Both,
            nodeclassmask=ua.NodeClass.DataType,
        )
        self.assertIn(ua.NodeId(ua.ObjectIds.Double), [reference.NodeId for reference in parents])

        double_subtypes = await self.client.get_node(ua.ObjectIds.Double).get_references(
            ua.ObjectIds.HasSubtype,
            ua.BrowseDirection.Forward,
            nodeclassmask=ua.NodeClass.DataType,
        )
        custom_data_types = [
            reference.NodeId
            for reference in double_subtypes
            if reference.NodeId.NamespaceIndex == self.ns
        ]
        self.assertEqual(custom_data_types, [ua.NodeId(KILOWATT_DATA_TYPE_ID, self.ns)])


if __name__ == "__main__":
    unittest.main()