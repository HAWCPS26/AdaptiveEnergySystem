# PV Generator (`producer/pv-generator`)

500-kWp-Photovoltaikanlage als OPC-UA-Server für `urn:AdaptiveEnergySystem`.
Abonniert `TickGen` (15-Min-Ticks), registriert sich automatisch beim Local Discovery Server (`LDS_URL`) und stellt `Power` + `ExpectedPower` (positiv, kW) für den `PowerAggregator` bereit.

## Dateien

- `profiles.py` & `profiles_50hertz.csv` – 15-Min-Tagesprofile (`summer`, `cloudy`, `winter`) + `sine`-Fallback.
- `pv_anlage.py` – `PVAnlage`-Klasse mit Cut-in (`5 kW`), Rampen (`UR/DR = 50 kW/Tick`), Persistenz-Forecast, Flexibilität und Kosten.
- `main.py` – OPC-UA-Server (`urn:AdaptiveEnergySystem:PVGenerator`), LDS-Registrierung und `TickGen`-Client.

## Konfiguration (Env)

| Variable | Standard | Bedeutung |
| :--- | :--- | :--- |
| `PV_HOST` | `127.0.0.1` (`0.0.0.0` in Docker) | Bind-Adresse |
| `PV_PORT` | `4847` | Server-Port |
| `PV_DISCOVERY_URL` | abgeleitet | URL für LDS-Registrierung (`opc.tcp://pv-generator:4847/AdaptiveEnergySystem/PVGenerator`) |
| `LDS_URL` | *(aus `.env`)* | Local Discovery Server (`opc.tcp://discovery:4845/AdaptiveEnergySystem/Discovery`) |
| `TICKGEN_URL` | `opc.tcp://127.0.0.1:4840/AdaptiveEnergySystem/TickGen` | TickGen-Endpunkt |
| `PV_PROFILE` | `summer` | `summer` \| `cloudy` \| `winter` \| `sine` |
| `PV_FORECAST_STEPS` | `4` | Prognosehorizont `k` in Ticks |

## OPC-UA-Knoten (`Objects/PVGenerator`)

- **Für `PowerAggregator`:** `Power` (`Double`, kW), `ExpectedPower` (`Double`, kW für nächsten Tick)
- **PV-Telemetrie:** `CurrentPowerKw`, `EnergyDeliveredKwh`, `State` (`OFF`/`MPPT`/`CURTAILED`/`FAULT`), `PowerForecast` (`Double[k]`), `AvailableFlexibility` (`Double[2]`), `SimulationTime`, `TickGenConnected`
- **Configuration (`Property`):** `P_Min`, `P_Max`, `P_CutIn`, `UpRampRate`, `DownRampRate`, `FuelCost`, `MaintenanceCost`, `StartupCost`, `ShutdownCost`
- **Methoden:** `SetCurtailment(P_Limit: Double)`, `TriggerFault()`, `ClearFault()`

## Standalone-Start im bestehenden Docker-Netzwerk

Wenn das Hauptsystem (`docker compose up` im Repo-Root) bereits läuft:

```powershell
cd producer\pv-generator
docker build -t pv-generator .
docker run --rm --name pv-generator -p 4847:4847 --network adaptiveenergysystem_powergrid pv-generator
```

*(Mit `--name pv-generator` löst der `PowerAggregator` den Hostnamen aus `PV_DISCOVERY_URL` automatisch auf und summiert die PV-Leistung sofort mit ein.)*
