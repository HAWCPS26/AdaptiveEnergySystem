"""Live OPC UA compatibility tests for EnergyStorage."""

import asyncio
import socket
import unittest

from aes_opcua import EndpointConfig, find_server_url
from asyncua import Client, Node, ua

from energystorage import EnergyStorageServer, ServerConfig
from energystorage.constants import (
    APPLICATION_URI,
    BASIC_ENERGY_STORAGE_TYPE_ID,
    ENERGY_STORAGE_TYPE_ID,
    NAMESPACE_URI,
    TIMED_ENERGY_STORAGE_TYPE_ID,
)
from energystorage.model import EnergyStorageType
from local_discovery import DiscoveryServer
from meta_server import MetaServer, ServerConfig as MetaServerConfig
from tickgen import ServerConfig as TickGenConfig, TickGenServer


def unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class EnergyStorageOpcUaTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        discovery_port = unused_port()
        self.discovery_url = (
            f"opc.tcp://127.0.0.1:{discovery_port}/AdaptiveEnergySystem/Discovery"
        )
        self.discovery = DiscoveryServer(
            EndpointConfig(
                host="127.0.0.1",
                port=discovery_port,
                discovery_url=self.discovery_url,
            )
        )
        await self.discovery.setup()
        await self.discovery.start_server()
        self.meta_port = unused_port()
        self.tickgen_port = unused_port()
        self.port = unused_port()
        self.meta_url = (
            f"opc.tcp://127.0.0.1:{self.meta_port}/AdaptiveEnergySystem/MetaServer"
        )
        self.url = f"opc.tcp://127.0.0.1:{self.port}/AdaptiveEnergySystem/EnergyStorage"
        self.tickgen_url = (
            f"opc.tcp://127.0.0.1:{self.tickgen_port}/AdaptiveEnergySystem/TickGen"
        )
        self.meta_server = MetaServer(
            MetaServerConfig(
                host="127.0.0.1",
                port=self.meta_port,
                discovery_url=self.meta_url,
            )
        )
        await self.meta_server.setup()
        await self.meta_server.start_server()
        self.tickgen = TickGenServer(
            TickGenConfig(
                host="127.0.0.1",
                port=self.tickgen_port,
                discovery_url=self.tickgen_url,
                lds_url=self.discovery_url,
                tick_interval=0.15,
            )
        )
        await self.tickgen.setup()
        await self.tickgen.start_server()
        self.tickgen_client = Client(self.tickgen_url)
        await self.tickgen_client.connect()
        self.tickgen_ns = await self.tickgen_client.get_namespace_index(NAMESPACE_URI)
        self.storage_server = EnergyStorageServer(
            ServerConfig(
                host="127.0.0.1",
                port=self.port,
                discovery_url=self.url,
                lds_url=self.discovery_url,
                meta_server_url=self.meta_url,
            )
        )
        await self.storage_server.setup()
        await self.storage_server.start_server()
        self.storage_server.start_sync()
        self.client = Client(self.url)
        await self.client.connect()
        self.ns = await self.client.get_namespace_index(NAMESPACE_URI)
        await asyncio.wait_for(self.storage_server._tickgen_connected.wait(), timeout=10)

    async def asyncTearDown(self) -> None:
        await self.client.disconnect()
        await self.storage_server.stop()
        await self.tickgen_client.disconnect()
        await self.tickgen.stop()
        await self.meta_server.stop()
        await self.discovery.stop()

    def node(self, identifier: int | str) -> Node:
        return self.client.get_node(ua.NodeId(identifier, self.ns))

    async def child(self, parent: Node, name: str) -> Node:
        for child in await parent.get_children():
            browse_name = await child.read_browse_name()
            if browse_name.NamespaceIndex == self.ns and browse_name.Name == name:
                return child
        self.fail(f"{name!r} is not a child of {parent.nodeid}")

    async def start_ticks(self, count: int = 1) -> None:
        running = self.tickgen_client.get_node(
            ua.NodeId("TickGenerator.Running", self.tickgen_ns)
        )

        async def wait_until_stopped() -> None:
            while await running.read_value():
                await asyncio.sleep(0.01)

        await asyncio.wait_for(wait_until_stopped(), timeout=3)
        await self.tickgen_client.get_node(
            ua.NodeId("TickGenerator", self.tickgen_ns)
        ).call_method(
            ua.NodeId("TickGenerator.Start", self.tickgen_ns),
            ua.Variant(count, ua.VariantType.UInt64),
        )

    async def wait_for_tick_write(self, node: Node, previous_timestamp) -> ua.DataValue:
        async def wait_for_update() -> ua.DataValue:
            while True:
                data_value = await node.read_data_value()
                if data_value.SourceTimestamp != previous_timestamp:
                    return data_value
                await asyncio.sleep(0.01)

        return await asyncio.wait_for(wait_for_update(), timeout=3)

    async def test_registers_with_local_discovery_server(self) -> None:
        async def lookup() -> str:
            while True:
                try:
                    return await find_server_url(self.discovery_url, APPLICATION_URI)
                except LookupError:
                    await asyncio.sleep(0.05)

        self.assertEqual(await asyncio.wait_for(lookup(), timeout=5), self.url)

    async def test_type_hierarchy_and_product_instances_are_published(self) -> None:
        base_type = self.node(ENERGY_STORAGE_TYPE_ID)
        basic_type = self.node(BASIC_ENERGY_STORAGE_TYPE_ID)
        timed_type = self.node(TIMED_ENERGY_STORAGE_TYPE_ID)
        self.assertEqual(await base_type.read_node_class(), ua.NodeClass.ObjectType)
        tesla_type = await self.child(basic_type, "Tesla Megapack 2 XL")
        vw_type = await self.child(timed_type, "VW ID.3")
        self.assertEqual(await tesla_type.read_node_class(), ua.NodeClass.ObjectType)
        self.assertEqual(await vw_type.read_node_class(), ua.NodeClass.ObjectType)

        folder = await self.child(self.client.nodes.objects, "EnergyStorage")
        instances = await folder.get_children()
        self.assertEqual(len(instances), 4)
        names = {(await instance.read_browse_name()).Name for instance in instances}
        self.assertEqual(names, {storage_type.value for storage_type in EnergyStorageType})

    async def test_power_and_energy_values_use_meta_server_data_types(self) -> None:
        kilowatt = self.client.get_node(self.storage_server.kilowatt_node_id)
        self.assertEqual(await kilowatt.read_node_class(), ua.NodeClass.DataType)
        self.assertEqual(
            await kilowatt.read_browse_name(),
            ua.QualifiedName("Kilowatt", self.ns),
        )
        self.assertEqual(
            kilowatt.nodeid.Identifier,
            self.meta_server.type_nodes["Kilowatt"].nodeid.Identifier,
        )
        kilowatt_hour = self.client.get_node(self.storage_server.kilowatt_hour_node_id)
        self.assertEqual(await kilowatt_hour.read_node_class(), ua.NodeClass.DataType)
        self.assertEqual(
            await kilowatt_hour.read_browse_name(),
            ua.QualifiedName("KilowattHour", self.ns),
        )
        self.assertEqual(
            kilowatt_hour.nodeid.Identifier,
            self.meta_server.type_nodes["KilowattHour"].nodeid.Identifier,
        )

        base_type = self.node(ENERGY_STORAGE_TYPE_ID)
        energy_stored_type = await self.child(base_type, "EnergyStored")
        self.assertEqual(await energy_stored_type.read_data_type(), kilowatt_hour.nodeid)
        capacity_type = await self.child(base_type, "Capacity")
        self.assertEqual(await capacity_type.read_data_type(), kilowatt_hour.nodeid)
        for property_name in ("MaxCharge", "MaxDischarge"):
            base_property = await self.child(base_type, property_name)
            self.assertEqual(await base_property.read_data_type(), kilowatt.nodeid)
        for variable_name in ("Power", "ExpectedPower"):
            variable = await self.child(base_type, variable_name)
            self.assertEqual(await variable.read_node_class(), ua.NodeClass.Variable)
            self.assertEqual(await variable.read_data_type(), kilowatt.nodeid)
        for method_name in ("Charge", "Discharge"):
            method = await self.child(base_type, method_name)
            input_arguments = await method.get_child("0:InputArguments")
            (power,) = await input_arguments.read_value()
            self.assertEqual(power.DataType, kilowatt.nodeid)

        folder = await self.child(self.client.nodes.objects, "EnergyStorage")
        tesla = await self.child(folder, "Tesla Megapack 2 XL")
        for property_name, expected_value in (
            ("MaxCharge", 979.0),
            ("MaxDischarge", 979.0),
        ):
            power_property = await self.child(tesla, property_name)
            self.assertEqual(await power_property.read_data_type(), kilowatt.nodeid)
            self.assertEqual(await power_property.read_value(), expected_value)
            units = await self.child(power_property, "EngineeringUnits")
            self.assertEqual((await units.read_value()).DisplayName.Text, "kW")

    async def test_charge_and_discharge_apply_on_tick_and_refresh_timestamps(self) -> None:
        storage = await self.child(
            await self.child(self.client.nodes.objects, "EnergyStorage"),
            "Tesla Megapack 2 XL",
        )
        capacity = await self.child(storage, "Capacity")
        self.assertEqual(await capacity.read_value(), 3916.0)
        self.assertEqual(
            await capacity.read_data_type(),
            self.storage_server.kilowatt_hour_node_id,
        )
        units_property = await self.child(capacity, "EngineeringUnits")
        units = await units_property.read_value()
        self.assertEqual(units.DisplayName.Text, "kWh")

        energy_stored = await self.child(storage, "EnergyStored")
        power = await self.child(storage, "Power")
        expected_power = await self.child(storage, "ExpectedPower")
        self.assertEqual(await energy_stored.read_value(), 0.0)
        self.assertEqual(
            await energy_stored.read_data_type(),
            self.storage_server.kilowatt_hour_node_id,
        )
        initial_energy = await energy_stored.read_data_value()
        await storage.call_method(
            f"{self.ns}:Charge",
            ua.Variant(979.0, ua.VariantType.Double),
        )
        self.assertEqual(await energy_stored.read_value(), 0.0)
        self.assertEqual(await power.read_value(), -979.0)
        self.assertEqual(await expected_power.read_value(), 0.0)
        await self.start_ticks()
        charged_state = await self.wait_for_tick_write(
            energy_stored,
            initial_energy.SourceTimestamp,
        )
        self.assertEqual(charged_state.Value.Value, 244.75)
        self.assertEqual(await power.read_value(), 0.0)
        self.assertEqual(await expected_power.read_value(), -979.0)

        first_power_update = await power.read_data_value()
        first_expected_update = await expected_power.read_data_value()
        first_energy_update = await energy_stored.read_data_value()
        await self.start_ticks()
        idle_power_update = await self.wait_for_tick_write(
            power,
            first_power_update.SourceTimestamp,
        )
        idle_expected_update = await self.wait_for_tick_write(
            expected_power,
            first_expected_update.SourceTimestamp,
        )
        idle_energy_update = await self.wait_for_tick_write(
            energy_stored,
            first_energy_update.SourceTimestamp,
        )
        self.assertEqual(idle_power_update.Value.Value, 0.0)
        self.assertEqual(idle_expected_update.Value.Value, 0.0)
        self.assertEqual(idle_energy_update.Value.Value, 244.75)

        await storage.call_method(
            f"{self.ns}:Discharge",
            ua.Variant(100.0, ua.VariantType.Double),
        )
        self.assertEqual(await power.read_value(), 100.0)
        self.assertEqual(await expected_power.read_value(), 0.0)
        before_discharge = await energy_stored.read_data_value()
        await self.start_ticks()
        discharged_state = await self.wait_for_tick_write(
            energy_stored,
            before_discharge.SourceTimestamp,
        )
        self.assertEqual(discharged_state.Value.Value, 219.75)
        self.assertEqual(await power.read_value(), 0.0)
        self.assertEqual(await expected_power.read_value(), 100.0)

    async def test_multiple_method_calls_accumulate_before_tick(self) -> None:
        storage = await self.child(
            await self.child(self.client.nodes.objects, "EnergyStorage"),
            "Tesla Megapack 2 XL",
        )
        energy_stored = await self.child(storage, "EnergyStored")
        power = await self.child(storage, "Power")
        expected_power = await self.child(storage, "ExpectedPower")

        await storage.call_method(
            f"{self.ns}:Charge",
            ua.Variant(100.0, ua.VariantType.Double),
        )
        await storage.call_method(
            f"{self.ns}:Charge",
            ua.Variant(200.0, ua.VariantType.Double),
        )
        await storage.call_method(
            f"{self.ns}:Discharge",
            ua.Variant(50.0, ua.VariantType.Double),
        )
        self.assertEqual(await power.read_value(), -250.0)
        self.assertEqual(await expected_power.read_value(), 0.0)

        before_tick = await energy_stored.read_data_value()
        await self.start_ticks()
        applied_state = await self.wait_for_tick_write(
            energy_stored,
            before_tick.SourceTimestamp,
        )
        self.assertEqual(applied_state.Value.Value, 62.5)
        self.assertEqual(await power.read_value(), 0.0)
        self.assertEqual(await expected_power.read_value(), -250.0)

    async def test_timed_vehicle_exposes_reserve_and_enforces_it(self) -> None:
        storage = await self.child(
            await self.child(self.client.nodes.objects, "EnergyStorage"),
            "VW ID.3",
        )
        min_soc = await self.child(storage, "MinSOC")
        self.assertEqual(await min_soc.read_value(), 20.0)
        energy_stored = await self.child(storage, "EnergyStored")
        await storage.call_method(
            f"{self.ns}:Charge",
            ua.Variant(11.0, ua.VariantType.Double),
        )
        before_charge = await energy_stored.read_data_value()
        await self.start_ticks()
        await self.wait_for_tick_write(energy_stored, before_charge.SourceTimestamp)
        await storage.call_method(
            f"{self.ns}:Discharge",
            ua.Variant(11.0, ua.VariantType.Double),
        )
        before_discharge = await energy_stored.read_data_value()
        await self.start_ticks()
        await self.wait_for_tick_write(energy_stored, before_discharge.SourceTimestamp)
        self.assertAlmostEqual(await energy_stored.read_value(), 2.75)


if __name__ == "__main__":
    unittest.main()