# Adaptive Energy System

Components for simulating an adaptive energy system. All components
communicate over OPC UA in the `urn:AdaptiveEnergySystem` namespace.

## Services

| Service | Endpoint | Purpose |
|---|---|---|
| `tickgen` | `opc.tcp://tickgen:4840/AdaptiveEnergySystem/TickGen` | Advances simulated time in 15-minute ticks |
| `meta` | `opc.tcp://meta:4850/AdaptiveEnergySystem/MetaServer` | Shared OPC UA DataTypes (host port `4850`) |
| `energy-storage` | `opc.tcp://energy-storage:4848/AdaptiveEnergySystem/EnergyStorage` | Tick-driven battery assets with charge/discharge power setpoints (host port `4848`) |
| `dl` | `opc.tcp://dl:4842/AdaptiveEnergySystem/DeferrableLoad` | Externally controlled deferrable washing machine |
| `example_subscriber` | client only | Prints each TickGen tick |
| `gas-power-station` | `opc.tcp://gas-power-station:4843/AdaptiveEnergySystem/GasPowerStation` | Gas power station (tank, turbine, generator) that reacts to TickGen |
| `pv-generator` | (Through LDS) `AdaptiveEnergySystem/PVGenerator` | 500 kWp photovoltaic generator synced to TickGen |
| `aggregator` | (Through LDS) `AdaptiveEnergySystem/PowerAggregator` | Sums power and expected power from subscribed sources |

## Running the simulation

```sh
docker compose up --build
```
