from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from src.config import ConfigurationError, StreetlightsConfig


class StreetlightsConfigTest(unittest.TestCase):
    def test_reads_discovery_and_simulation_settings(self) -> None:
        environment = {
            "STREETLIGHTS_HOST": "0.0.0.0",
            "STREETLIGHTS_PORT": "14843",
            "STREETLIGHTS_ENDPOINT_PATH": "/custom/streetlights",
            "STREETLIGHTS_DISCOVERY_URL": "opc.tcp://streetlights:14843/custom/streetlights",
            "STREETLIGHTS_APPLICATION_URI": "urn:AdaptiveEnergySystem:StreetlightsTest",
            "STREETLIGHTS_DEVICE_NAME": "Streetlights_02",
            "LDS_URL": "opc.tcp://discovery:4845/AdaptiveEnergySystem/Discovery",
            "STREETLIGHTS_NOMINAL_POWER_KW": "0.24",
            "STREETLIGHTS_INITIAL_SCALE": "0.5",
            "STREETLIGHTS_RECONNECT_SECONDS": "1.5",
        }
        with patch.dict(os.environ, environment, clear=True):
            config = StreetlightsConfig.from_env()

        self.assertEqual(config.host, "0.0.0.0")
        self.assertEqual(config.port, 14843)
        self.assertEqual(config.device_name, "Streetlights_02")
        self.assertEqual(config.lds_url, environment["LDS_URL"])
        self.assertEqual(config.endpoint_url(), environment["STREETLIGHTS_DISCOVERY_URL"])
        self.assertEqual(config.local_client_url, environment["STREETLIGHTS_DISCOVERY_URL"])
        self.assertEqual(config.nominal_power_kw, 0.24)
        self.assertEqual(config.initial_scale, 0.5)
        self.assertEqual(config.reconnect_seconds, 1.5)

    def test_nominal_power_defaults_to_configured_group_power(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            config = StreetlightsConfig.from_env()

        self.assertEqual(config.nominal_power_kw, 5717.0)

    def test_local_client_url_replaces_wildcard_bind_address(self) -> None:
        config = StreetlightsConfig(host="0.0.0.0", port=14843)

        self.assertEqual(
            config.local_client_url,
            "opc.tcp://127.0.0.1:14843/AdaptiveEnergySystem/Streetlights",
        )

    def test_client_url_override_wins(self) -> None:
        config = StreetlightsConfig(client_url="opc.tcp://127.0.0.1:9999/custom")

        self.assertEqual(config.local_client_url, "opc.tcp://127.0.0.1:9999/custom")
        self.assertTrue(config.endpoint_url().startswith("opc.tcp://127.0.0.1:4846/"))

    def test_validates_settings(self) -> None:
        for values in (
            {"port": -1},
            {"port": 65536},
            {"endpoint_path": "missing-slash"},
            {"device_name": ""},
            {"nominal_power_kw": 0.0},
            {"initial_scale": 1.5},
            {"reconnect_seconds": 0.0},
        ):
            with self.subTest(values=values), self.assertRaises(ConfigurationError):
                StreetlightsConfig(**values)

    def test_rejects_invalid_environment_numbers(self) -> None:
        for environment in (
            {"STREETLIGHTS_PORT": "invalid"},
            {"STREETLIGHTS_NOMINAL_POWER_KW": "invalid"},
        ):
            with (
                self.subTest(environment=environment),
                patch.dict(os.environ, environment, clear=True),
                self.assertRaises(ConfigurationError),
            ):
                StreetlightsConfig.from_env()


if __name__ == "__main__":
    unittest.main()
