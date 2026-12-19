"""Piping between the components of the gas power station.

A `FeedsInto` reference connects the outlet of one component with
the inlet of another, so the gas flow is part of the address space.
"""

from __future__ import annotations

from asyncua import Server, ua

from . import gas_connection, tank, turbine

FEEDS_INTO = "FeedsInto"

# Which outlet feeds which inlet.
FEED_LINES = [
    (gas_connection.OUTLET, tank.INLET),
    (tank.OUTLET, turbine.INLET),
]


async def build(server: Server, ns: int) -> None:
    """Define the FeedsInto reference type below the hierarchical references."""
    hierarchical = server.get_node(ua.NodeId(ua.ObjectIds.HierarchicalReferences))
    await hierarchical.add_reference_type(
        ua.NodeId(FEEDS_INTO, ns), FEEDS_INTO, symmetric=False, inversename="FedBy"
    )


async def connect(server: Server, ns: int) -> None:
    """Wire the feed lines with FeedsInto references."""
    for outlet_id, inlet_id in FEED_LINES:
        outlet = server.get_node(ua.NodeId(outlet_id, ns))
        inlet = server.get_node(ua.NodeId(inlet_id, ns))
        await outlet.add_reference(inlet.nodeid, ua.NodeId(FEEDS_INTO, ns))
