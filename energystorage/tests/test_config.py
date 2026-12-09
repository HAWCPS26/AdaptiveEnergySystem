"""Configuration tests for EnergyStorage."""

import os
import unittest
from unittest.mock import patch

from energystorage import ConfigurationError, ServerConfig


class ServerConfigTests(unittest.TestCase):
    def test_defaults_match_energy_storage_endpoint(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            config = ServerConfig.from_env()
        self.assertEqual(config.port, 4848)
        self.assertEqual(
            config.meta_server_url,
            "opc.tcp://127.0.0.1:4850/AdaptiveEnergySystem/MetaServer",
        )
        self.assertEqual(
            config.tickgen_url,
            "opc.tcp://127.0.0.1:4840/AdaptiveEnergySystem/TickGen",
        )
        self.assertEqual(
            config.endpoint_url(),
            "opc.tcp://127.0.0.1:4848/AdaptiveEnergySystem/EnergyStorage",
        )

    def test_environment_can_override_endpoint(self) -> None:
        with patch.dict(
            os.environ,
            {
                "ENERGY_STORAGE_HOST": "0.0.0.0",
                "ENERGY_STORAGE_PORT": "14848",
                "ENERGY_STORAGE_DISCOVERY_URL": (
                    "opc.tcp://storage:14848/AdaptiveEnergySystem/EnergyStorage"
                ),
                "META_SERVER_URL": "opc.tcp://meta:4850/AdaptiveEnergySystem/MetaServer",
                "TICKGEN_URL": "opc.tcp://tickgen:4840/AdaptiveEnergySystem/TickGen",
            },
            clear=True,
        ):
            config = ServerConfig.from_env()
        self.assertEqual(config.host, "0.0.0.0")
        self.assertEqual(config.port, 14848)
        self.assertEqual(
            config.meta_server_url,
            "opc.tcp://meta:4850/AdaptiveEnergySystem/MetaServer",
        )
        self.assertEqual(
            config.tickgen_url,
            "opc.tcp://tickgen:4840/AdaptiveEnergySystem/TickGen",
        )
        self.assertEqual(
            config.endpoint_url(),
            "opc.tcp://storage:14848/AdaptiveEnergySystem/EnergyStorage",
        )

    def test_rejects_invalid_port_and_endpoint_path(self) -> None:
        with patch.dict(os.environ, {"ENERGY_STORAGE_PORT": "0"}, clear=True):
            with self.assertRaises(ConfigurationError):
                ServerConfig.from_env()
        with patch.dict(
            os.environ,
            {"ENERGY_STORAGE_ENDPOINT_PATH": "missing-leading-slash"},
            clear=True,
        ):
            with self.assertRaises(ConfigurationError):
                ServerConfig.from_env()


if __name__ == "__main__":
    unittest.main()