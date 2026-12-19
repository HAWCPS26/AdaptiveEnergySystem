# Gas Power Station (`producer/gas-power-station`)

Simulated gas power station as an OPC UA server in the `urn:AdaptiveEnergySystem`
namespace. It follows TickGen, registers with the LDS and provides `Power` and
`ExpectedPower` (positive, kW) for the `PowerAggregator`.

## Model

Gas flows from the connection into a tank and from the tank into the turbine,
which drives the generator. The components run in this order on every tick:

| Step | Component | Behavior |
|---|---|---|
| 1 | Turbine | Turns at `TurningRateSetpoint` for a whole tick. If the tank holds less, the rate is lowered to what it holds; below the minimum rate the turbine stands still. |
| 2 | Generator | `Power` = min(`Configuration.MaxPower` × rate / 100, `Configuration.MaxOutflowRate`). `ExpectedPower` is the power of the next tick for the setpoint and the tank level after this tick. |
| 3 | Tank | `FillLevel` = min(`Configuration.MaxFillLevel`, `FillLevel` + (`Inflow` − `Power`) × tick hours) |
| 4 | Station | Adds this tick's energy to `EnergyDelivered` and publishes `State`, `Tick` and `SimulationTime` |

A low tank therefore throttles the turbine only for that tick. Once the tank is
refilled, the turbine returns to its setpoint without a new call.

## OPC UA nodes (`Objects/GasPowerStation`)

| Station | Type | Meaning |
|---|---|---|
| `State` | Enum `StationState` (`Int32`) | `OFF` = 0 (setpoint 0), `RUNNING` = 1, `THROTTLED` = 2 (rate below setpoint), `TANK_EMPTY` = 3 (standing despite a setpoint) |
| `EnergyDelivered` | `Double`, kWh | Energy fed into the grid since the start |
| `Tick` | `UInt64` | Number of the last processed tick |
| `SimulationTime` | `DateTime` | Simulation time of the last processed tick; the epoch before the first |
| `TickGenConnected` | `Boolean` | Whether the station is subscribed to TickGen |
| `Configuration` | Object | Read-only properties `MaxPower`, `MaxOutflowRate`, `MaxFillLevel`, `StartFillLevel`, `MaxInflowRate`, `RunTurningRate`, `MinTurningRate`, `MaxTurningRate` |

Every variable carries its meaning and unit in its `Description`.

| Component | Variables | Methods |
|---|---|---|
| `GasConnection` | `Inflow` (Double, kW) | `SetInflow(Inflow)` |
| `Tank` | `FillLevel` (Double, kWh) | `SetFillLevel(FillLevel)` |
| `Turbine` | `TurningRate` (Double, %), `TurningRateSetpoint` (Double, %) | `SetTurningRate(TurningRate)` |
| `Generator` | `Power` (Double, kW), `ExpectedPower` (Double, kW) | none |

Node IDs are `GasPowerStation.<Component>.<Name>`, for example
`GasPowerStation.Turbine.SetTurningRate`. The gas path is modeled by
`FeedsInto` references from `GasConnection.Outlet` to `Tank.Inlet` and from
`Tank.Outlet` to `Turbine.Inlet` (inverse: `FedBy`).

Methods take exactly one `Double`. They return `BadInvalidArgument` for
anything else and `BadOutOfRange` for a value outside the range below; the
station keeps its state in both cases.

| Method | Accepted value |
|---|---|
| `SetTurningRate` | `0` (stop) or `Configuration.MinTurningRate` … `Configuration.MaxTurningRate` |
| `SetInflow` | `0` … `Configuration.MaxInflowRate` |
| `SetFillLevel` | `0` … `Configuration.MaxFillLevel` |

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `GAS_STATION_HOST` | `127.0.0.1` | Bind address |
| `GAS_STATION_PORT` | `4843` | Server port |
| `GAS_STATION_ENDPOINT_PATH` | `/AdaptiveEnergySystem/GasPowerStation` | Endpoint path |
| `GAS_STATION_DISCOVERY_URL` | derived | Advertised endpoint; `opc.tcp://gas-power-station:4843/AdaptiveEnergySystem/GasPowerStation` in Docker Compose |
| `LDS_URL` | `opc.tcp://127.0.0.1:4845/AdaptiveEnergySystem/Discovery` | LDS to register with and to look up TickGen |
| `GAS_STATION_LOG_LEVEL` | `INFO` | Log level of the station's loggers |
| `GAS_STATION_MAX_POWER_KW` | `500000` | Generator output at 100 % |
| `GAS_STATION_MAX_OUTFLOW_RATE_KW` | `500000` | Upper limit for `Power` |
| `GAS_STATION_MAX_FILL_LEVEL_KWH` | `4000000` | Tank capacity (`Configuration.MaxFillLevel`) |
| `GAS_STATION_START_FILL_LEVEL_KWH` | `2000000` | `FillLevel` at startup |
| `GAS_STATION_MAX_INFLOW_RATE_KW` | `300000` | Initial `Inflow` and its upper limit |
| `GAS_STATION_RUN_TURNING_RATE_PERCENT` | `90` | `TurningRateSetpoint` at startup |
| `GAS_STATION_MIN_TURNING_RATE_PERCENT` | `60` | Lowest rate the turbine runs at |
| `GAS_STATION_MAX_TURNING_RATE_PERCENT` | `100` | Highest accepted setpoint |

## Running and checks

The station is a member of the uv workspace and runs from the shared image:

```sh
# From the repository root
docker compose up --build gas-power-station

# From this directory
uv run --locked --package gas-power-station main.py
uv run --locked --package gas-power-station tests/run.py
```

The tests start an LDS and a TickGen in-process; `tests/test_opcua.py` talks to the
station with its own client session.

It is built on the shared `aes_opcua` framework: `OpcUaService` sets up the
endpoint and the LDS registration, `TickGenClient` finds TickGen through the
LDS. The station does not start TickGen; set `TICKGEN_START_TICKS` or start it
yourself. It keeps its state while TickGen is unavailable and reconnects on
its own. Invalid settings make the station exit with code 2.
