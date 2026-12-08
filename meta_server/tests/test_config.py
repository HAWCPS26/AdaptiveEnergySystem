"""Tests for MetaServer environment configuration."""

import os
import unittest
from unittest.mock import patch

from meta_server import ConfigurationError, ServerConfig


class ConfigurationTests(unittest.TestCase):
    def test_environment_configuration(self) -> None:
        environment = {
            "META_HOST": "0.0.0.0",
            "META_PORT": "14843",
            "META_ENDPOINT_PATH": "/custom/meta",
            "META_DISCOVERY_URL": (
                "opc.tcp://meta:4843/AdaptiveEnergySystem/MetaServer"
            ),
            "META_PKI_DIR": "/tmp/meta-pki",
        }
        with patch.dict(os.environ, environment, clear=True):
            config = ServerConfig.from_env()
        self.assertEqual(config.host, "0.0.0.0")
        self.assertEqual(config.port, 14843)
        self.assertEqual(config.endpoint_path, "/custom/meta")
        self.assertEqual(config.endpoint_url(), environment["META_DISCOVERY_URL"])

    def test_defaults_match_meta_server_endpoint(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            config = ServerConfig.from_env()
        self.assertEqual(config.port, 4843)
        self.assertEqual(
            config.endpoint_url(),
            "opc.tcp://127.0.0.1:4843/AdaptiveEnergySystem/MetaServer",
        )

    def test_rejects_invalid_environment_values(self) -> None:
        invalid_environments = (
            {"META_PORT": "65536"},
            {"META_ENDPOINT_PATH": "missing-slash"},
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