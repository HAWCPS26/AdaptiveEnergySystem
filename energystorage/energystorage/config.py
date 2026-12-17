"""Environment-based energy-storage server configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass

from aes_opcua import DEFAULT_LDS_URL, EndpointConfig

from .constants import DEFAULT_ENDPOINT_PATH, DEFAULT_META_SERVER_URL


class ConfigurationError(ValueError):
    """An invalid energy-storage server setting."""


@dataclass(slots=True)
class ServerConfig(EndpointConfig):
    port: int = 4848
    endpoint_path: str = DEFAULT_ENDPOINT_PATH
    meta_server_url: str = DEFAULT_META_SERVER_URL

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
        config.lds_url = os.environ.get("LDS_URL", DEFAULT_LDS_URL)
        if not config.endpoint_path.startswith("/"):
            raise ConfigurationError("ENERGY_STORAGE_ENDPOINT_PATH must start with '/'")
        return config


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