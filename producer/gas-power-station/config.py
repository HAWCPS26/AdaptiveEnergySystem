"""Environment-based configuration of the gas power station."""

from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass

from aes_opcua import DEFAULT_LDS_URL, EndpointConfig

from constants import DEFAULT_ENDPOINT_PATH


# Simulation settings read from GAS_STATION_<NAME>.
FLOAT_SETTINGS = (
    "max_power_kw",
    "max_fill_level_kwh",
    "start_fill_level_kwh",
    "run_turning_rate_percent",
    "min_turning_rate_percent",
    "max_turning_rate_percent",
    "max_inflow_rate_kw",
    "max_outflow_rate_kw",
)


class ConfigurationError(ValueError):
    """An invalid gas power station setting."""


@dataclass(slots=True)
class StationConfig(EndpointConfig):
    """The station's endpoint and its fixed settings.

    Energy is given in kWh and power and flow rates in kW. The inflow is what
    the gas connection feeds into the tank, the outflow what the tank releases.
    """

    host: str = "127.0.0.1"
    port: int = 4843
    endpoint_path: str = DEFAULT_ENDPOINT_PATH
    lds_url: str | None = DEFAULT_LDS_URL

    log_level: str = "INFO"
    max_power_kw: float = 500_000.0
    max_fill_level_kwh: float = 4_000_000.0
    start_fill_level_kwh: float = 2_000_000.0
    run_turning_rate_percent: float = 90.0
    min_turning_rate_percent: float = 60.0
    max_turning_rate_percent: float = 100.0
    max_inflow_rate_kw: float = 300_000.0
    max_outflow_rate_kw: float = 500_000.0

    def __post_init__(self) -> None:
        self.check()

    @classmethod
    def from_env(cls) -> StationConfig:
        """Load the station's settings from environment variables."""
        # Start from the defaults; unset slots have no value of their own.
        config = cls()
        config.host = os.environ.get("GAS_STATION_HOST", config.host)
        config.port = _int_from_env("GAS_STATION_PORT", config.port)
        config.endpoint_path = os.environ.get(
            "GAS_STATION_ENDPOINT_PATH", config.endpoint_path
        )
        if "GAS_STATION_DISCOVERY_URL" in os.environ:
            config.discovery_url = os.environ["GAS_STATION_DISCOVERY_URL"]
        config.lds_url = os.environ.get("LDS_URL", DEFAULT_LDS_URL)
        config.log_level = os.environ.get("GAS_STATION_LOG_LEVEL", config.log_level)
        for name in FLOAT_SETTINGS:
            setting = f"GAS_STATION_{name.upper()}"
            setattr(config, name, _float_from_env(setting, getattr(config, name)))
        config.check()
        return config

    def check(self) -> None:
        """Raise for settings the station cannot work with."""
        if not self.host:
            raise ConfigurationError("GAS_STATION_HOST must not be empty")
        if not self.endpoint_path.startswith("/"):
            raise ConfigurationError("GAS_STATION_ENDPOINT_PATH must start with '/'")
        if not isinstance(logging.getLevelName(self.log_level), int):
            raise ConfigurationError(
                f"GAS_STATION_LOG_LEVEL is not a log level, not {self.log_level!r}"
            )
        if not 0 <= self.port <= 65535:
            raise ConfigurationError(
                f"port must be between 0 and 65535, not {self.port}"
            )
        if self.max_power_kw <= 0 or self.max_fill_level_kwh <= 0:
            raise ConfigurationError(
                "max_power_kw and max_fill_level_kwh must be greater than zero"
            )
        if not 0 <= self.start_fill_level_kwh <= self.max_fill_level_kwh:
            raise ConfigurationError(
                "start_fill_level_kwh must lie between zero and "
                f"max_fill_level_kwh, not {self.start_fill_level_kwh}"
            )
        rates = (
            self.min_turning_rate_percent,
            self.run_turning_rate_percent,
            self.max_turning_rate_percent,
        )
        if not 0 <= rates[0] <= rates[1] <= rates[2] <= 100:
            raise ConfigurationError(
                f"turning rates must satisfy 0 <= min <= run <= max <= 100, not {rates}"
            )
        if self.max_inflow_rate_kw < 0 or self.max_outflow_rate_kw < 0:
            raise ConfigurationError("flow rates must not be negative")


def _int_from_env(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        return int(value, 10)
    except ValueError as error:
        raise ConfigurationError(f"Invalid {name} value {value!r}: {error}") from error


def _float_from_env(name: str, default: float) -> float:
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        parsed = float(value)
    except ValueError as error:
        raise ConfigurationError(f"Invalid {name} value {value!r}: {error}") from error
    if not math.isfinite(parsed):
        raise ConfigurationError(f"Invalid {name} value {value!r}: must be finite")
    return parsed
