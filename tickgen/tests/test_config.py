"""Tests for backward-compatible environment configuration."""

import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from tickgen import ConfigurationError, ServerConfig


class ConfigurationTests(unittest.TestCase):
    def test_environment_compatibility(self) -> None:
        environment = {
            "TICKGEN_HOST": "0.0.0.0",
            "TICKGEN_PORT": "14840",
            "TICKGEN_ENDPOINT_PATH": "/custom/tickgen",
            "TICKGEN_DISCOVERY_URL": (
                "opc.tcp://tickgen:4840/AdaptiveEnergySystem/TickGen"
            ),
            "TICKGEN_PKI_DIR": "/tmp/tickgen-pki",
            "TICKGEN_START_TICKS": "96",
            "TICKGEN_TICK_INTERVAL_SECONDS": "0.25",
            "TICKGEN_START_DELAY_SECONDS": "2.5",
            "TICKGEN_START_TIME": "2026-01-01T08:00:00Z",
            "LDS_URL": "opc.tcp://discovery:4845/AdaptiveEnergySystem/Discovery",
        }
        with patch.dict(os.environ, environment, clear=True):
            config = ServerConfig.from_env()
        self.assertEqual(config.host, "0.0.0.0")
        self.assertEqual(config.port, 14840)
        self.assertEqual(config.tick_interval, 0.25)
        self.assertEqual(config.start_delay, 2.5)
        self.assertEqual(config.start_ticks, 96)
        self.assertEqual(
            config.start_time,
            datetime(2026, 1, 1, 8, tzinfo=timezone.utc),
        )
        self.assertEqual(config.endpoint_url(), environment["TICKGEN_DISCOVERY_URL"])
        self.assertEqual(config.lds_url, environment["LDS_URL"])

    def test_rejects_invalid_environment_values(self) -> None:
        invalid_environments = (
            {"TICKGEN_PORT": "65536"},
            {"TICKGEN_TICK_INTERVAL_SECONDS": "0"},
            {"TICKGEN_TICK_INTERVAL_SECONDS": "nan"},
            {"TICKGEN_START_DELAY_SECONDS": "-1"},
            {"TICKGEN_START_TIME": "not-a-date"},
            {"TICKGEN_START_TIME": "2026-01-01T08:00:00"},
            {"TICKGEN_ENDPOINT_PATH": "missing-slash"},
        )
        for environment in invalid_environments:
            with (
                self.subTest(environment=environment),
                patch.dict(os.environ, environment, clear=True),
                self.assertRaises(ConfigurationError),
            ):
                ServerConfig.from_env()


if __name__ == "__main__":
    unittest.main()
