"""Environment-based deferrable-load configuration."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .constants import APPLICATION_URI, DEFAULT_ENDPOINT_PATH, DEFAULT_TICKGEN_URL


class ConfigurationError(ValueError):
    """An invalid deferrable-load environment setting."""


@dataclass(slots=True)
class LoadConfig:
    application_uri: str = APPLICATION_URI
    host: str = "127.0.0.1"
    port: int = 4842
    endpoint_path: str = DEFAULT_ENDPOINT_PATH
    discovery_url: str | None = None
    lds_url: str | None = None
    pki_dir: Path = Path("./pki")
    client_pki_dir: Path = Path("./pki/client")
    tickgen_url: str = DEFAULT_TICKGEN_URL

    @classmethod
    def from_env(cls) -> LoadConfig:
        """Load settings from the original washing-machine variables."""
        config = cls()
        config.application_uri = os.environ.get(
            "DL_APPLICATION_URI",
            config.application_uri,
        )
        config.host = os.environ.get("DL_HOST", config.host)
        config.port = _parse_port(os.environ.get("DL_PORT"), config.port)
        config.endpoint_path = os.environ.get(
            "DL_ENDPOINT_PATH",
            config.endpoint_path,
        )
        if "DL_DISCOVERY_URL" in os.environ:
            config.discovery_url = os.environ["DL_DISCOVERY_URL"]
        if "LDS_URL" in os.environ:
            config.lds_url = os.environ["LDS_URL"]
        config.pki_dir = Path(os.environ.get("DL_PKI_DIR", config.pki_dir))
        config.client_pki_dir = Path(
            os.environ.get("DL_CLIENT_PKI_DIR", config.client_pki_dir)
        )
        config.tickgen_url = os.environ.get("TICKGEN_URL", config.tickgen_url)
        if not config.endpoint_path.startswith("/"):
            raise ConfigurationError("DL_ENDPOINT_PATH must start with '/'")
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
        raise ConfigurationError(f"Invalid DL_PORT value {value!r}: {error}") from error
