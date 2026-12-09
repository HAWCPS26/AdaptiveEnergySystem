# EnergyStorage

EnergyStorage publishes the four storage assets described in `Energiespiecher.ipynb` as an OPC UA server. It listens at `opc.tcp://energy-storage:4848/AdaptiveEnergySystem/EnergyStorage` in Docker Compose and host port `4848`.

## Model

`EnergyStorageType` defines `EnergyStored`, `Power`, `ExpectedPower`, `Capacity`, `MaxCharge`, `MaxDischarge`, and the `Charge` and `Discharge` methods. Power values use the shared `Kilowatt` DataType and energy values use `KilowattHour`, both imported from MetaServer; values remain `Double`-encoded and carry `kW` or `kWh` engineering units. Positive power means drawing from the network to charge; negative power means exporting power while discharging. Its `BasicEnergyStorageType` and `TimedEnergyStorageType` subtypes organize the notebook's products:

| Product | Capacity | Max charge/discharge | Additional properties |
|---|---:|---:|---|
| Tesla Megapack 2 XL | 3916 kWh | 979 kW | — |
| Sungrow PowerTitan 3.0 | 6904 kWh | 1782 kW | — |
| VW ID.3 | 84 kWh | 11 kW | 20% minimum SoC, 80% target SoC, 6-hour target time |
| Renault 5 E-Tech | 55 kWh | 11 kW | 20% minimum SoC, 80% target SoC, 6-hour target time |

`Charge` and `Discharge` each take a requested power in kW and add it to the signed setpoint queued for the next TickGen tick. Calls in the same direction sum together, while calls in opposite directions offset one another; the net setpoint is limited by the asset's rated charge and discharge power. At the tick, EnergyStorage applies the signed power for `SimulatedTickMinutes` (15 minutes in TickGen), updates `EnergyStored`, and resets both power variables to zero. For example, a net 300 kW charge stores up to 75 kWh on the next tick. Capacity and the timed-storage minimum state of charge are enforced. `Power` and `ExpectedPower` receive fresh OPC UA source timestamps on every tick, including idle ticks. The service subscribes to `TickGenerator.CurrentTick` and does not start TickGen itself.

## Run

```sh
docker compose up --build tickgen meta energy-storage
```

The endpoint host, port, path, and discovery URL can be configured with `ENERGY_STORAGE_HOST`, `ENERGY_STORAGE_PORT`, `ENERGY_STORAGE_ENDPOINT_PATH`, and `ENERGY_STORAGE_DISCOVERY_URL`. `META_SERVER_URL` and `TICKGEN_URL` select the MetaServer and TickGen endpoints; EnergyStorage retries either connection while the dependency starts. TickGen emits no ticks until a client starts a run.