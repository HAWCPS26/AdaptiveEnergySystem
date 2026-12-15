"""Environment-based configuration for the streetlight group service."""

from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass
from urllib.parse import urlparse, urlunparse

from aes_opcua import DEFAULT_LDS_URL, NAMESPACE_URI, EndpointConfig

from .constants import (
    APPLICATION_URI,
    DEFAULT_ENDPOINT_PATH,
    DEFAULT_NOMINAL_POWER_KW,
)

_REQUIRED_ENV = (
    "STREETLIGHTS_APPLICATION_URI",
    "STREETLIGHTS_HOST",
    "STREETLIGHTS_PORT",
    "STREETLIGHTS_ENDPOINT_PATH",
    "STREETLIGHTS_DISCOVERY_URL",
    "STREETLIGHTS_CLIENT_URL",
    "STREETLIGHTS_DEVICE_NAME",
    "STREETLIGHTS_NAMESPACE_URI",
    "LDS_URL",
    "STREETLIGHTS_NOMINAL_POWER_KW",
    "STREETLIGHTS_INITIAL_SCALE",
    "STREETLIGHTS_RECONNECT_SECONDS",
    "STREETLIGHTS_LOG_LEVEL",
)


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

    nominal_power_kw: float = DEFAULT_NOMINAL_POWER_KW
    initial_scale: float = 1.0
    reconnect_seconds: float = 2.0
    log_level: str = "INFO"

    def __post_init__(self) -> None:
        if not self.host:
            raise ConfigurationError("STREETLIGHTS_HOST must not be empty")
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
        if not self.namespace_uri:
            raise ConfigurationError(
                "STREETLIGHTS_NAMESPACE_URI must not be empty"
            )
        _validate_opcua_url("STREETLIGHTS_DISCOVERY_URL", self.discovery_url)
        _validate_opcua_url("STREETLIGHTS_CLIENT_URL", self.client_url)
        _validate_opcua_url("LDS_URL", self.lds_url)
        if not math.isfinite(self.nominal_power_kw) or self.nominal_power_kw >= 0.0:
            raise ConfigurationError(
                "STREETLIGHTS_NOMINAL_POWER_KW must be finite and negative "
                "(negative values denote consumption)"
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
        self.log_level = _canonical_log_level(self.log_level)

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
        """Build a validated configuration from required environment variables."""
        missing = [
            name for name in _REQUIRED_ENV if not os.environ.get(name, "").strip()
        ]
        if missing:
            raise ConfigurationError(
                "Missing or empty required environment variables: "
                + ", ".join(missing)
            )

        config = cls()
        config.application_uri = _env("STREETLIGHTS_APPLICATION_URI")
        config.host = _env("STREETLIGHTS_HOST")
        config.port = _parse_port("STREETLIGHTS_PORT", _env("STREETLIGHTS_PORT"))
        config.endpoint_path = _env("STREETLIGHTS_ENDPOINT_PATH")
        config.discovery_url = _env("STREETLIGHTS_DISCOVERY_URL")
        config.client_url = _env("STREETLIGHTS_CLIENT_URL")
        config.lds_url = _env("LDS_URL")
        config.device_name = _env("STREETLIGHTS_DEVICE_NAME")
        config.namespace_uri = _env("STREETLIGHTS_NAMESPACE_URI")
        config.nominal_power_kw = _parse_float(
            "STREETLIGHTS_NOMINAL_POWER_KW",
            _env("STREETLIGHTS_NOMINAL_POWER_KW"),
        )
        config.initial_scale = _parse_float(
            "STREETLIGHTS_INITIAL_SCALE",
            _env("STREETLIGHTS_INITIAL_SCALE"),
        )
        config.reconnect_seconds = _parse_float(
            "STREETLIGHTS_RECONNECT_SECONDS",
            _env("STREETLIGHTS_RECONNECT_SECONDS"),
        )
        config.log_level = _env("STREETLIGHTS_LOG_LEVEL")
        config.__post_init__()
        return config


def _env(name: str) -> str:
    """Return a required environment value, stripped of surrounding spaces."""
    return os.environ[name].strip()


def _parse_port(name: str, value: str) -> int:
    try:
        port = int(value, 10)
    except ValueError as error:
        raise ConfigurationError(
            f"Invalid {name} value {value!r}: {error}"
        ) from error
    if not 0 <= port <= 65535:
        raise ConfigurationError(
            f"Invalid {name} value {value!r}: must be between 0 and 65535"
        )
    return port


def _parse_float(name: str, value: str) -> float:
    try:
        return float(value)
    except ValueError as error:
        raise ConfigurationError(
            f"Invalid {name} value {value!r}: {error}"
        ) from error


def _canonical_log_level(value: str) -> str:
    """Return the canonical name of a Python logging level."""
    if not isinstance(value, str):
        raise ConfigurationError(
            f"Invalid STREETLIGHTS_LOG_LEVEL value {value!r}"
        )
    numeric = logging.getLevelName(value.strip().upper())
    if not isinstance(numeric, int):
        raise ConfigurationError(
            f"Invalid STREETLIGHTS_LOG_LEVEL value {value!r}: "
            "expected a logging level such as DEBUG, INFO, WARNING or ERROR"
        )
    return logging.getLevelName(numeric)


def _validate_opcua_url(name: str, value: str | None) -> None:
    """Reject malformed endpoint URLs early instead of failing on connect."""
    if value is None:
        return
    parsed = urlparse(value)
    if parsed.scheme != "opc.tcp" or not parsed.hostname:
        raise ConfigurationError(
            f"{name} must be an opc.tcp URL, got {value!r}"
        )
