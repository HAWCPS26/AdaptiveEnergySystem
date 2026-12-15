"""Power-source discovery and subscriptions for the aggregator."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from aes_opcua import SubscriptionClient
from asyncua import Client, Node, ua

from .constants import NAMESPACE_URI

SourceValuesCallback = Callable[[str, float, float], Awaitable[None]]
SourceDisconnectedCallback = Callable[[str], Awaitable[None]]


class SourceClient(SubscriptionClient):
    """Subscribe to one server's Power and ExpectedPower variables."""

    def __init__(
        self,
        url: str,
        on_values: SourceValuesCallback,
        on_disconnected: SourceDisconnectedCallback,
    ) -> None:
        super().__init__(
            url=url,
            client_name=f"Power source {url}",
            client_application_uri="urn:AdaptiveEnergySystem:PowerAggregator:SourceClient",
            on_connection_change=self._connection_changed,
        )
        self.source_url = url
        self.on_values = on_values
        self.on_disconnected = on_disconnected
        self.node_names: dict[str, str] = {}
        self.values: dict[str, float] = {}

    async def _connection_changed(self, connected: bool) -> None:
        if not connected:
            await self.on_disconnected(self.source_url)

    async def _subscribe(self, client: Client) -> None:
        ns = await client.get_namespace_index(NAMESPACE_URI)
        nodes = await _find_power_nodes(client, ns)
        self.node_names = {
            node.nodeid.to_string(): name for name, node in nodes.items()
        }
        subscription = await client.create_subscription(100, self.handler)
        for node in nodes.values():
            await subscription.subscribe_data_change(node)
        self.values = {}

    async def _on_update(self, client: Client, node: Node, value: object) -> None:
        name = self.node_names.get(node.nodeid.to_string())
        if (
            name is None
            or not isinstance(value, (int, float))
            or isinstance(value, bool)
        ):
            return
        self.values[name] = float(value)
        if self.values.keys() == {"Power", "ExpectedPower"}:
            await self.on_values(
                self.source_url,
                self.values["Power"],
                self.values["ExpectedPower"],
            )


async def _find_power_nodes(client: Client, ns: int) -> dict[str, Node]:
    """Find power variables below Objects without assuming an object name."""
    found: dict[str, Node] = {}
    pending = [client.nodes.objects]
    visited: set[str] = set()
    while pending:
        parent = pending.pop()
        for child in await parent.get_children():
            node_id = child.nodeid.to_string()
            if node_id in visited:
                continue
            visited.add(node_id)
            browse_name = await child.read_browse_name()
            node_class = await child.read_node_class()
            if node_class == ua.NodeClass.Object:
                pending.append(child)
            elif (
                node_class == ua.NodeClass.Variable
                and browse_name.NamespaceIndex == ns
                and browse_name.Name in ("Power", "ExpectedPower")
            ):
                found[browse_name.Name] = child
        if found.keys() == {"Power", "ExpectedPower"}:
            return found
    raise ValueError("server does not expose both Power and ExpectedPower")
