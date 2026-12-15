# Streetlights

This component of the AdaptiveEnergySystem simulates streetlights.
Streetlights are a non-deferable load, so the Energy Managment System (EMS) can't control it's energy consumption in any form.

## Architecture

The OPC UA server (digital twin) and the simulation are deliberately separate:

```text
EMS / client ──methods──> digital_twin <──Step──── tick_client
                              │
                              └──method calls──> simulation
                              └──publishes state──> OPC UA nodes
```

The digital twin registers its application URI and endpoint with the Local
Discovery Server (LDS). It also discovers TickGen through the same LDS, so no
service-specific remote URL is configured.

| File | Responsibility |
|---|---|
| `src/simulation.py` | Pure Python model of the streetlight group. No OPC UA imports. |
| `src/digital_twin.py` | OPC UA address space. Maps nodes and methods to simulation methods. |
| `src/tick_client.py` | OPC UA client that finds TickGen through the LDS and calls the twin's `Step` method. |
| `src/config.py` | Environment configuration. |
| `src/constants.py` | Stable application URI, names, version, and endpoint path. |
| `main.py` | Configures logging and wires the three components together. |
| `pyproject.toml` | Python dependencies; resolved by the root `uv` workspace lock. |

The tick bridge has no reference to the simulation object. It only knows two
OPC UA servers: the discovered TickGen endpoint and the group's own server. A
new tick therefore arrives through the group's server, exactly like any other
client request.

## Simulation

### Power

The nominal power is not a magic number; it comes from the two published
[Hamburg figures](https://www.heise.de/en/news/Hamburg-s-electricity-consumption-for-street-lighting-has-fallen-sharply-thanks-to-LEDs-9708636.html) from 2023:

- 118,488 streetlights
- 24,511,191 kWh consumed over the year

Per light, that is

```text
24 511 191 kWh / 118 488 lights ≈ 206.9 kWh per light per year
```

Streetlights only draw power while they are switched on. Assuming about
4,287 burning hours per year (≈11.7 h per day, in line with the seasonal
schedule below), the average power while lit is

```text
24 511 191 kWh / 4 287 h ≈ 5 717 kW
```

which is the same as computing it per light first:

```text
206.9 kWh / 4 287 h ≈ 48.3 W   →   48.3 W × 118 488 lights ≈ 5 717 kW
```

The result is stored once as `DEFAULT_NOMINAL_POWER_KW = -5717.0` in
`src/constants.py`. The group is modelled as one aggregate load with
`NominalPowerConsumption = -5717 kW` (-5.717 MW) at `Scale = 1`. While the
simulated time is inside the season's lighting window, the target power is
`nominal power * scale`; outside it is zero.

> **Sign convention:** Streetlights are a consumer. `NominalPowerConsumption`,
> `Power` and `ExpectedPower` are negative, so the power aggregator subtracts
> them from generation. `EnergyTick` and `TotalEnergy` remain positive
> magnitudes of the energy consumed.

`Power` and `ExpectedPower` are signed averages over a whole tick, not point
samples at its start. `EnergyTick` integrates only the lit part of the tick, so a tick
that crosses switch-on, switch-off, midnight or a season boundary contributes
exactly the lit minutes. For example, a 15-minute tick from 16:30 in winter
(switch-on 16:40) counts 5 minutes at full power.

### Seasonal schedule

| Season | Switch on | Switch off | Duration | Months |
|---|---:|---:|---:|---|
| Spring | 20:00 | 06:05 | 10 h 05 min | March, April, May |
| Summer | 21:25 | 05:25 | 8 h 00 min | June, July, August |
| Autumn | 18:00 | 07:30 | 13 h 30 min | September, October, November |
| Winter | 16:40 | 08:10 | 15 h 30 min | December, January, February |

Across the four seasons, the average lighting duration is 11 h 46 min (11.77 h).


Note: While `StartTime` and `StopTime` are OPC UA `DateTime` values, they don't carry a
meaningful date.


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
| `NominalPowerConsumption` | `Double` | Rated power of the streetlights (kW, negative for consumption) |
| `Power` | `Double` | Signed average power over the current tick (kW, negative while consuming); published to the aggregator |
| `ExpectedPower` | `Double` | Signed expected average power for the next tick (kW, negative while consuming) |
| `IsActive` | `Boolean` | Group currently consumes power |
| `Scale` | `Double` | Current dimming factor, 0 to 1 |
| `CurrentSeason` | `SeasonEnum` | Season derived from TickGen's latest tick; `-1` before the first tick |
| `StartTime` | `DateTime` | Current season's switch-on time (placeholder date `2000-01-01`, UTC) |
| `StopTime` | `DateTime` | Current season's switch-off time (placeholder date `2000-01-01`, UTC) |
| `EnergyTick` | `Double` | Energy consumed during the lit part of the latest tick (kWh, positive magnitude) |
| `TotalEnergy` | `Double` | Cumulative consumed-energy meter (kWh, positive magnitude) |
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

| Environment variable | Value / example |
|---|---|
| `STREETLIGHTS_APPLICATION_URI` | `urn:AdaptiveEnergySystem:Streetlights` |
| `STREETLIGHTS_HOST` | `0.0.0.0` |
| `STREETLIGHTS_PORT` | `4846` |
| `STREETLIGHTS_ENDPOINT_PATH` | `/AdaptiveEnergySystem/Streetlights` |
| `STREETLIGHTS_DISCOVERY_URL` | `opc.tcp://streetlights:4846/AdaptiveEnergySystem/Streetlights` |
| `STREETLIGHTS_CLIENT_URL` | `opc.tcp://127.0.0.1:4846/AdaptiveEnergySystem/Streetlights` |
| `STREETLIGHTS_DEVICE_NAME` | `Streetlights_01` |
| `STREETLIGHTS_NAMESPACE_URI` | `urn:AdaptiveEnergySystem` |
| `LDS_URL` | `opc.tcp://discovery:4845/AdaptiveEnergySystem/Discovery` |
| `STREETLIGHTS_NOMINAL_POWER_KW` | `-5717.0` |
| `STREETLIGHTS_INITIAL_SCALE` | `1.0` |
| `STREETLIGHTS_RECONNECT_SECONDS` | `2.0` |
| `STREETLIGHTS_LOG_LEVEL` | `INFO` |

Every variable in the table is required. Missing, empty or invalid values raise
`ConfigurationError`; `main.py` prints the reason to stderr and exits with
status `2` instead of starting a partially configured service. `opc.tcp` URLs
are validated before the server starts.

`STREETLIGHTS_LOG_LEVEL` accepts the standard Python logging level names
(`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`, ...). It is applied to the
`streetlights` logger hierarchy, so `streetlights.digital_twin`,
`streetlights.simulation` and `streetlights.tick_client` share one level.

## Tests

The simulation is independent of OPC UA, so it can be tested directly:

```sh
cd load/streetlights
uv run python -m unittest discover -s tests -v
```
