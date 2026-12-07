"""Environment-based power-aggregator configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass

from aes_opcua import DEFAULT_LDS_URL, EndpointConfig

from .constants import DEFAULT_ENDPOINT_PATH


class ConfigurationError(ValueError):
    """An invalid power-aggregator environment setting."""


@dataclass(slots=True)
class AggregatorConfig(EndpointConfig):
    port: int = 4844
    endpoint_path: str = DEFAULT_ENDPOINT_PATH

    @classmethod
    def from_env(cls) -> AggregatorConfig:
        config = cls()
        config.host = os.environ.get("AGGREGATOR_HOST", config.host)
        config.port = _parse_port(os.environ.get("AGGREGATOR_PORT"), config.port)
        config.endpoint_path = os.environ.get(
            "AGGREGATOR_ENDPOINT_PATH",
            config.endpoint_path,
        )
        if "AGGREGATOR_DISCOVERY_URL" in os.environ:
            config.discovery_url = os.environ["AGGREGATOR_DISCOVERY_URL"]
        config.lds_url = os.environ.get("LDS_URL", DEFAULT_LDS_URL)
        if not config.endpoint_path.startswith("/"):
            raise ConfigurationError("AGGREGATOR_ENDPOINT_PATH must start with '/'")
        return config


def _parse_port(value: str | None, default: int) -> int:
    if value is None:
        return default
    try:
        port = int(value, 10)
        if not 0 <= port <= 65535:
            raise ValueError("must be between 0 and 65535")
        return port
    except ValueError as error:
        raise ConfigurationError(
            f"Invalid AGGREGATOR_PORT value {value!r}: {error}"
        ) from error
