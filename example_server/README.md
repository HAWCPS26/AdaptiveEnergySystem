# ExampleServer

ExampleServer demonstrates importing MetaServer's `Kilowatt` DataType and using it in a server-owned ObjectType. It connects to `opc.tcp://meta:4850/AdaptiveEnergySystem/MetaServer`, discovers the concrete `Kilowatt` subtype of `Double`, and imports its name, namespace identity, identifier, and description into its own address space. The import is local because OPC UA NodeIds are scoped to a server's address space.

## Example model

```text
Objects
└── ExamplePowerPlant (instance, 3003)
    └── CurrentPowerOutput: Kilowatt (initial value 0.0)

ObjectTypes
└── ExamplePowerPlantType (3001)
    └── CurrentPowerOutput: Kilowatt (mandatory, 3002)
```

The imported type keeps MetaServer's namespace URI and numeric identifier (`urn:AdaptiveEnergySystem`, `2001`). The server endpoint is `opc.tcp://example-server:4851/AdaptiveEnergySystem/ExampleServer` inside the Compose network and host port `4851` when published.

## Run

```sh
docker compose up --build meta example-server
```

`META_SERVER_URL` can be set to another reachable MetaServer endpoint. ExampleServer retries connection attempts while MetaServer is starting and fails setup if the expected `Kilowatt` DataType is not available.

## Checks

```sh
uv run --no-project tests/run.py
```