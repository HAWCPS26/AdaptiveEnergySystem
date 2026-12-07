# Streetlights

This component of the AdaptiveEnergySystem simulates streetlights.
Streetlights are a non-deferable load, so the Energy Managment System (EMS) can't control it's energy consumption in any form.

## Architecture

The OPC UA server (digital twin) and the simulation are deliberately separate:

```text
                        LDS                 TickGen
                         │                     │
                 RegisterServer          FindServers
                         │                     │
                         v                     v
EMS / client ──methods──> digital_twin <──Step──── tick_client
                              │
                              └──method calls──> simulation
                              └──publishes state──> OPC UA nodes
```

The digital twin registers its application URI and endpoint with the Local
Discovery Server. It also discovers TickGen through the same LDS, so no
service-specific remote URL is configured.

| File | Responsibility |
|---|---|
| `src/simulation.py` | Pure Python model of the streetlight group. No OPC UA imports. |
| `src/digital_twin.py` | OPC UA address space. Maps nodes and methods to simulation methods. |
| `src/tick_client.py` | OPC UA client that finds TickGen through the LDS and calls the twin's `Step` method. |
| `src/config.py` | Environment configuration. |
| `src/constants.py` | Application URI, namespace, and endpoint path. |
| `main.py` | Configures logging and wires the three components together. |
| `pyproject.toml` | Python dependencies; resolved by the root `uv` workspace lock. |

The tick bridge has no reference to the simulation object. It only knows two
OPC UA servers: the discovered TickGen endpoint and the group's own server. A
new tick therefore arrives through the group's server, exactly like any other
client request.

## Simulation

The Simulation is based on the streetlights of Hamburg, Germany.

### Power

### Seasonal schedule

| Season | Switch on | Switch off |
|---|---:|---:|
| Spring | 20:00 | 06:05 |
| Summer | 21:25 | 05:25 |
| Autumn | 18:00 | 07:30 |
| Winter | 16:40 | 08:10 |


The active season is not configured on the streetlights service. It is derived
from TickGen's `SimulationTime` using the meteorological seasons: December to
February is winter, March to May spring, June to August summer, and September to
November autumn. The first tick therefore selects the season, and `CurrentSeason`
is `-1` until that tick arrives (`0=Spring`, `1=Summer`, `2=Autumn`,
`3=Winter`).

`StartTime` and `StopTime` are OPC UA `DateTime` values. Daily times carry no
meaningful date, so the simulation publishes them with the placeholder date
`2000-01-01`, for example `2000-01-01T16:40:00Z`. Only the hour and minute are
used; seconds and microseconds are ignored. The values refer to UTC, because
TickGen supplies UTC simulation timestamps. `ConfigureSchedule` accepts the same
representation. Before the first tick, `StartTime` and `StopTime` both show
`2000-01-01T00:00:00Z` because the season is not known yet.

## OPC UA

Application URI: `urn:AdaptiveEnergySystem:Streetlights`  
Endpoint: `opc.tcp://streetlights:4846/AdaptiveEnergySystem/Streetlights` (through the LDS)  
Namespace: `urn:AdaptiveEnergySystem`  
Object: `Streetlights_01` (type `StreetlightsType`)

The endpoint is advertised to the Local Discovery Server, so clients resolve it
with `FindServers` instead of a fixed configuration entry. The simulation
exposes a single anonymous `NoSecurity` endpoint. It is meant for the
local/containerized power-grid network, so it deliberately does not advertise
certificate-based policies or username tokens.

### Variables

| Node | Type | Meaning |
|---|---|---|
| `NominalPowerConsumption` | `Double` | Rated power of the streetlights (kW) |
| `Power` | `Double` | Power consumed by the group during the current tick (kW); published to the aggregator |
| `ExpectedPower` | `Double` | Expected power for the next tick (kW) |
| `IsActive` | `Boolean` | Group currently consumes power |
| `Scale` | `Double` | Current dimming factor, 0 to 1 |
| `CurrentSeason` | `SeasonEnum` | Season derived from TickGen's latest tick; `-1` before the first tick |
| `StartTime` | `DateTime` | Current season's switch-on time (placeholder date `2000-01-01`, UTC) |
| `StopTime` | `DateTime` | Current season's switch-off time (placeholder date `2000-01-01`, UTC) |
| `EnergyTick` | `Double` | Energy consumed in the latest tick (kWh) |
| `TotalEnergy` | `Double` | Cumulative energy meter (kWh) |
| `SimulationTime` | `DateTime` | Start of the latest processed tick |
| `Tick` | `UInt64` | Latest processed TickGen tick number |
| `TickGenConnected` | `Boolean` | Tick bridge currently has a TickGen session |

All variables are read-only. Configuration happens through methods, so the
twin can validate every command before the simulation is changed. `Power` and
`ExpectedPower` are the two values the power aggregator subscribes to.

### Methods

| Method | Inputs | Result |
|---|---|---|
| `SetScale` | `scale: Double` | `Boolean` accepted |
| `ConfigureSchedule` | `season`, `start_time: DateTime`, `stop_time: DateTime` | `Boolean` accepted |
| `Step` | `tick: UInt64`, `simulation_time: DateTime`, `tick_minutes: UInt32` | `Boolean` accepted |
| `ResetSimulation` | `scale: Double` | `Boolean` accepted |
| `SetTickGenConnected` | `connected: Boolean` | Used by the tick bridge |

`Step` is public so any tick source can drive the simulation. The bundled
tick bridge uses it automatically.

## Configuration

| Environment variable | Default |
|---|---|
| `STREETLIGHTS_APPLICATION_URI` | `urn:AdaptiveEnergySystem:Streetlights` |
| `STREETLIGHTS_HOST` | `127.0.0.1` |
| `STREETLIGHTS_PORT` | `4846` |
| `STREETLIGHTS_ENDPOINT_PATH` | `/AdaptiveEnergySystem/Streetlights` |
| `STREETLIGHTS_DISCOVERY_URL` | Derived from host, port, and path |
| `STREETLIGHTS_CLIENT_URL` | Derived from the endpoint with `127.0.0.1` |
| `STREETLIGHTS_DEVICE_NAME` | `Streetlights_01` |
| `STREETLIGHTS_NAMESPACE_URI` | `urn:AdaptiveEnergySystem` |
| `LDS_URL` | `opc.tcp://127.0.0.1:4845/AdaptiveEnergySystem/Discovery` |
| `STREETLIGHTS_NOMINAL_POWER_KW` | `5717.0` |
| `STREETLIGHTS_INITIAL_SCALE` | `1.0` |
| `STREETLIGHTS_RECONNECT_SECONDS` | `2.0` |
| `STREETLIGHTS_VERBOSE` | `false` |

## Tests

The simulation is independent of OPC UA, so it can be tested directly:

```sh
cd load/streetlights
uv run python -m unittest discover -s tests -v
```
