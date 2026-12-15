# EnergyStorage

EnergyStorage publishes the four storage assets described in `Energiespiecher.ipynb` as an OPC UA server. It registers with the Local Discovery Server as `urn:AdaptiveEnergySystem:EnergyStorage` and listens at `opc.tcp://energy-storage:4848/AdaptiveEnergySystem/EnergyStorage` in Docker Compose (host port `4848`).

## Model

`EnergyStorageType` defines `EnergyStored`, `Power`, `ExpectedPower`, `Capacity`, `MaxCharge`, `MaxDischarge`, and the `Charge` and `Discharge` methods. Power values use the shared `Kilowatt` DataType and energy values use `KilowattHour`, both imported from MetaServer; values remain `Double`-encoded and carry `kW` or `kWh` engineering units. `Power` and `ExpectedPower` are relative to the grid: negative while charging (drawing from the grid), positive while discharging (feeding the grid). Its `BasicEnergyStorageType` and `TimedEnergyStorageType` subtypes organize the notebook's products:

| Product | Capacity | Max charge/discharge | Additional properties |
|---|---:|---:|---|
| Tesla Megapack 2 XL | 3916 kWh | 979 kW | — |
| Sungrow PowerTitan 3.0 | 6904 kWh | 1782 kW | — |
| VW ID.3 | 84 kWh | 11 kW | 20% minimum SoC, 80% target SoC, 6-hour target time |
| Renault 5 E-Tech | 55 kWh | 11 kW | 20% minimum SoC, 80% target SoC, 6-hour target time |

`Charge` and `Discharge` each take a requested power in kW and add it to `Power` for the running tick, which changes immediately. Calls in the same direction sum together, while calls in opposite directions offset one another. `Power` is limited by the asset's rated charge and discharge power and by what the storage can still take or give within one tick (capacity, and the minimum state of charge for timed storage).

When the next TickGen tick arrives, EnergyStorage applies `Power` for the duration of the tick that just ended (`SimulatedTickMinutes`, 15 minutes in TickGen) and updates `EnergyStored`. It then copies `Power` into `ExpectedPower`, following the project convention that the next tick is expected to repeat the last one, and resets `Power` to zero, so every tick needs new commands. `ExpectedPower` changes only at ticks. For example, a net 300 kW charge shows `Power = -300` during the tick; at the tick it stores 75 kWh, and then `ExpectedPower = -300` and `Power = 0`. Both variables receive fresh OPC UA source timestamps on every tick, including idle ticks. The service finds TickGen through the LDS, subscribes to `TickGenerator.CurrentTick`, and does not start TickGen itself.

## Run

```sh
docker compose up --build discovery tickgen meta energy-storage
```

The endpoint host, port, path, and discovery URL can be configured with `ENERGY_STORAGE_HOST`, `ENERGY_STORAGE_PORT`, `ENERGY_STORAGE_ENDPOINT_PATH`, and `ENERGY_STORAGE_DISCOVERY_URL`. `LDS_URL` selects the Local Discovery Server used for registration and for finding TickGen. MetaServer does not register with the LDS, so `META_SERVER_URL` sets its endpoint directly. EnergyStorage retries the LDS, TickGen, and MetaServer while they start. TickGen emits no ticks until a client starts a run.

## Local run and checks

From `energystorage/`:

```sh
uv run --locked --package energystorage main.py
uv run --locked --package energystorage tests/run.py
```

The tests start the LDS, MetaServer, and TickGen in-process; both come from the package's `dev` dependency group.
