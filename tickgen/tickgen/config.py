"""Environment-based TickGen configuration."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .constants import (
    DEFAULT_ENDPOINT_PATH,
    DEFAULT_SIMULATED_TICK_SECONDS,
    UINT64_MAX,
)
from .time_utils import as_utc


class ConfigurationError(ValueError):
    """An invalid TickGen environment setting."""


@dataclass(slots=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 4840
    endpoint_path: str = DEFAULT_ENDPOINT_PATH
    discovery_url: str | None = None
    pki_dir: Path = Path("./pki")
    tick_interval: float = 10.0
    simulated_tick_seconds: float = DEFAULT_SIMULATED_TICK_SECONDS
    start_time: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    start_ticks: int = 0
    start_delay: float = 0.0

    @classmethod
    def from_env(cls) -> ServerConfig:
        """Load settings from the original TickGen environment variables."""
        config = cls()
        config.host = os.environ.get("TICKGEN_HOST", config.host)
        config.port = _parse_int_env("TICKGEN_PORT", config.port, maximum=65535)
        config.endpoint_path = os.environ.get(
            "TICKGEN_ENDPOINT_PATH",
            config.endpoint_path,
        )
        if "TICKGEN_DISCOVERY_URL" in os.environ:
            config.discovery_url = os.environ["TICKGEN_DISCOVERY_URL"]
        config.pki_dir = Path(os.environ.get("TICKGEN_PKI_DIR", config.pki_dir))
        config.start_ticks = _parse_int_env(
            "TICKGEN_START_TICKS",
            config.start_ticks,
            maximum=UINT64_MAX,
        )
        config.tick_interval = _duration_from_seconds(
            _parse_float_env("TICKGEN_TICK_INTERVAL_SECONDS", config.tick_interval),
            "Tick interval",
            allow_zero=False,
        )
        config.simulated_tick_seconds = _duration_from_seconds(
            _parse_float_env(
                "TICKGEN_SIMULATED_TICK_SECONDS",
                config.simulated_tick_seconds,
            ),
            "Simulated tick duration",
            allow_zero=False,
        )
        config.start_delay = _duration_from_seconds(
            _parse_float_env("TICKGEN_START_DELAY_SECONDS", config.start_delay),
            "Start delay",
            allow_zero=True,
        )
        if "TICKGEN_START_TIME" in os.environ:
            value = os.environ["TICKGEN_START_TIME"]
            try:
                rfc3339_value = (
                    value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
                )
                parsed_start_time = datetime.fromisoformat(rfc3339_value)
                if parsed_start_time.tzinfo is None:
                    raise ValueError("missing UTC offset")
                config.start_time = as_utc(parsed_start_time)
            except ValueError as error:
                raise ConfigurationError(
                    f"TICKGEN_START_TIME must be RFC 3339: {error}"
                ) from error
        if not config.endpoint_path.startswith("/"):
            raise ConfigurationError("TICKGEN_ENDPOINT_PATH must start with '/'")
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


def _parse_float_env(name: str, default: float) -> float:
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError as error:
        raise ConfigurationError(f"Invalid {name} value {value!r}: {error}") from error


def _duration_from_seconds(seconds: float, name: str, allow_zero: bool) -> float:
    valid = math.isfinite(seconds) and (seconds >= 0.0 if allow_zero else seconds > 0.0)
    if not valid:
        requirement = (
            "finite and not negative" if allow_zero else "finite and greater than zero"
        )
        raise ConfigurationError(f"{name} must be {requirement}")
    return seconds