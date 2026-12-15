"""Configuration shared by OPC UA servers."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class EndpointConfig:
    host: str = "127.0.0.1"
    port: int = 4845
    endpoint_path: str = "/AdaptiveEnergySystem/Discovery"
    discovery_url: str | None = None
    lds_url: str | None = None

    def endpoint_url(self) -> str:
        if self.discovery_url is not None:
            return self.discovery_url
        return f"opc.tcp://{self.host}:{self.port}{self.endpoint_path}"
