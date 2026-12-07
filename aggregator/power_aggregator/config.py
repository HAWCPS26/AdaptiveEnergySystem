"""Environment-based power-aggregator configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass

from .constants import DEFAULT_ENDPOINT_PATH, DEFAULT_SOURCE_URL, DEFAULT_TICKGEN_URL


class ConfigurationError(ValueError):
    """An invalid power-aggregator environment setting."""


@dataclass(slots=True)
class AggregatorConfig:
    host: str = "127.0.0.1"
    port: int = 4844
    endpoint_path: str = DEFAULT_ENDPOINT_PATH
    discovery_url: str | None = None
    tickgen_url: str = DEFAULT_TICKGEN_URL
    lds_url: str | None = None
    source_urls: tuple[str, ...] = (DEFAULT_SOURCE_URL,)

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
        config.tickgen_url = os.environ.get("TICKGEN_URL", config.tickgen_url)
        if "LDS_URL" in os.environ:
            config.lds_url = os.environ["LDS_URL"]
        if "AGGREGATOR_SOURCE_URLS" in os.environ:
            config.source_urls = tuple(
                url.strip()
                for url in os.environ["AGGREGATOR_SOURCE_URLS"].split(",")
                if url.strip()
            )
        if not config.endpoint_path.startswith("/"):
            raise ConfigurationError("AGGREGATOR_ENDPOINT_PATH must start with '/'")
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
        if not 0 <= port <= 65535:
            raise ValueError("must be between 0 and 65535")
        return port
    except ValueError as error:
        raise ConfigurationError(
            f"Invalid AGGREGATOR_PORT value {value!r}: {error}"
        ) from error
