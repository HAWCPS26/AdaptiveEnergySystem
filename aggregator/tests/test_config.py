"""Tests for aggregator environment configuration."""

import os
import unittest
from unittest.mock import patch

from power_aggregator import AggregatorConfig, ConfigurationError


class AggregatorConfigTests(unittest.TestCase):
    def test_reads_endpoint_settings(self) -> None:
        environment = {
            "AGGREGATOR_HOST": "0.0.0.0",
            "AGGREGATOR_PORT": "14844",
            "AGGREGATOR_ENDPOINT_PATH": "/custom/aggregate",
            "AGGREGATOR_DISCOVERY_URL": "opc.tcp://aggregator:4844/custom/aggregate",
            "LDS_URL": "opc.tcp://discovery:4845/AdaptiveEnergySystem/Discovery",
        }
        with patch.dict(os.environ, environment, clear=True):
            config = AggregatorConfig.from_env()

        self.assertEqual(config.host, "0.0.0.0")
        self.assertEqual(config.port, 14844)
        self.assertEqual(config.lds_url, environment["LDS_URL"])
        self.assertEqual(config.endpoint_url(), environment["AGGREGATOR_DISCOVERY_URL"])

    def test_validates_settings(self) -> None:
        for environment in (
            {"AGGREGATOR_PORT": "-1"},
            {"AGGREGATOR_PORT": "65536"},
            {"AGGREGATOR_PORT": "invalid"},
            {"AGGREGATOR_ENDPOINT_PATH": "missing-slash"},
        ):
            with (
                self.subTest(environment=environment),
                patch.dict(os.environ, environment, clear=True),
                self.assertRaises(ConfigurationError),
            ):
                AggregatorConfig.from_env()


if __name__ == "__main__":
    unittest.main()
