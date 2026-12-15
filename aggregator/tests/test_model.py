"""Unit tests for drift-free power aggregation."""

import unittest

from power_aggregator import PowerTotals


class PowerTotalsTests(unittest.TestCase):
    def test_sums_latest_values_and_supports_negative_power(self) -> None:
        totals = PowerTotals()
        totals.update("washer", 2.0, 4.0)
        totals.update("generator", -3.0, -2.0)
        totals.update("dryer", 1.5, 3.0)

        snapshot = totals.snapshot()
        self.assertEqual(snapshot.power, 0.5)
        self.assertEqual(snapshot.expected_power, 5.0)
        self.assertEqual(snapshot.connected_sources, 3)

        totals.update("washer", 1.0, 2.0)
        self.assertEqual(totals.snapshot().power, -0.5)
        self.assertEqual(totals.snapshot().expected_power, 3.0)

    def test_disconnected_sources_are_removed_from_the_total(self) -> None:
        totals = PowerTotals()
        totals.update("washer", 2.0, 4.0)
        totals.update("dryer", 1.0, 2.0)
        totals.remove("washer")
        totals.remove("missing")

        snapshot = totals.snapshot()
        self.assertEqual(snapshot.power, 1.0)
        self.assertEqual(snapshot.expected_power, 2.0)
        self.assertEqual(snapshot.connected_sources, 1)


if __name__ == "__main__":
    unittest.main()
