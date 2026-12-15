# AES OPC UA framework

Shared infrastructure for the Python OPC UA services:

- `OpcUaService`: endpoint setup, build information, task lifecycle, signals,
  anonymous endpoint handling, and retrying LDS registration.
- `SubscriptionClient`: reconnecting sessions and monitored-item queues.
- `TickGenClient`: discovers TickGen by application URI and emits complete tick
  updates with simulation time and duration.
- `find_servers` and `find_server_url`: small LDS discovery helpers.

Services keep only their configuration, address space, and domain behavior.
