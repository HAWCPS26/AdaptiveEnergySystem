# Adaptive Energy System

Components for simulating an adaptive energy system. All components
communicate over OPC UA in the `urn:AdaptiveEnergySystem` namespace.

## Services

| Service | Endpoint | Purpose |
|---|---|---|
| `tickgen` | `opc.tcp://tickgen:4840/AdaptiveEnergySystem/TickGen` | Advances simulated time in 15-minute ticks |
| `meta` | `opc.tcp://meta:4850/AdaptiveEnergySystem/MetaServer` | Shared OPC UA DataTypes (host port `4850`) |
| `example-server` | `opc.tcp://example-server:4851/AdaptiveEnergySystem/ExampleServer` | Imports `Kilowatt` from `meta` and defines an example power-plant type (host port `4851`) |
| `energy-storage` | `opc.tcp://energy-storage:4848/AdaptiveEnergySystem/EnergyStorage` | Tick-driven battery assets with charge/discharge power setpoints (host port `4848`) |
| `dl` | `opc.tcp://dl:4842/AdaptiveEnergySystem/DeferrableLoad` | Externally controlled deferrable washing machine |
| `example_subscriber` | client only | Prints each TickGen tick |
| `gas-power-station` | `opc.tcp://gas-power-station:4843/AdaptiveEnergySystem/GasPowerStation` | Gas power station (tank, turbine, generator) that reacts to TickGen |

## Running the simulation

```sh
docker compose up --build
```
