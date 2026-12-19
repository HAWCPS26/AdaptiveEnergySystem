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
| 2 | Generator | `Power` = min(`MaxPowerKw` × rate / 100, `MaxOutflowRateKw`). `ExpectedPower` is the power of the next tick for the setpoint and the tank level after this tick. |
| 3 | Tank | `FillLevel` = min(`MaxFillLevelKwh`, `FillLevel` + (`Inflow` − `Power`) × tick hours) |

A low tank therefore throttles the turbine only for that tick. Once the tank is
refilled, the turbine returns to its setpoint without a new call.

## OPC UA nodes (`Objects/GasPowerStation`)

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
| `SetTurningRate` | `0` (stop) or `MinTurningRatePercent` … `MaxTurningRatePercent` |
| `SetInflow` | `0` … `MaxInflowRateKw` |
| `SetFillLevel` | `0` … `MaxFillLevelKwh` |

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `GAS_STATION_HOST` | `0.0.0.0` | Bind address |
| `GAS_STATION_PORT` | `4841` (`4843` in Docker Compose) | Server port |
| `GAS_STATION_DISCOVERY_URL` | derived | Advertised endpoint: `opc.tcp://gas-power-station:4843/AdaptiveEnergySystem/GasPowerStation` |
| `LDS_URL` | none | LDS to register with; no registration if unset |
| `TICKGEN_URL` | `opc.tcp://127.0.0.1:4840/AdaptiveEnergySystem/TickGen` | TickGen endpoint |
| `GAS_STATION_TICKS_TO_RUN` | `96` | Ticks used to start TickGen if it is not running |
| `GAS_STATION_RETRY_SECONDS` | `2.0` | Wait before reconnecting to TickGen |
| `GAS_STATION_MAX_POWER_KW` | `500000` | Generator output at 100 % |
| `GAS_STATION_MAX_OUTFLOW_RATE_KW` | `500000` | Upper limit for `Power` |
| `GAS_STATION_MAX_FILL_LEVEL_KWH` | `4000000` | Tank capacity |
| `GAS_STATION_START_FILL_LEVEL_KWH` | `2000000` | `FillLevel` at startup |
| `GAS_STATION_MAX_INFLOW_RATE_KW` | `300000` | Initial `Inflow` and its upper limit |
| `GAS_STATION_RUN_TURNING_RATE_PERCENT` | `90` | `TurningRateSetpoint` at startup |
| `GAS_STATION_MIN_TURNING_RATE_PERCENT` | `60` | Lowest rate the turbine runs at |
| `GAS_STATION_MAX_TURNING_RATE_PERCENT` | `100` | Highest accepted setpoint |

## Running and checks

```sh
# From the repository root
docker compose up --build gas-power-station

# From this directory
uv run tests/run.py
```

The station keeps its state while TickGen is unavailable and reconnects on
its own.
