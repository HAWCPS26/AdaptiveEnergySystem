# Local Discovery Server

A small standalone OPC UA Local Discovery Server (LDS). AsyncUA provides the
standard `RegisterServer`, `RegisterServer2`, and `FindServers` services; this
service only supplies the endpoint and process lifecycle.

Servers register their application URI and discovery URL and renew the
registration every 30 seconds. Clients call `FindServers`, then connect directly
to the returned endpoints. The LDS does not proxy sessions or subscriptions.

## Configuration

| Variable | Default |
|---|---|
| `DISCOVERY_HOST` | `127.0.0.1` |
| `DISCOVERY_PORT` | `4845` |
| `DISCOVERY_ENDPOINT_PATH` | `/AdaptiveEnergySystem/Discovery` |
| `DISCOVERY_URL` | Derived from host, port, and path |
| `DISCOVERY_LOG_LEVEL` | `INFO` |

`LDS_URL` defaults to the local discovery endpoint on application services.
They register themselves and resolve remote services by application URI instead
of using service-specific remote URL settings.
