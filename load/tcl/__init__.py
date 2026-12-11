"""TCL Heating Unit OPC UA service package."""

from .config import ConfigurationError, TCLConfig
from .constants import (
    APPLICATION_URI,
    DEFAULT_ENDPOINT_PATH,
    NAMESPACE_URI,
    SOFTWARE_VERSION,
)
from .model import TCLHeatingUnit
from .schemas import EMSMode, TCLError, TCLErrorKind, TCLStateSnapshot
from .server import TCLHeatingUnitServer
from .thermal import ThermalParameters, ThermalZoneSimulator

__all__ = [
    "APPLICATION_URI",
    "ConfigurationError",
    "DEFAULT_ENDPOINT_PATH",
    "EMSMode",
    "NAMESPACE_URI",
    "SOFTWARE_VERSION",
    "TCLConfig",
    "TCLError",
    "TCLErrorKind",
    "TCLHeatingUnit",
    "TCLHeatingUnitServer",
    "TCLStateSnapshot",
    "ThermalParameters",
    "ThermalZoneSimulator",
]
