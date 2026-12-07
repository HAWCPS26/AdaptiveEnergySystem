"""Tests for backward-compatible environment configuration."""

import os
import unittest
from pathlib import Path
from unittest.mock import patch

from deferrable_load import ConfigurationError, LoadConfig


class ConfigurationTests(unittest.TestCase):
    def test_environment_compatibility(self) -> None:
        environment = {
            "DL_HOST": "0.0.0.0",
            "DL_PORT": "14842",
            "DL_ENDPOINT_PATH": "/custom/load",
            "DL_DISCOVERY_URL": (
                "opc.tcp://dl:4842/AdaptiveEnergySystem/DeferrableLoad"
            ),
            "DL_PKI_DIR": "/tmp/load-pki",
            "DL_CLIENT_PKI_DIR": "/tmp/load-client-pki",
            "TICKGEN_URL": "opc.tcp://tickgen:4840/custom/tickgen",
            "LDS_URL": "opc.tcp://discovery:4845/AdaptiveEnergySystem/Discovery",
            "DL_APPLICATION_URI": "urn:AdaptiveEnergySystem:Washer1",
        }
        with patch.dict(os.environ, environment, clear=True):
            config = LoadConfig.from_env()
        self.assertEqual(config.host, "0.0.0.0")
        self.assertEqual(config.port, 14842)
        self.assertEqual(config.endpoint_path, "/custom/load")
        self.assertEqual(config.pki_dir, Path("/tmp/load-pki"))
        self.assertEqual(config.client_pki_dir, Path("/tmp/load-client-pki"))
        self.assertEqual(config.tickgen_url, environment["TICKGEN_URL"])
        self.assertEqual(config.lds_url, environment["LDS_URL"])
        self.assertEqual(config.application_uri, environment["DL_APPLICATION_URI"])
        self.assertEqual(config.endpoint_url(), environment["DL_DISCOVERY_URL"])

    def test_rejects_invalid_environment_values(self) -> None:
        for environment in (
            {"DL_PORT": "not-a-port"},
            {"DL_PORT": "65536"},
            {"DL_PORT": "-1"},
            {"DL_ENDPOINT_PATH": "missing-slash"},
        ):
            with (
                self.subTest(environment=environment),
                patch.dict(os.environ, environment, clear=True),
                self.assertRaises(ConfigurationError),
            ):
                LoadConfig.from_env()


if __name__ == "__main__":
    unittest.main()
