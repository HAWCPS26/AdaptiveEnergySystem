"""Environment-based energy-storage server configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass

from .constants import (
    DEFAULT_ENDPOINT_PATH,
    DEFAULT_META_SERVER_URL,
    DEFAULT_TICKGEN_URL,
)


class ConfigurationError(ValueError):
    """An invalid energy-storage server setting."""


@dataclass(slots=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 4848
    endpoint_path: str = DEFAULT_ENDPOINT_PATH
    discovery_url: str | None = None
    meta_server_url: str = DEFAULT_META_SERVER_URL
    tickgen_url: str = DEFAULT_TICKGEN_URL

    @classmethod
    def from_env(cls) -> ServerConfig:
        config = cls()
        config.host = os.environ.get("ENERGY_STORAGE_HOST", config.host)
        config.port = _parse_port(
            os.environ.get("ENERGY_STORAGE_PORT"),
            config.port,
        )
        config.endpoint_path = os.environ.get(
            "ENERGY_STORAGE_ENDPOINT_PATH",
            config.endpoint_path,
        )
        config.discovery_url = os.environ.get(
            "ENERGY_STORAGE_DISCOVERY_URL",
            config.discovery_url,
        )
        config.meta_server_url = os.environ.get(
            "META_SERVER_URL",
            config.meta_server_url,
        )
        config.tickgen_url = os.environ.get("TICKGEN_URL", config.tickgen_url)
        if not config.endpoint_path.startswith("/"):
            raise ConfigurationError("ENERGY_STORAGE_ENDPOINT_PATH must start with '/'")
        return config

    def endpoint_url(self) -> str:
        if self.discovery_url is not None:
            return self.discovery_url
        return f"opc.tcp://{self.host}:{self.port}{self.endpoint_path}"


def _parse_port(value: str | None, default: int) -> int:
    if value is None:
        return default
    try:
        port = int(value, 10)
    except ValueError as error:
        raise ConfigurationError(
            f"Invalid ENERGY_STORAGE_PORT value {value!r}: must be an integer"
        ) from error
    if not 1 <= port <= 65535:
        raise ConfigurationError(
            f"Invalid ENERGY_STORAGE_PORT value {value!r}: must be between 1 and 65535"
        )
    return port