"""Environment-based example-server configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass

from .constants import DEFAULT_ENDPOINT_PATH, DEFAULT_META_SERVER_URL


@dataclass(slots=True)
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 4851
    endpoint_path: str = DEFAULT_ENDPOINT_PATH
    discovery_url: str | None = None
    meta_server_url: str = DEFAULT_META_SERVER_URL

    @classmethod
    def from_env(cls) -> ServerConfig:
        config = cls()
        config.host = os.environ.get("EXAMPLE_SERVER_HOST", config.host)
        config.port = int(os.environ.get("EXAMPLE_SERVER_PORT", config.port))
        config.endpoint_path = os.environ.get(
            "EXAMPLE_SERVER_ENDPOINT_PATH",
            config.endpoint_path,
        )
        config.discovery_url = os.environ.get(
            "EXAMPLE_SERVER_DISCOVERY_URL",
            config.discovery_url,
        )
        config.meta_server_url = os.environ.get(
            "META_SERVER_URL",
            config.meta_server_url,
        )
        if not config.endpoint_path.startswith("/"):
            raise ValueError("EXAMPLE_SERVER_ENDPOINT_PATH must start with '/'")
        if not 0 <= config.port <= 65535:
            raise ValueError("EXAMPLE_SERVER_PORT must be between 0 and 65535")
        return config

    def endpoint_url(self) -> str:
        if self.discovery_url is not None:
            return self.discovery_url
        return f"opc.tcp://{self.host}:{self.port}{self.endpoint_path}"