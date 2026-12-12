# Adaptive Energy System

Components for simulating an adaptive energy system. All components
communicate over OPC UA in the `urn:AdaptiveEnergySystem` namespace.

## Services

| Service | Endpoint | Purpose |
|---|---|---|
| `discovery` | `opc.tcp://discovery:4845/AdaptiveEnergySystem/Discovery` | Local Discovery Server for application registration and discovery |
| `tickgen` | (Through LDS) `AdaptiveEnergySystem/TickGen` | Advances simulated time in 15-minute ticks |
| `dl` | (Through LDS) `AdaptiveEnergySystem/DeferrableLoad` | Externally controlled deferrable washing machine |
| `streetlights` | (Through LDS) `AdaptiveEnergySystem/Streetlights` | Non-controllable simulation of streetlights |
| `gas-power-station` | `opc.tcp://gas-power-station:4843/AdaptiveEnergySystem/GasPowerStation` | Gas power station (tank, turbine, generator) that reacts to TickGen |
| `pv-generator` | (Through LDS) `AdaptiveEnergySystem/PVGenerator` | 500 kWp photovoltaic generator synced to TickGen |
| `aggregator` | (Through LDS) `AdaptiveEnergySystem/PowerAggregator` | Sums power and expected power from subscribed sources |

## Running the simulation

```sh
docker compose up --build
```