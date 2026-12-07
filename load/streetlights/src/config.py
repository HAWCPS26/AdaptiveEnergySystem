"""Environment-based configuration for the streetlight group service."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from urllib.parse import urlparse, urlunparse

from aes_opcua import DEFAULT_LDS_URL, EndpointConfig

from .constants import APPLICATION_URI, DEFAULT_ENDPOINT_PATH, NAMESPACE_URI


class ConfigurationError(ValueError):
    """An invalid streetlights environment setting."""


@dataclass(slots=True)
class StreetlightsConfig(EndpointConfig):
    """Discovery, endpoint, and initial simulation settings."""

    host: str = "127.0.0.1"
    port: int = 4846
    endpoint_path: str = DEFAULT_ENDPOINT_PATH
    lds_url: str | None = DEFAULT_LDS_URL

    application_uri: str = APPLICATION_URI
    device_name: str = "Streetlights_01"
    namespace_uri: str = NAMESPACE_URI
    client_url: str | None = None

    nominal_power_kw: float = 5717.0
    initial_scale: float = 1.0
    reconnect_seconds: float = 2.0

    def __post_init__(self) -> None:
        if not self.endpoint_path.startswith("/"):
            raise ConfigurationError(
                "STREETLIGHTS_ENDPOINT_PATH must start with '/'"
            )
        if not 0 <= self.port <= 65535:
            raise ConfigurationError(
                f"STREETLIGHTS_PORT must be between 0 and 65535, got {self.port}"
            )
        if not self.device_name:
            raise ConfigurationError("STREETLIGHTS_DEVICE_NAME must not be empty")
        if not self.application_uri:
            raise ConfigurationError(
                "STREETLIGHTS_APPLICATION_URI must not be empty"
            )
        if not math.isfinite(self.nominal_power_kw) or self.nominal_power_kw <= 0.0:
            raise ConfigurationError(
                "STREETLIGHTS_NOMINAL_POWER_KW must be finite and greater than zero"
            )
        if (
            not math.isfinite(self.initial_scale)
            or not 0.0 <= self.initial_scale <= 1.0
        ):
            raise ConfigurationError(
                "STREETLIGHTS_INITIAL_SCALE must be between 0 and 1"
            )
        if not math.isfinite(self.reconnect_seconds) or self.reconnect_seconds <= 0.0:
            raise ConfigurationError(
                "STREETLIGHTS_RECONNECT_SECONDS must be finite and greater than zero"
            )

    @property
    def local_client_url(self) -> str:
        """URL used by the in-process tick bridge to call this server.

        A bind address such as 0.0.0.0 cannot be used as a connect address, so
        it is replaced by 127.0.0.1 unless ``STREETLIGHTS_CLIENT_URL`` is set.
        """
        if self.client_url:
            return self.client_url

        parsed = urlparse(self.endpoint_url())
        host = parsed.hostname or "127.0.0.1"
        if host in {"0.0.0.0", "::", "[::]"}:
            host = "127.0.0.1"
        port = f":{parsed.port}" if parsed.port else ""
        return urlunparse(parsed._replace(netloc=f"{host}{port}"))

    @classmethod
    def from_env(cls) -> StreetlightsConfig:
        """Build a validated configuration from environment variables."""
        config = cls()
        config.application_uri = os.environ.get(
            "STREETLIGHTS_APPLICATION_URI",
            config.application_uri,
        )
        config.host = os.environ.get("STREETLIGHTS_HOST", config.host)
        config.port = _parse_port(os.environ.get("STREETLIGHTS_PORT"), config.port)
        config.endpoint_path = os.environ.get(
            "STREETLIGHTS_ENDPOINT_PATH",
            config.endpoint_path,
        )
        if "STREETLIGHTS_DISCOVERY_URL" in os.environ:
            config.discovery_url = os.environ["STREETLIGHTS_DISCOVERY_URL"]
        elif "STREETLIGHTS_ENDPOINT" in os.environ:
            # Kept for older local setups. The advertised URL should normally
            # use the container host name, not a wildcard bind address.
            config.discovery_url = os.environ["STREETLIGHTS_ENDPOINT"]
        config.lds_url = os.environ.get("LDS_URL", DEFAULT_LDS_URL)
        config.device_name = os.environ.get(
            "STREETLIGHTS_DEVICE_NAME",
            config.device_name,
        )
        config.namespace_uri = os.environ.get(
            "STREETLIGHTS_NAMESPACE_URI",
            config.namespace_uri,
        )
        config.client_url = os.environ.get("STREETLIGHTS_CLIENT_URL")
        config.nominal_power_kw = _parse_float(
            "STREETLIGHTS_NOMINAL_POWER_KW",
            config.nominal_power_kw,
        )
        config.initial_scale = _parse_float(
            "STREETLIGHTS_INITIAL_SCALE",
            config.initial_scale,
        )
        config.reconnect_seconds = _parse_float(
            "STREETLIGHTS_RECONNECT_SECONDS",
            config.reconnect_seconds,
        )
        config.__post_init__()
        return config


def _parse_port(value: str | None, default: int) -> int:
    if value is None:
        return default
    try:
        port = int(value, 10)
    except ValueError as error:
        raise ConfigurationError(
            f"Invalid STREETLIGHTS_PORT value {value!r}: {error}"
        ) from error
    if not 0 <= port <= 65535:
        raise ConfigurationError(
            f"Invalid STREETLIGHTS_PORT value {value!r}: must be between 0 and 65535"
        )
    return port


def _parse_float(name: str, default: float) -> float:
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError as error:
        raise ConfigurationError(
            f"Invalid {name} value {value!r}: {error}"
        ) from error
