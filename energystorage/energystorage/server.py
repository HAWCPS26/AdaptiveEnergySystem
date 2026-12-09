"""AsyncUA address space and runtime for energy-storage assets."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from asyncua import Client, Node, Server, ua, uamethod

from .config import ServerConfig
from .constants import (
    APPLICATION_URI,
    BASIC_ENERGY_STORAGE_TYPE_ID,
    ENERGY_STORAGE_TYPE_ID,
    KILOWATT_DATA_TYPE_NAME,
    KILOWATT_HOUR_DATA_TYPE_NAME,
    NAMESPACE_URI,
    RENAULT_5_TYPE_ID,
    SOFTWARE_VERSION,
    SUNGROW_POWERTITAN_TYPE_ID,
    TESLA_MEGAPACK_TYPE_ID,
    TIMED_ENERGY_STORAGE_TYPE_ID,
    VW_ID3_TYPE_ID,
)
from .model import EnergyStorage, EnergyStorageType, create_storage

logger = logging.getLogger(__name__)
CONNECT_RETRY_SECONDS = 1.0

_DEVICE_TYPES = (
    (EnergyStorageType.Tesla_Megapack_2_XL, TESLA_MEGAPACK_TYPE_ID),
    (EnergyStorageType.Sungrow_PowerTitan_3, SUNGROW_POWERTITAN_TYPE_ID),
    (EnergyStorageType.VW_ID_3, VW_ID3_TYPE_ID),
    (EnergyStorageType.Renault_5_E_Tech, RENAULT_5_TYPE_ID),
)


@dataclass(frozen=True, slots=True)
class ImportedDataType:
    node_id: ua.NodeId
    name: str
    description: str
    base_type: ua.NodeId


class _TickNotifications:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[int | None] = asyncio.Queue()
        self.initial = asyncio.Event()
        self.last_tick: int | None = None

    def status_change_notification(self, status: object) -> None:
        self.queue.put_nowait(None)

    def datachange_notification(
        self,
        node: object,
        value: int | float,
        data: object,
    ) -> None:
        if self.last_tick is None:
            self.last_tick = value
            self.initial.set()
        elif value != self.last_tick:
            self.last_tick = value
            if value:
                self.queue.put_nowait(value)


class EnergyStorageServer:
    """Publish the notebook's energy-storage types, assets, and OPC UA methods."""

    def __init__(self, config: ServerConfig) -> None:
        self.config = config
        self.server = Server()
        self.ns = 0
        self.kilowatt_node_id = ua.NodeId()
        self.kilowatt_hour_node_id = ua.NodeId()
        self.storages: dict[EnergyStorageType, EnergyStorage] = {}
        self.storage_nodes: dict[EnergyStorageType, Node] = {}
        self._method_handlers: list[_StorageMethodHandler] = []
        self._stopped = asyncio.Event()
        self._tickgen_connected = asyncio.Event()
        self._tick_task: asyncio.Task[None] | None = None
        self._started = False

    async def setup(self) -> None:
        """Initialize the endpoint and address space without opening the listener."""
        await self.server.init()
        await self.server.set_application_uri(APPLICATION_URI)
        self.server.product_uri = APPLICATION_URI
        self.server.set_server_name("Adaptive Energy System EnergyStorage")
        self.server.application_type = ua.ApplicationType.Server
        await self.server.set_build_info(
            APPLICATION_URI,
            "Adaptive Energy System",
            "EnergyStorage",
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

        remote_kilowatt = await self._fetch_data_type(KILOWATT_DATA_TYPE_NAME)
        remote_kilowatt_hour = await self._fetch_data_type(KILOWATT_HOUR_DATA_TYPE_NAME)
        self.ns = await self.server.register_namespace(NAMESPACE_URI)
        self.kilowatt_node_id = await self._import_data_type(remote_kilowatt)
        self.kilowatt_hour_node_id = await self._import_data_type(remote_kilowatt_hour)
        types = await self._add_types()
        await self._add_storage_instances(types)

    async def _fetch_data_type(self, name: str) -> ImportedDataType:
        """Read and validate a shared type from MetaServer, retrying its startup."""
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
                return await self._read_data_type(client, name)
            finally:
                await client.disconnect()

    async def _read_data_type(self, client: Client, name: str) -> ImportedDataType:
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
            if reference.BrowseName.Name == name
            and reference.BrowseName.NamespaceIndex == namespace_index
        ]
        if len(matches) != 1:
            raise RuntimeError(
                f"MetaServer must expose exactly one {name} subtype of Double; "
                f"found {len(matches)}"
            )

        type_node = client.get_node(matches[0].NodeId)
        if await type_node.read_node_class() != ua.NodeClass.DataType:
            raise RuntimeError(f"MetaServer node {type_node.nodeid} is not a DataType")
        is_abstract = await type_node.read_attribute(ua.AttributeIds.IsAbstract)
        if is_abstract.Value.Value:
            raise RuntimeError(f"MetaServer's {name} DataType is abstract")

        parent_refs = await type_node.get_references(
            ua.ObjectIds.HasSubtype,
            ua.BrowseDirection.Inverse,
            nodeclassmask=ua.NodeClass.DataType,
        )
        double_node_id = ua.NodeId(ua.ObjectIds.Double)
        if double_node_id not in [reference.NodeId for reference in parent_refs]:
            raise RuntimeError(f"MetaServer's {name} is not derived from Double")

        description_value = await type_node.read_attribute(ua.AttributeIds.Description)
        localized_description = description_value.Value.Value
        description = localized_description.Text if localized_description else ""
        return ImportedDataType(
            node_id=type_node.nodeid,
            name=(await type_node.read_browse_name()).Name,
            description=description,
            base_type=double_node_id,
        )

    async def _import_data_type(self, remote_type: ImportedDataType) -> ua.NodeId:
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
        return local_type.nodeid

    async def _add_types(self) -> dict[EnergyStorageType, Node]:
        base_type = await self.server.nodes.base_object_type.add_object_type(
            self._node_id(ENERGY_STORAGE_TYPE_ID),
            self._qualified_name("EnergyStorageType"),
        )
        await base_type.write_attribute(
            ua.AttributeIds.IsAbstract,
            ua.DataValue(ua.Variant(True, ua.VariantType.Boolean)),
        )
        await self._add_energy_stored(base_type)
        await self._add_power_variables(base_type)
        await self._add_property(
            base_type,
            "Capacity",
            "Base.Capacity",
            0.0,
            "KWH",
            datatype=self.kilowatt_hour_node_id,
        )
        await self._add_property(
            base_type,
            "MaxCharge",
            "Base.MaxCharge",
            0.0,
            "KWT",
            datatype=self.kilowatt_node_id,
        )
        await self._add_property(
            base_type,
            "MaxDischarge",
            "Base.MaxDischarge",
            0.0,
            "KWT",
            datatype=self.kilowatt_node_id,
        )
        await self._add_methods(base_type)

        basic_type = await base_type.add_object_type(
            self._node_id(BASIC_ENERGY_STORAGE_TYPE_ID),
            self._qualified_name("BasicEnergyStorageType"),
        )
        timed_type = await base_type.add_object_type(
            self._node_id(TIMED_ENERGY_STORAGE_TYPE_ID),
            self._qualified_name("TimedEnergyStorageType"),
        )
        await self._add_property(timed_type, "MinSOC", "Timed.MinSOC", 0.0, "P1")
        await self._add_property(
            timed_type,
            "TargetSOC",
            "Timed.TargetSOC",
            0.0,
            "P1",
        )
        await self._add_property(
            timed_type,
            "TargetTime",
            "Timed.TargetTime",
            0.0,
            "HUR",
        )

        types: dict[EnergyStorageType, Node] = {}
        for storage_type, type_id in _DEVICE_TYPES:
            parent_type = (
                timed_type
                if storage_type.get_params()["type"] == "timed"
                else basic_type
            )
            device_type = await parent_type.add_object_type(
                self._node_id(type_id),
                self._qualified_name(storage_type.value),
            )
            params = storage_type.get_params()
            await self._add_property(
                device_type,
                "Capacity",
                f"{type_id}.Capacity",
                float(params["capacity"]),
                "KWH",
                datatype=self.kilowatt_hour_node_id,
            )
            await self._add_property(
                device_type,
                "MaxCharge",
                f"{type_id}.MaxCharge",
                float(params["max_charge"]),
                "KWT",
                datatype=self.kilowatt_node_id,
            )
            await self._add_property(
                device_type,
                "MaxDischarge",
                f"{type_id}.MaxDischarge",
                float(params["max_discharge"]),
                "KWT",
                datatype=self.kilowatt_node_id,
            )
            if params["type"] == "timed":
                for name, key, suffix, unit in (
                    ("MinSOC", "min_soc_percent", "MinSOC", "P1"),
                    ("TargetSOC", "target_soc_percent", "TargetSOC", "P1"),
                    ("TargetTime", "target_time_hours", "TargetTime", "HUR"),
                ):
                    await self._add_property(
                        device_type,
                        name,
                        f"{type_id}.{suffix}",
                        float(params[key]),
                        unit,
                    )
            types[storage_type] = device_type
        return types

    async def _add_energy_stored(self, parent: Node) -> None:
        variable = await parent.add_variable(
            self._node_id("EnergyStorageType.EnergyStored"),
            self._qualified_name("EnergyStored"),
            ua.Variant(0.0, ua.VariantType.Double),
            datatype=self.kilowatt_hour_node_id,
        )
        await variable.set_modelling_rule(True)
        await self._add_engineering_units(variable, "EnergyStored.EngineeringUnits", "KWH")

    async def _add_power_variables(self, parent: Node) -> None:
        variables = (
            (
                "Power",
                "EnergyStorageType.Power",
                "Signed power in kW; positive values draw power to charge, "
                "negative values export power while discharging",
            ),
            (
                "ExpectedPower",
                "EnergyStorageType.ExpectedPower",
                "Requested power setpoint in kW, equal to Power until the next tick",
            ),
        )
        for name, identifier, description in variables:
            variable = await parent.add_variable(
                self._node_id(identifier),
                self._qualified_name(name),
                ua.Variant(0.0, ua.VariantType.Double),
                datatype=self.kilowatt_node_id,
            )
            await variable.set_modelling_rule(True)
            await variable.write_attribute(
                ua.AttributeIds.Description,
                ua.DataValue(ua.Variant(ua.LocalizedText(description))),
            )
            await self._add_engineering_units(
                variable,
                f"{name}.EngineeringUnits",
                "KWT",
            )

    async def _add_property(
        self,
        parent: Node,
        name: str,
        identifier: str,
        value: float,
        unit_code: str,
        datatype: ua.NodeId | int | None = None,
    ) -> Node:
        variable = await parent.add_property(
            self._node_id(f"{identifier}.{name}"),
            self._qualified_name(name),
            value,
            varianttype=ua.VariantType.Double,
            datatype=datatype,
        )
        await variable.set_modelling_rule(True)
        await self._add_engineering_units(
            variable,
            f"{identifier}.{name}.EngineeringUnits",
            unit_code,
        )
        return variable

    async def _add_engineering_units(
        self,
        variable: Node,
        identifier: str,
        unit_code: str,
    ) -> None:
        units = _unit_details(unit_code)
        engineering_units = ua.EUInformation(
            NamespaceUri="http://www.opcfoundation.org/UA/units/un/cefact",
            UnitId=int.from_bytes(unit_code.encode("ascii"), byteorder="big"),
            DisplayName=ua.LocalizedText(units[0]),
            Description=ua.LocalizedText(units[1]),
        )
        property_node = await variable.add_property(
            self._node_id(f"{identifier}.EngineeringUnits"),
            self._qualified_name("EngineeringUnits"),
            engineering_units,
            varianttype=ua.VariantType.ExtensionObject,
            datatype=ua.ObjectIds.EUInformation,
        )
        await property_node.set_modelling_rule(True)

    async def _add_methods(self, parent: Node) -> None:
        input_arguments = (
            self._argument(
                "Power",
                "Requested power in kilowatts",
                self.kilowatt_node_id,
            ),
        )
        output_arguments: tuple[ua.Argument, ...] = ()
        for name, identifier in (
            ("Charge", "EnergyStorageType.Charge"),
            ("Discharge", "EnergyStorageType.Discharge"),
        ):
            method = await parent.add_method(
                self._node_id(identifier),
                self._qualified_name(name),
                self._unimplemented_method,
                input_arguments,
                output_arguments,
            )
            await method.set_modelling_rule(True)

    @staticmethod
    def _argument(
        name: str,
        description: str,
        data_type: ua.NodeId | ua.ObjectIds,
    ) -> ua.Argument:
        argument = ua.Argument()
        argument.Name = name
        argument.Description = ua.LocalizedText(description)
        argument.DataType = (
            data_type if isinstance(data_type, ua.NodeId) else ua.NodeId(data_type)
        )
        argument.ValueRank = ua.ValueRank.Scalar
        return argument

    @staticmethod
    @uamethod
    async def _unimplemented_method(parent: Node, *args):
        raise ua.UaStatusCodeError(ua.StatusCodes.BadNotImplemented)

    async def _add_storage_instances(self, types: dict[EnergyStorageType, Node]) -> None:
        folder = await self.server.nodes.objects.add_folder(
            self._node_id("EnergyStorage"),
            self._qualified_name("EnergyStorage"),
        )
        for storage_type, type_id in _DEVICE_TYPES:
            storage = create_storage(storage_type)
            instance = await folder.add_object(
                self._node_id(f"EnergyStorage.Instance.{type_id}"),
                self._qualified_name(storage_type.value),
                objecttype=types[storage_type].nodeid,
            )
            energy_stored = await instance.get_child(f"{self.ns}:EnergyStored")
            power = await instance.get_child(f"{self.ns}:Power")
            expected_power = await instance.get_child(f"{self.ns}:ExpectedPower")
            charge_method = await instance.get_child(f"{self.ns}:Charge")
            discharge_method = await instance.get_child(f"{self.ns}:Discharge")
            handler = _StorageMethodHandler(
                storage,
                energy_stored,
                power,
                expected_power,
            )
            self.server.link_method(charge_method, handler.charge)
            self.server.link_method(discharge_method, handler.discharge)
            self._method_handlers.append(handler)
            self.storages[storage_type] = storage
            self.storage_nodes[storage_type] = instance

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
        self._tick_task = asyncio.create_task(
            self._listen_for_ticks(),
            name="energy-storage-tick-listener",
        )
        logger.info("EnergyStorage OPC UA endpoint: %s", self.config.endpoint_url())

    async def _listen_for_ticks(self) -> None:
        while not self._stopped.is_set():
            client = Client(self.config.tickgen_url)
            subscription = None
            try:
                await asyncio.wait_for(client.connect(), timeout=5.0)
                namespace_index = await client.get_namespace_index(NAMESPACE_URI)
                notifications = _TickNotifications()
                subscription = await client.create_subscription(100, notifications)
                await subscription.subscribe_data_change(
                    client.get_node(
                        ua.NodeId("TickGenerator.CurrentTick", namespace_index)
                    )
                )
                await asyncio.wait_for(notifications.initial.wait(), timeout=5.0)
                tick_minutes = await client.get_node(
                    ua.NodeId("TickGenerator.SimulatedTickMinutes", namespace_index)
                ).read_value()
                tick_duration_hours = float(tick_minutes) / 60.0
                self._tickgen_connected.set()
                logger.info("Subscribed to TickGen at %s", self.config.tickgen_url)

                while not self._stopped.is_set():
                    tick = await notifications.queue.get()
                    if tick is None:
                        raise ConnectionError("TickGen subscription was closed")
                    for handler in self._method_handlers:
                        await handler.apply_tick(tick_duration_hours)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                if not self._stopped.is_set():
                    logger.warning(
                        "TickGen is unavailable at %s (%s); retrying in %.1f seconds",
                        self.config.tickgen_url,
                        error,
                        CONNECT_RETRY_SECONDS,
                    )
            finally:
                self._tickgen_connected.clear()
                if subscription is not None:
                    try:
                        await subscription.delete()
                    except Exception:
                        pass
                try:
                    await client.disconnect()
                except Exception:
                    pass
            if not self._stopped.is_set():
                await asyncio.sleep(CONNECT_RETRY_SECONDS)

    async def stop(self) -> None:
        """Close all OPC UA sessions and stop the listener."""
        self._stopped.set()
        if self._tick_task is not None:
            self._tick_task.cancel()
            await asyncio.gather(self._tick_task, return_exceptions=True)
            self._tick_task = None
        if self._started:
            await self.server.stop()
            self._started = False

    def request_stop(self) -> None:
        """Ask run() to return; suitable for a process signal handler."""
        self._stopped.set()

    async def run(self) -> None:
        """Run the server until stop() is called or a process signal is received."""
        if not self._started:
            await self.start_server()
        try:
            await self._stopped.wait()
        finally:
            await self.stop()

    def _node_id(self, identifier: int | str) -> ua.NodeId:
        node_id_type = (
            ua.NodeIdType.Numeric if isinstance(identifier, int) else ua.NodeIdType.String
        )
        return ua.NodeId(identifier, self.ns, node_id_type)

    def _qualified_name(self, name: str) -> ua.QualifiedName:
        return ua.QualifiedName(name, self.ns)


