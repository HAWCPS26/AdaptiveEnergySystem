"""Client for the existing TickGen server; it generates no ticks itself.

Subscribes to `TickGenerator.CurrentTick` and delivers every new tick
together with the simulated period it stands for: it starts at
`TickGenerator.SimulationTime` and lasts `TickGenerator.SimulatedTickMinutes`.
"""

import asyncio
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timedelta

from asyncua import Client, ua
from asyncua.ua.uaerrors import BadInvalidState

URL = os.environ.get(
    "TICKGEN_URL", "opc.tcp://127.0.0.1:4840/AdaptiveEnergySystem/TickGen"
)
NAMESPACE_URI = "urn:AdaptiveEnergySystem"
TICKS_TO_RUN = 96


@dataclass(frozen=True)
class Tick:
    """A newly emitted tick and the simulated period it stands for."""

    number: int
    simulation_time: datetime
    duration: timedelta

    @property
    def end(self) -> datetime:
        """Simulated time at which the next tick takes over."""
        return self.simulation_time + self.duration

    @property
    def hours(self) -> float:
        """Length of the simulated period in hours."""
        return self.duration.total_seconds() / 3600.0


class _TickNumbers:
    """Puts the number of every newly emitted tick on a queue."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[int] = asyncio.Queue()
        self.initial = asyncio.Event()
        self.last_tick: int | None = None

    def datachange_notification(self, node, value, data):
        if self.last_tick is None:
            # The initial notification is the state at subscription time
            # and not a newly emitted tick.
            self.last_tick = value
            self.initial.set()
        elif value != self.last_tick:
            self.last_tick = value
            # A change to zero is a reset; no tick has been emitted after it.
            if value:
                self.queue.put_nowait(value)


def _node(client: Client, ns: int, name: str):
    return client.get_node(ua.NodeId(f"TickGenerator.{name}", ns))


async def start(client: Client, ns: int, numbers: _TickNumbers) -> None:
    """Start a run, unless TickGen is already generating ticks."""
    # TickGen samples a new monitored item at its next publishing cycle. The
    # first tick of a run started here would be delivered as that initial
    # notification and dropped, so wait for the initial notification first.
    try:
        await asyncio.wait_for(numbers.initial.wait(), timeout=5)
    except TimeoutError:
        numbers.last_tick = await _node(client, ns, "CurrentTick").read_value()
    if await _node(client, ns, "Running").read_value():
        return
    # The server requires a UInt64 variant; a plain int would be sent as
    # Int64 and rejected with BadInvalidArgument.
    try:
        await client.get_node(ua.NodeId("TickGenerator", ns)).call_method(
            ua.NodeId("TickGenerator.Start", ns),
            ua.Variant(TICKS_TO_RUN, ua.VariantType.UInt64),
        )
    except BadInvalidState:
        # Somebody else started a run in the meantime, or a run is paused.
        if not await _node(client, ns, "Running").read_value():
            print("TickGen has a paused run; waiting until it is resumed")
    else:
        print(f"Started TickGen with {TICKS_TO_RUN} ticks")


async def subscribe() -> AsyncIterator[Tick]:
    """Connect to TickGen and yield every new tick with its simulated period."""
    async with Client(url=URL) as client:
        ns = await client.get_namespace_index(NAMESPACE_URI)
        numbers = _TickNumbers()
        subscription = await client.create_subscription(100, numbers)
        await subscription.subscribe_data_change([_node(client, ns, "CurrentTick")])
        await start(client, ns, numbers)
        print(f"Connected to {URL}")

        # TickGen writes all its values in one step, so SimulationTime and
        # SimulatedTickMinutes read here always belong to the tick that
        # triggered the notification.
        while True:
            number = await numbers.queue.get()
            simulation_time = await _node(client, ns, "SimulationTime").read_value()
            minutes = await _node(client, ns, "SimulatedTickMinutes").read_value()
            yield Tick(number, simulation_time, timedelta(minutes=minutes))
