"""OPC UA data type declarations shared by adaptive-energy components."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypeAlias

from asyncua import Node, Server, ua


@dataclass(frozen=True, slots=True)
class DataTypeDefinition:
    node_id: int
    name: str
    base_type: ua.ObjectIds
    description: str


DATA_TYPES: tuple[DataTypeDefinition, ...] = (
    DataTypeDefinition(
        2001,
        "Kilowatt",
        ua.ObjectIds.Double,
        "A power value measured in kilowatts.",
    ),
    DataTypeDefinition(
        2002,
        "KilowattHour",
        ua.ObjectIds.Double,
        "An energy value measured in kilowatt-hours.",
    ),
)

NodeMap: TypeAlias = dict[str, Node]


async def add_type_model(server: Server, namespace_index: int) -> NodeMap:
    """Register the shared custom data types."""
    type_nodes: NodeMap = {}
    for definition in DATA_TYPES:
        base_type = server.get_node(definition.base_type)
        data_type = await base_type.add_data_type(
            ua.NodeId(definition.node_id, namespace_index, ua.NodeIdType.Numeric),
            ua.QualifiedName(definition.name, namespace_index),
            definition.description,
        )
        type_nodes[definition.name] = data_type

    return type_nodes