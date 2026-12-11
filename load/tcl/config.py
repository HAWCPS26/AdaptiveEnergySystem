"""Environment-based configuration for the TCL heating unit OPC UA service."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import math
import os
from pathlib import Path
from typing import Optional

from aes_opcua import DEFAULT_LDS_URL, EndpointConfig

from .constants import APPLICATION_URI, DEFAULT_ENDPOINT_PATH

_log = logging.getLogger(__name__)


class ConfigurationError(ValueError):
    """Invalid TCL heating unit environment setting."""


@dataclass(slots=True)
class TCLConfig(EndpointConfig):
    """Validated endpoint, thermal, and control configuration for the TCL service."""

    application_uri: str = APPLICATION_URI             # OPC UA application URI
    port: int = 4841                                   # Default unassigned service port
    endpoint_path: str = DEFAULT_ENDPOINT_PATH         # OPC UA server endpoint path
    pki_dir: Path = Path("./pki")                      # Server PKI directory
    client_pki_dir: Path = Path("./pki/client")        # Client PKI directory
    nominal_power_kw: float = 2.0                      # Nominal heater rating (kW)
    setpoint_temp_c: float = 21.0                      # Initial target temperature (°C)
    deadband_c: float = 1.0                            # Hysteresis width (°C)
    safety_min_temp_c: float = 18.0                    # Hard lower safety limit (°C)
    safety_max_temp_c: float = 25.0                    # Hard upper safety limit (°C)
    initial_temp_c: float = 20.0                       # Starting zone temperature (°C)
    ambient_temp_c: float = 5.0                        # Outdoor ambient temperature (°C)
    thermal_resistance_c_per_kw: float = 10.0          # Envelope resistance (°C/kW)
    thermal_capacitance_kwh_per_c: float = 1.5         # Zone capacitance (kWh/°C)
    initial_scale: int = 1                             # Initial power scale multiplier
    enable_sim_control: bool = False                   # Enable local-only SimulationControl
    sim_dt_seconds: float = 900.0                      # Default local step duration (s)

    # ------------------ Public Functions ------------------

    @classmethod
    def from_env(cls) -> TCLConfig:
        """
        Load and validate TCL service settings from environment variables.

        Params:
            None
        Returns:
            Validated TCLConfig instance
        Raises:
            ConfigurationError: If any environment variable is malformed or out of bounds
        """
        config = cls()
        config.application_uri = os.environ.get(
            "TCL_APPLICATION_URI",
            config.application_uri,
        )
        config.host = os.environ.get("TCL_HOST", config.host)
        config.port = _parse_port(os.environ.get("TCL_PORT"), config.port)
        config.endpoint_path = os.environ.get(
            "TCL_ENDPOINT_PATH",
            config.endpoint_path,
        )
        if "TCL_DISCOVERY_URL" in os.environ:
            config.discovery_url = os.environ["TCL_DISCOVERY_URL"]
        config.lds_url = os.environ.get("LDS_URL", DEFAULT_LDS_URL)
        config.pki_dir = Path(os.environ.get("TCL_PKI_DIR", str(config.pki_dir)))
        config.client_pki_dir = Path(
            os.environ.get("TCL_CLIENT_PKI_DIR", str(config.client_pki_dir))
        )

        # Parse physical thermal and control parameters
        config.nominal_power_kw = _parse_float(
            "TCL_NOMINAL_POWER_KW", config.nominal_power_kw
        )
        config.setpoint_temp_c = _parse_float(
            "TCL_SETPOINT_TEMP_C", config.setpoint_temp_c
        )
        config.deadband_c = _parse_float("TCL_DEADBAND_C", config.deadband_c)
        config.safety_min_temp_c = _parse_float(
            "TCL_SAFETY_MIN_TEMP_C", config.safety_min_temp_c
        )
        config.safety_max_temp_c = _parse_float(
            "TCL_SAFETY_MAX_TEMP_C", config.safety_max_temp_c
        )
        config.initial_temp_c = _parse_float(
            "TCL_INITIAL_TEMP_C", config.initial_temp_c
        )
        config.ambient_temp_c = _parse_float(
            "TCL_AMBIENT_TEMP_C", config.ambient_temp_c
        )
        config.thermal_resistance_c_per_kw = _parse_float(
            "TCL_THERMAL_RESISTANCE_C_PER_KW", config.thermal_resistance_c_per_kw
        )
        config.thermal_capacitance_kwh_per_c = _parse_float(
            "TCL_THERMAL_CAPACITANCE_KWH_PER_C", config.thermal_capacitance_kwh_per_c
        )
        config.initial_scale = _parse_non_negative_int(
            "TCL_INITIAL_SCALE", config.initial_scale
        )
        config.enable_sim_control = _parse_bool(
            "TCL_ENABLE_SIM_CONTROL", config.enable_sim_control
        )
        config.sim_dt_seconds = _parse_float(
            "TCL_SIM_DT_SECONDS", config.sim_dt_seconds
        )

        config.validate()
        return config

    def validate(self) -> None:
        """
        Verify endpoint syntax, positive physical constants, and safety ranges.

        Params:
            None
        Returns:
            None
        Raises:
            ConfigurationError: If any cross-field invariant is violated
        """
        if not self.endpoint_path.startswith("/"):
            _log.error("TCL_ENDPOINT_PATH must start with '/'.")
            raise ConfigurationError("TCL_ENDPOINT_PATH must start with '/'")

        if not math.isfinite(self.nominal_power_kw) or self.nominal_power_kw <= 0.0:
            _log.error("TCL_NOMINAL_POWER_KW must be strictly positive and finite.")
            raise ConfigurationError("TCL_NOMINAL_POWER_KW must be > 0.")

        if (
            not math.isfinite(self.thermal_resistance_c_per_kw)
            or self.thermal_resistance_c_per_kw <= 0.0
            or not math.isfinite(self.thermal_capacitance_kwh_per_c)
            or self.thermal_capacitance_kwh_per_c <= 0.0
        ):
            _log.error("Thermal resistance and capacitance must be strictly positive.")
            raise ConfigurationError("Thermal parameters must be strictly positive.")

        if not math.isfinite(self.sim_dt_seconds) or self.sim_dt_seconds <= 0.0:
            _log.error("TCL_SIM_DT_SECONDS must be strictly positive.")
            raise ConfigurationError("TCL_SIM_DT_SECONDS must be > 0.")

        if not isinstance(self.initial_scale, int) or isinstance(self.initial_scale, bool) or self.initial_scale < 0:
            _log.error("TCL_INITIAL_SCALE must be a non-negative integer.")
            raise ConfigurationError("TCL_INITIAL_SCALE must be >= 0.")

        if not (self.safety_min_temp_c < self.setpoint_temp_c < self.safety_max_temp_c):
            _log.error("TCL_SETPOINT_TEMP_C must lie strictly inside safety bounds.")
            raise ConfigurationError(
                "TCL_SETPOINT_TEMP_C must lie between safety limits."
            )

        safety_span: float = self.safety_max_temp_c - self.safety_min_temp_c
        if not math.isfinite(self.deadband_c) or self.deadband_c <= 0.0 or self.deadband_c >= safety_span:
            _log.error("TCL_DEADBAND_C must lie in (0, safety_span).")
            raise ConfigurationError("TCL_DEADBAND_C is outside valid safety span.")


def _parse_port(value: Optional[str], default: int) -> int:
    """
    Parse and range-check an integer TCP port from an environment string.

    Params:
        value: Raw environment variable string or None
        default: Fallback port number
    Returns:
        Validated TCP port number
    Raises:
        ConfigurationError: If value is not an integer within 0..65535
    """
    if value is None:
        return default
    try:
        port: int = int(value, 10)
        if not 0 <= port <= 65535:
            raise ValueError("must be between 0 and 65535")
        return port
    except ValueError as exc:
        _log.error(f"Invalid TCL_PORT value {value!r}: {exc}")
        raise ConfigurationError(f"Invalid TCL_PORT value {value!r}: {exc}") from exc


def _parse_float(env_key: str, default: float) -> float:
    """
    Parse a finite floating-point setting from an environment variable.

    Params:
        env_key: Environment variable name
        default: Fallback float value
    Returns:
        Parsed finite float value
    Raises:
        ConfigurationError: If the raw string cannot be converted to a finite float
    """
    raw: Optional[str] = os.environ.get(env_key)
    if raw is None:
        return default
    try:
        parsed: float = float(raw)
        if not math.isfinite(parsed):
            raise ValueError("must be finite")
        return parsed
    except ValueError as exc:
        _log.error(f"Invalid {env_key} value {raw!r}: {exc}")
        raise ConfigurationError(f"Invalid {env_key} value {raw!r}") from exc


def _parse_non_negative_int(env_key: str, default: int) -> int:
    """
    Parse a non-negative integer setting from an environment variable.

    Params:
        env_key: Environment variable name
        default: Fallback integer value
    Returns:
        Validated non-negative integer
    Raises:
        ConfigurationError: If the raw string is not a non-negative integer
    """
    raw: Optional[str] = os.environ.get(env_key)
    if raw is None:
        return default
    try:
        parsed: int = int(raw, 10)
        if parsed < 0:
            raise ValueError("must be non-negative")
        return parsed
    except ValueError as exc:
        _log.error(f"Invalid {env_key} value {raw!r}: {exc}")
        raise ConfigurationError(f"Invalid {env_key} value {raw!r}: {exc}") from exc


def _parse_bool(env_key: str, default: bool) -> bool:
    """
    Parse a boolean flag from an environment variable.

    Params:
        env_key: Environment variable name
        default: Fallback boolean value
    Returns:
        Parsed boolean value
    Raises:
        ConfigurationError: If the raw string is not a recognized boolean token
    """
    raw: Optional[str] = os.environ.get(env_key)
    if raw is None:
        return default
    normalized: str = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    _log.error(f"Invalid boolean {env_key} value {raw!r}.")
    raise ConfigurationError(f"Invalid boolean {env_key} value {raw!r}")
