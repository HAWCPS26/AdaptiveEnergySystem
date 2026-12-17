# MetaServer

MetaServer serves shared OPC UA data type declarations in the `urn:AdaptiveEnergySystem` namespace. Other network components can reference these data types when defining their own variables and object types.

## Data types

```text
Double
├── Kilowatt (2001)
└── KilowattHour (2002)
```

`Kilowatt` and `KilowattHour` are concrete custom subtypes of the built-in OPC UA `Double` DataType, with numeric identifiers `2001` and `2002` in the `urn:AdaptiveEnergySystem` namespace. Since OPC UA NodeIds are resolved in a server's own address space, consuming servers should read the type metadata from MetaServer, import the type under the same namespace URI and identifier locally, and use that local DataType NodeId in their variable declarations.

MetaServer currently defines no custom ObjectTypes, variables, or component instances; its custom types describe power (`Kilowatt`) and energy (`KilowattHour`).

## Run and checks

```sh
uv run --locked --package meta-server main.py
uv run --locked --package meta-server tests/run.py
```