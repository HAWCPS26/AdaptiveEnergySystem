from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from src.config import ConfigurationError, StreetlightsConfig

VALID_ENV = {
    "STREETLIGHTS_APPLICATION_URI": "urn:AdaptiveEnergySystem:StreetlightsTest",
    "STREETLIGHTS_HOST": "0.0.0.0",
    "STREETLIGHTS_PORT": "14843",
    "STREETLIGHTS_ENDPOINT_PATH": "/custom/streetlights",
    "STREETLIGHTS_DISCOVERY_URL": "opc.tcp://streetlights:14843/custom/streetlights",
    "STREETLIGHTS_CLIENT_URL": "opc.tcp://127.0.0.1:14843/custom/streetlights",
    "STREETLIGHTS_DEVICE_NAME": "Streetlights_02",
    "STREETLIGHTS_NAMESPACE_URI": "urn:AdaptiveEnergySystem",
    "LDS_URL": "opc.tcp://discovery:4845/AdaptiveEnergySystem/Discovery",
    "STREETLIGHTS_NOMINAL_POWER_KW": "-0.24",
    "STREETLIGHTS_INITIAL_SCALE": "0.5",
    "STREETLIGHTS_RECONNECT_SECONDS": "1.5",
    "STREETLIGHTS_LOG_LEVEL": "debug",
}


class StreetlightsConfigTest(unittest.TestCase):
    def test_reads_discovery_and_simulation_settings(self) -> None:
        with patch.dict(os.environ, VALID_ENV, clear=True):
            config = StreetlightsConfig.from_env()

        self.assertEqual(config.application_uri, VALID_ENV["STREETLIGHTS_APPLICATION_URI"])
        self.assertEqual(config.host, "0.0.0.0")
        self.assertEqual(config.port, 14843)
        self.assertEqual(config.device_name, "Streetlights_02")
        self.assertEqual(config.lds_url, VALID_ENV["LDS_URL"])
        self.assertEqual(
            config.endpoint_url(),
            VALID_ENV["STREETLIGHTS_DISCOVERY_URL"],
        )
        self.assertEqual(
            config.local_client_url,
            VALID_ENV["STREETLIGHTS_CLIENT_URL"],
        )
        self.assertEqual(config.nominal_power_kw, -0.24)
        self.assertEqual(config.initial_scale, 0.5)
        self.assertEqual(config.reconnect_seconds, 1.5)
        self.assertEqual(config.log_level, "DEBUG")

    def test_requires_every_environment_variable(self) -> None:
        for name in VALID_ENV:
            environment = {key: value for key, value in VALID_ENV.items() if key != name}
            with (
                self.subTest(name=name),
                patch.dict(os.environ, environment, clear=True),
                self.assertRaises(ConfigurationError) as context,
            ):
                StreetlightsConfig.from_env()
            self.assertIn(name, str(context.exception))

    def test_rejects_empty_environment_variable(self) -> None:
        for name in VALID_ENV:
            environment = {**VALID_ENV, name: "   "}
            with (
                self.subTest(name=name),
                patch.dict(os.environ, environment, clear=True),
                self.assertRaises(ConfigurationError) as context,
            ):
                StreetlightsConfig.from_env()
            self.assertIn(name, str(context.exception))

    def test_defaults_are_used_for_direct_construction(self) -> None:
        config = StreetlightsConfig()

        self.assertEqual(config.nominal_power_kw, -5717.0)
        self.assertEqual(config.log_level, "INFO")
        self.assertEqual(config.namespace_uri, "urn:AdaptiveEnergySystem")

    def test_log_level_is_canonicalized(self) -> None:
        config = StreetlightsConfig(log_level="warn")

        self.assertEqual(config.log_level, "WARNING")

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
            {"host": ""},
            {"port": -1},
            {"port": 65536},
            {"endpoint_path": "missing-slash"},
            {"device_name": ""},
            {"application_uri": ""},
            {"namespace_uri": ""},
            {"discovery_url": "https://streetlights:4846/endpoint"},
            {"client_url": "not-a-url"},
            {"lds_url": "not-a-url"},
            {"nominal_power_kw": 0.0},
            {"nominal_power_kw": 0.24},
            {"initial_scale": 1.5},
            {"reconnect_seconds": 0.0},
            {"log_level": "loud"},
        ):
            with self.subTest(values=values), self.assertRaises(ConfigurationError):
                StreetlightsConfig(**values)

    def test_rejects_invalid_environment_values(self) -> None:
        for name, value in (
            ("STREETLIGHTS_PORT", "invalid"),
            ("STREETLIGHTS_NOMINAL_POWER_KW", "invalid"),
            ("STREETLIGHTS_INITIAL_SCALE", "invalid"),
            ("STREETLIGHTS_RECONNECT_SECONDS", "invalid"),
            ("STREETLIGHTS_LOG_LEVEL", "loud"),
            ("STREETLIGHTS_DISCOVERY_URL", "https://streetlights:14843/endpoint"),
            ("STREETLIGHTS_CLIENT_URL", "not-a-url"),
            ("LDS_URL", "not-a-url"),
        ):
            environment = {**VALID_ENV, name: value}
            with (
                self.subTest(name=name),
                patch.dict(os.environ, environment, clear=True),
                self.assertRaises(ConfigurationError),
            ):
                StreetlightsConfig.from_env()


if __name__ == "__main__":
    unittest.main()
