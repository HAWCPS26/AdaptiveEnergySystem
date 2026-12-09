"""Environment-based MetaServer configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .constants import DEFAULT_ENDPOINT_PATH


class ConfigurationError(ValueError):
    """An invalid MetaServer environment setting."""


@dataclass(slots=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 4850
    endpoint_path: str = DEFAULT_ENDPOINT_PATH
    discovery_url: str | None = None
    pki_dir: Path = Path("./pki")

    @classmethod
    def from_env(cls) -> ServerConfig:
        """Load settings from MetaServer's environment variables."""
        config = cls()
        config.host = os.environ.get("META_HOST", config.host)
        config.port = _parse_int_env("META_PORT", config.port, maximum=65535)
        config.endpoint_path = os.environ.get(
            "META_ENDPOINT_PATH",
            config.endpoint_path,
        )
        if "META_DISCOVERY_URL" in os.environ:
            config.discovery_url = os.environ["META_DISCOVERY_URL"]
        config.pki_dir = Path(os.environ.get("META_PKI_DIR", config.pki_dir))
        if not config.endpoint_path.startswith("/"):
            raise ConfigurationError("META_ENDPOINT_PATH must start with '/'")
        return config

    def endpoint_url(self) -> str:
        if self.discovery_url is not None:
            return self.discovery_url
        return f"opc.tcp://{self.host}:{self.port}{self.endpoint_path}"


def _parse_int_env(name: str, default: int, maximum: int) -> int:
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        parsed = int(value, 10)
        if not 0 <= parsed <= maximum:
            raise ValueError(f"must be between 0 and {maximum}")
        return parsed
    except ValueError as error:
        raise ConfigurationError(f"Invalid {name} value {value!r}: {error}") from error
