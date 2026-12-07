# Adaptive Energy System

Components for simulating an adaptive energy system. All components
communicate over OPC UA in the `urn:AdaptiveEnergySystem` namespace.

## Services

| Service | Endpoint | Purpose |
|---|---|---|
| `discovery` | `opc.tcp://discovery:4845/AdaptiveEnergySystem/Discovery` | Local Discovery Server for application registration and discovery |
| `tickgen` | `opc.tcp://tickgen:4840/AdaptiveEnergySystem/TickGen` | Advances simulated time in 15-minute ticks |
| `dl` | `opc.tcp://dl:4842/AdaptiveEnergySystem/DeferrableLoad` | Externally controlled deferrable washing machine |
| `aggregator` | `opc.tcp://aggregator:4844/AdaptiveEnergySystem/PowerAggregator` | Sums power and expected power from subscribed sources |
| `gas-power-station` | `opc.tcp://gas-power-station:4843/AdaptiveEnergySystem/GasPowerStation` | Gas power station (tank, turbine, generator) that reacts to TickGen |

## Running the simulation

```sh
docker compose up --build
```
