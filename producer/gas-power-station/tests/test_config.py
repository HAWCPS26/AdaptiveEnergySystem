"""Environment-based settings of the gas power station."""

import os
import unittest
from unittest import mock

from config import ConfigurationError, StationConfig


class DefaultsTest(unittest.TestCase):
    def test_defaults_describe_the_station_in_docker_compose(self) -> None:
        config = StationConfig()
        self.assertEqual(config.port, 4843)
        self.assertEqual(config.endpoint_path, "/AdaptiveEnergySystem/GasPowerStation")
        self.assertIsNone(config.discovery_url)
        self.assertIn(":4843", config.endpoint_url())


class FromEnvTest(unittest.TestCase):
    def read(self, **settings: str) -> StationConfig:
        environment = {f"GAS_STATION_{name}": value for name, value in settings.items()}
        with mock.patch.dict(os.environ, environment, clear=True):
            return StationConfig.from_env()

    def test_settings_come_from_the_environment(self) -> None:
        config = self.read(
            HOST="0.0.0.0",
            PORT="4855",
            DISCOVERY_URL="opc.tcp://station:4855/AdaptiveEnergySystem/GasPowerStation",
            LOG_LEVEL="DEBUG",
            MAX_POWER_KW="750.5",
            MAX_TURNING_RATE_PERCENT="95",
        )
        self.assertEqual(config.host, "0.0.0.0")
        self.assertEqual(config.port, 4855)
        self.assertEqual(config.log_level, "DEBUG")
        self.assertEqual(config.max_power_kw, 750.5)
        self.assertEqual(config.max_turning_rate_percent, 95.0)
        self.assertEqual(
            config.endpoint_url(),
            "opc.tcp://station:4855/AdaptiveEnergySystem/GasPowerStation",
        )
        # LDS_URL keeps its shared name and falls back to the default LDS.
        self.assertEqual(
            config.lds_url, "opc.tcp://127.0.0.1:4845/AdaptiveEnergySystem/Discovery"
        )

    def test_invalid_settings_are_rejected(self) -> None:
        with self.assertRaises(ConfigurationError):
            self.read(PORT="70000")
        with self.assertRaises(ConfigurationError):
            self.read(LOG_LEVEL="CHATTY")
        with self.assertRaises(ConfigurationError):
            self.read(MAX_POWER_KW="-1")
        with self.assertRaises(ConfigurationError):
            self.read(MIN_TURNING_RATE_PERCENT="95")
        with self.assertRaises(ConfigurationError):
            self.read(MAX_FILL_LEVEL_KWH="inf")


if __name__ == "__main__":
    unittest.main()