class _StorageMethodHandler:
    def __init__(
        self,
        storage: EnergyStorage,
        energy_stored: Node,
        power: Node,
        expected_power: Node,
    ) -> None:
        self.storage = storage
        self.energy_stored = energy_stored
        self.power = power
        self.expected_power = expected_power
        self._state_lock = asyncio.Lock()

    @uamethod
    async def charge(self, parent: Node, power_kw: float) -> None:
        async with self._state_lock:
            self.storage.schedule_charge(power_kw)
            await self._write_power_values()

    @uamethod
    async def discharge(self, parent: Node, power_kw: float) -> None:
        async with self._state_lock:
            self.storage.schedule_discharge(power_kw)
            await self._write_power_values()

    async def apply_tick(self, duration_hours: float) -> None:
        async with self._state_lock:
            self.storage.apply_tick(duration_hours)
            await self._write_state()

    async def _write_power_values(self) -> None:
        now = datetime.now(timezone.utc)
        await self._write_value(self.power, self.storage.power, now)
        await self._write_value(self.expected_power, self.storage.expected_power, now)

    async def _write_state(self) -> None:
        now = datetime.now(timezone.utc)
        await self._write_value(self.energy_stored, self.storage.energy_stored, now)
        await self._write_value(self.power, self.storage.power, now)
        await self._write_value(self.expected_power, self.storage.expected_power, now)

    @staticmethod
    async def _write_value(node: Node, value: float, timestamp: datetime) -> None:
        await node.write_value(
            ua.DataValue(
                Value=ua.Variant(value, ua.VariantType.Double),
                SourceTimestamp=timestamp,
                ServerTimestamp=timestamp,
            )
        )


def _unit_details(code: str) -> tuple[str, str]:
    return {
        "KWH": ("kWh", "kilowatt hour"),
        "KWT": ("kW", "kilowatt"),
        "P1": ("%", "percent"),
        "HUR": ("h", "hours"),
    }[code]