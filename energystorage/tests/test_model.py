"""Transport-independent energy-storage behavior tests."""

import math
import unittest

from energystorage import EnergyStorage, EnergyStorageType, TimedEnergyStorage
from energystorage.model import create_storage


class EnergyStorageModelTests(unittest.TestCase):
    def test_product_parameters_match_notebook(self) -> None:
        self.assertEqual(
            EnergyStorageType.Tesla_Megapack_2_XL.get_params()["capacity"],
            3916.0,
        )
        self.assertEqual(
            EnergyStorageType.Sungrow_PowerTitan_3.get_params()["max_charge"],
            1782.0,
        )
        self.assertEqual(
            EnergyStorageType.VW_ID_3.get_params()["target_time_hours"],
            6.0,
        )
        self.assertEqual(
            EnergyStorageType.Renault_5_E_Tech.get_params()["capacity"],
            55.0,
        )

    def test_charge_is_queued_until_tick_and_respects_power_rating_and_capacity(self) -> None:
        storage = EnergyStorage(EnergyStorageType.Tesla_Megapack_2_XL)
        storage.schedule_charge(980.0)
        self.assertEqual(storage.power, 0.0)
        self.assertEqual(storage.apply_tick(1.0), 0.0)
        storage.schedule_charge(979.0)
        self.assertEqual(storage.power, 979.0)
        self.assertEqual(storage.expected_power, 979.0)
        self.assertEqual(storage.energy_stored, 0.0)
        self.assertEqual(storage.apply_tick(5.0), storage.capacity)
        self.assertEqual(storage.energy_stored, storage.capacity)
        self.assertEqual(storage.state_of_charge, 100.0)
        self.assertEqual(storage.power, 0.0)
        self.assertEqual(storage.expected_power, 0.0)

    def test_multiple_charge_and_discharge_requests_are_additive_until_tick(self) -> None:
        storage = EnergyStorage(EnergyStorageType.Tesla_Megapack_2_XL)
        storage.schedule_charge(100.0)
        storage.schedule_charge(200.0)
        storage.schedule_discharge(50.0)
        self.assertEqual(storage.power, 250.0)
        self.assertEqual(storage.expected_power, 250.0)
        self.assertEqual(storage.apply_tick(1.0), 250.0)
        self.assertEqual(storage.energy_stored, 250.0)

        storage.schedule_discharge(100.0)
        storage.schedule_discharge(50.0)
        self.assertEqual(storage.power, -150.0)
        self.assertEqual(storage.apply_tick(1.0), 150.0)
        self.assertEqual(storage.energy_stored, 100.0)

    def test_additive_requests_do_not_exceed_rated_power(self) -> None:
        storage = EnergyStorage(EnergyStorageType.Tesla_Megapack_2_XL)
        storage.schedule_charge(700.0)
        storage.schedule_charge(500.0)
        self.assertEqual(storage.power, storage.max_charge)
        storage.schedule_charge(980.0)
        self.assertEqual(storage.power, storage.max_charge)
        storage.schedule_discharge(500.0)
        self.assertEqual(storage.power, 700.0)

    def test_discharge_never_drops_basic_storage_below_zero(self) -> None:
        storage = EnergyStorage(EnergyStorageType.Tesla_Megapack_2_XL)
        storage.schedule_charge(100.0)
        storage.apply_tick(1.0)
        storage.schedule_discharge(100.0)
        self.assertEqual(storage.power, -100.0)
        self.assertEqual(storage.expected_power, -100.0)
        self.assertEqual(storage.apply_tick(2.0), 100.0)
        self.assertEqual(storage.energy_stored, 0.0)

    def test_timed_storage_preserves_minimum_state_of_charge(self) -> None:
        storage = create_storage(EnergyStorageType.VW_ID_3)
        self.assertIsInstance(storage, TimedEnergyStorage)
        storage.schedule_discharge(11.0)
        self.assertEqual(storage.apply_tick(1.0), 0.0)
        self.assertEqual(storage.energy_stored, 0.0)
        storage.schedule_charge(11.0)
        storage.apply_tick(8.0)
        self.assertAlmostEqual(storage.energy_stored, 84.0)
        storage.schedule_discharge(11.0)
        self.assertAlmostEqual(storage.apply_tick(10.0), 67.2)
        self.assertAlmostEqual(storage.energy_stored, 16.8)
        storage.schedule_discharge(11.0)
        self.assertEqual(storage.apply_tick(1.0), 0.0)

    def test_rejects_negative_or_non_finite_inputs_without_mutating_state(self) -> None:
        storage = EnergyStorage(EnergyStorageType.Tesla_Megapack_2_XL)
        for power in (-1.0, math.inf, math.nan):
            with self.subTest(power=power):
                with self.assertRaises(ValueError):
                    storage.schedule_charge(power)
                self.assertEqual(storage.energy_stored, 0.0)
        storage.schedule_charge(10.0)
        for duration in (-1.0, math.inf, math.nan):
            with self.subTest(duration=duration):
                with self.assertRaises(ValueError):
                    storage.apply_tick(duration)
                self.assertEqual(storage.energy_stored, 0.0)
                self.assertEqual(storage.power, 10.0)


if __name__ == "__main__":
    unittest.main()