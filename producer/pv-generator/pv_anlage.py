"""Fachmodell der PV-Anlage (Zustand, Formeln pro Tick und Steuerungsmethoden)."""

from __future__ import annotations

import math
from datetime import datetime, timezone

from profiles import hour_of_day, raw_solar_kw, sine_kw


class PVAnlage:
    """500-kWp-PV-Erzeuger inkl. Rampen, Forecast, Flexibilität und Kosten."""

    def __init__(self, profile: str = "summer", forecast_steps: int = 4) -> None:
        self.profile = profile
        self.forecast_steps = forecast_steps

        # Statische Anlagenparameter (Configuration)
        self.config: dict[str, float] = {
            "P_Min": 0.0,
            "P_Max": 500.0,
            "P_CutIn": 5.0,
            "UpRampRate": 50.0,
            "DownRampRate": 50.0,
            "FuelCost": 0.0,
            "MaintenanceCost": 0.01,
            "StartupCost": 0.5,
            "ShutdownCost": 0.5,
        }

        # Dynamischer Zustand
        self.current_power_kw: float = 0.0
        self.energy_delivered_kwh: float = 0.0
        self.total_cost: float = 0.0
        self.p_limit_kw: float = self.config["P_Max"]
        self.state: str = "OFF"
        self.fault: bool = False
        self.power_forecast: list[float] = [0.0] * forecast_steps
        self.available_flexibility: list[float] = [0.0, 0.0]
        self.simulation_time: datetime = datetime(1970, 1, 1, tzinfo=timezone.utc)
        self.tickgen_connected: bool = False
        self.tick_minutes: float = 15.0  # Länge des letzten Ticks (UR/DR gelten pro 15 Min)
        self._w_est: float = 1.0

    def _apply_cut_in(self, kw: float) -> float:
        clamped = max(0.0, min(self.config["P_Max"], kw))
        return 0.0 if clamped < self.config["P_CutIn"] else clamped

    def _ramp_rates(self) -> tuple[float, float]:
        """UR/DR auf die aktuelle Tick-Länge skaliert (Config gilt pro 15 Min)."""
        scale = self.tick_minutes / 15.0
        return self.config["UpRampRate"] * scale, self.config["DownRampRate"] * scale

    @property
    def expected_power_kw(self) -> float:
        """Erwartete Einspeiseleistung im nächsten Tick unter aktuellem Limit & Rampen."""
        if self.fault or not self.power_forecast:
            return 0.0
        ur, dr = self._ramp_rates()
        next_solar = self.power_forecast[0]
        p_ziel = min(next_solar, self.p_limit_kw)
        p_ramped = max(
            self.current_power_kw - dr,
            min(p_ziel, self.current_power_kw + ur),
        )
        return round(max(self.config["P_Min"], min(next_solar, p_ramped)), 2)

    def set_curtailment(self, p_limit_kw: float) -> None:
        """Speichert den Leistungsdeckel fürs nächste Tick-Intervall."""
        val = float(p_limit_kw)
        if not math.isfinite(val) or not (self.config["P_Min"] <= val <= self.config["P_Max"]):
            raise ValueError(f"P_Limit {val} liegt außerhalb von [0, {self.config['P_Max']}]")
        self.p_limit_kw = val

    def trigger_fault(self) -> None:
        self.fault = True
        self.state = "FAULT"
        self.current_power_kw = 0.0
        self.available_flexibility = [0.0, 0.0]

    def clear_fault(self) -> None:
        self.fault = False
        if self.state == "FAULT":
            self.state = "OFF"
            self.current_power_kw = 0.0
            self.available_flexibility = [0.0, 0.0]

    def on_tick(self, sim_time: datetime, tick_min: float = 15.0) -> None:
        """Berechnet einen Simulationsschritt (beliebige Dauer in Minuten, Standard: 15)."""
        if tick_min <= 0:
            raise ValueError("tick_min muss > 0 sein")
        self.simulation_time = sim_time
        self.tick_minutes = float(tick_min)
        dt_h = self.tick_minutes / 60.0
        h = hour_of_day(sim_time)
        p_prev = self.current_power_kw

        # 1. Verfügbare Solarleistung inkl. 5-kW-Einschaltschwelle
        p_solar = self._apply_cut_in(raw_solar_kw(sim_time, self.profile, self.config["P_Max"]))

        # 2. Persistenz-Forecast über k Ticks
        clear_ref = sine_kw(h, p_max=self.config["P_Max"], w=1.0)
        if self.profile != "sine" and clear_ref >= self.config["P_CutIn"]:
            self._w_est = max(0.0, min(1.0, p_solar / clear_ref))
        w = 1.0 if self.profile == "sine" else self._w_est
        self.power_forecast = [
            round(self._apply_cut_in(sine_kw(h + step * dt_h, self.config["P_Max"], w)), 2)
            for step in range(1, self.forecast_steps + 1)
        ]

        if self.fault:
            self.current_power_kw = 0.0
            self.state = "FAULT"
            self.available_flexibility = [0.0, 0.0]
            return

        # 3. Zielwert & Rampen-Schritt
        ur, dr = self._ramp_rates()
        p_ziel = min(p_solar, self.p_limit_kw)
        p_t = min(p_solar, max(p_prev - dr, min(p_ziel, p_prev + ur)))
        self.current_power_kw = max(self.config["P_Min"], p_t)

        # 4. Energie, Zustand, Kosten & Flexibilität
        delta_e = self.current_power_kw * dt_h
        self.energy_delivered_kwh += delta_e

        if self.current_power_kw <= 0.0:
            self.state = "OFF"
        elif self.p_limit_kw < p_solar - 1e-9:
            self.state = "CURTAILED"
        else:
            self.state = "MPPT"

        start_stop = 0.0
        if p_prev == 0.0 and self.current_power_kw > 0.0:
            start_stop = self.config["StartupCost"]
        elif p_prev > 0.0 and self.current_power_kw == 0.0:
            start_stop = self.config["ShutdownCost"]
        self.total_cost += self.config["MaintenanceCost"] * delta_e + start_stop

        flex_down = min(self.current_power_kw - self.config["P_Min"], dr)
        flex_up = min(max(0.0, self.power_forecast[0] - self.current_power_kw), ur)
        self.available_flexibility = [round(flex_down, 2), round(flex_up, 2)]
