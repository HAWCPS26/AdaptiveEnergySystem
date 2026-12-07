# Power aggregator

An OPC UA client and server that subscribes to power sources and publishes their
sum.

When `LDS_URL` is set, the aggregator also calls `FindServers` every five
seconds and subscribes to newly discovered power sources. Static and discovered
endpoints are deduplicated. The LDS, TickGen, and the aggregator itself are
ignored during discovery.

For each reachable source, the client browses below `Objects` for variables
named `Power` and `ExpectedPower`. It subscribes to both and caches their latest
values. Positive values add to the total and negative values subtract from it.
The cache is summed whenever a value changes and on every TickGen tick, so
repeated notifications cannot accumulate as duplicate energy or power.
Disconnected sources are removed until they reconnect.

Object `PowerAggregator`:

| Node | OPC UA type | Meaning |
|---|---|---|
| `Power` | `Double` | Sum of the latest source `Power` values, in kW |
| `ExpectedPower` | `Double` | Sum of the latest source `ExpectedPower` values, in kW |
| `SourceCount` | `Int32` | Number of sources with active subscriptions |
| `TickGenConnected` | `Boolean` | Whether the aggregator is subscribed to TickGen |

## Configuration

| Variable | Default |
|---|---|
| `AGGREGATOR_HOST` | `127.0.0.1` |
| `AGGREGATOR_PORT` | `4844` |
| `AGGREGATOR_ENDPOINT_PATH` | `/AdaptiveEnergySystem/PowerAggregator` |
| `AGGREGATOR_DISCOVERY_URL` | Derived from host, port, and path |
| `AGGREGATOR_SOURCE_URLS` | Local deferrable-load endpoint |
| `TICKGEN_URL` | Local TickGen endpoint |
| `LDS_URL` | Unset; enables Local Discovery Server lookups |
| `AGGREGATOR_LOG_LEVEL` | `INFO` |

## Running and checks

```sh
uv run --locked --package power-aggregator main.py
uv run --locked --package power-aggregator tests/run.py
```
