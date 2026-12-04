"""Streamlit web dashboard acting as an OPC UA client for the TCL heating unit."""

import asyncio
from datetime import datetime
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from asyncua import ua
from asyncua.client.client import Client
from asyncua.common.node import Node
import pandas as pd
from pydantic import BaseModel, Field
import streamlit as st

_log = logging.getLogger(__name__)
EMS_LABELS: Dict[int, str] = {0: "NORMAL", 1: "CURTAIL", 2: "BOOST"}
TICKGEN_NAMESPACE_URI: str = "urn:AdaptiveEnergySystem"


class DashboardConfig(BaseModel):
    """Validated connection parameters for the Streamlit OPC UA client."""

    endpoint_url: str = Field(default="opc.tcp://tcl:4841/smartgrid/tcl/")         # TCL OPC UA server URL
    namespace_uri: str = Field(default="http://smartgrid.org/opcua/tcl/")        # TCL custom namespace URI
    device_name: str = Field(default="TCLHeatingUnit_01", min_length=1)            # Target device node name
    tickgen_endpoint_url: str = Field(
        default="opc.tcp://tickgen:4840/AdaptiveEnergySystem/TickGen"
    )                                                                            # Optional TickGen server URL
    timeout_seconds: float = Field(default=3.0, gt=0.0)                          # Client RPC timeout (s)


class TCLOpcUaClient:
    """Async OPC UA client wrapper for reading telemetry and invoking device commands."""

    def __init__(self, config: DashboardConfig) -> None:
        """
        Initialize the OPC UA client wrapper with validated connection settings.

        Params:
            config: Validated DashboardConfig instance
        Returns:
            None
        Raises:
            ValueError: If config is invalid
        """
        if config is None or not isinstance(config, DashboardConfig):
            _log.error("TCLOpcUaClient requires a valid DashboardConfig instance.")
            raise ValueError("config must be a DashboardConfig instance.")
        self._config: DashboardConfig = config.model_copy(deep=True)  # Connection configuration

    # ------------------ Public Functions ------------------

    async def fetch_telemetry(self) -> Dict[str, Any]:
        """
        Connect to the TCL OPC UA server and read device and SimulationControl variables.

        Params:
            None
        Returns:
            Dictionary mapping variable names to current values
        Raises:
            RuntimeError: If connection or node read fails
        """
        async with Client(url=self._config.endpoint_url, timeout=self._config.timeout_seconds) as client:
            ns_idx: int = await client.get_namespace_index(self._config.namespace_uri)
            device_node: Node = await self._resolve_object_node(client, ns_idx, self._config.device_name)
            sim_ctrl_node: Node = await self._resolve_object_node(client, ns_idx, "SimulationControl")

            device_vars: List[str] = [
                "NominalPower", "IsActive", "CurrentPower", "CurrentTemp",
                "SafetyMinTemp", "SafetyMaxTemp", "EMSMode", "EMSTimer",
                "EnergyTick", "TotalEnergy", "SetpointTemp", "Deadband",
            ]
            telemetry: Dict[str, Any] = {"timestamp": datetime.now().strftime("%H:%M:%S")}
            for name in device_vars:
                node: Node = await device_node.get_child(f"{ns_idx}:{name}")
                telemetry[name] = await node.read_value()

            sim_vars: List[str] = ["SimDtSeconds", "LastProcessedTick", "LastSimulationTime"]
            for name in sim_vars:
                node = await sim_ctrl_node.get_child(f"{ns_idx}:{name}")
                telemetry[name] = await node.read_value()

            return telemetry

    async def fetch_tickgen_status(self) -> Optional[Dict[str, Any]]:
        """
        Query the external TickGen OPC UA server for generator status if reachable.

        Params:
            None
        Returns:
            Dictionary of TickGen state values, or None if TickGen is unreachable
        Raises:
            None
        """
        node_map: Dict[str, str] = {
            "CurrentTick": "TickGenerator.CurrentTick",
            "SimulationTime": "TickGenerator.SimulationTime",
            "Running": "TickGenerator.Running",
            "RemainingTicks": "TickGenerator.RemainingTicks",
            "TickIntervalSeconds": "TickGenerator.TickIntervalSeconds",
            "SimulatedTickMinutes": "TickGenerator.SimulatedTickMinutes",
        }
        try:
            async with Client(url=self._config.tickgen_endpoint_url, timeout=1.5) as client:
                ns_idx: int = await client.get_namespace_index(TICKGEN_NAMESPACE_URI)
                ua_ns_idx: ua.Int16 = ua.Int16(ns_idx)
                status: Dict[str, Any] = {}
                for key, node_str in node_map.items():
                    node: Node = client.get_node(ua.NodeId(ua.String(node_str), ua_ns_idx))
                    status[key] = await node.read_value()
                return status
        except Exception as exc:
            _log.debug(f"TickGen direct status unavailable: {exc}")
            return None

    async def write_thermostat_settings(self, setpoint_c: float, deadband_c: float) -> None:
        """
        Write updated SetpointTemp and Deadband values to writable OPC UA device nodes.

        Params:
            setpoint_c: Desired target temperature in degrees Celsius
            deadband_c: Desired hysteresis deadband in degrees Celsius
        Returns:
            None
        Raises:
            ValueError: If deadband_c is not strictly positive
        """
        if deadband_c <= 0.0:
            raise ValueError("Deadband must be strictly positive.")

        async with Client(url=self._config.endpoint_url, timeout=self._config.timeout_seconds) as client:
            ns_idx: int = await client.get_namespace_index(self._config.namespace_uri)
            device_node: Node = await self._resolve_object_node(client, ns_idx, self._config.device_name)
            sp_node: Node = await device_node.get_child(f"{ns_idx}:SetpointTemp")
            db_node: Node = await device_node.get_child(f"{ns_idx}:Deadband")
            await sp_node.write_value(ua.Variant(float(setpoint_c), ua.VariantType.Double))
            await db_node.write_value(ua.Variant(float(deadband_c), ua.VariantType.Double))

    async def write_sim_dt(self, sim_dt_seconds: float) -> None:
        """
        Write a new simulation step duration to SimulationControl/SimDtSeconds.

        Params:
            sim_dt_seconds: Simulated time step per tick in seconds
        Returns:
            None
        Raises:
            ValueError: If sim_dt_seconds is not strictly positive
        """
        if sim_dt_seconds <= 0.0:
            raise ValueError("SimDtSeconds must be strictly positive.")

        async with Client(url=self._config.endpoint_url, timeout=self._config.timeout_seconds) as client:
            ns_idx: int = await client.get_namespace_index(self._config.namespace_uri)
            sim_ctrl_node: Node = await self._resolve_object_node(client, ns_idx, "SimulationControl")
            dt_node: Node = await sim_ctrl_node.get_child(f"{ns_idx}:SimDtSeconds")
            await dt_node.write_value(ua.Variant(float(sim_dt_seconds), ua.VariantType.Double))

    async def invoke_set_ems_mode(self, mode: int, duration_seconds: int) -> bool:
        """
        Call the OPC UA SetEMSMode method on the TCL device node.

        Params:
            mode: EMS mode integer (0=NORMAL, 1=CURTAIL, 2=BOOST)
            duration_seconds: Override duration in seconds
        Returns:
            True if accepted by the device, False otherwise
        Raises:
            ValueError: If duration_seconds is negative
        """
        if duration_seconds < 0:
            raise ValueError("duration_seconds must be non-negative.")

        async with Client(url=self._config.endpoint_url, timeout=self._config.timeout_seconds) as client:
            ns_idx: int = await client.get_namespace_index(self._config.namespace_uri)
            device_node: Node = await self._resolve_object_node(client, ns_idx, self._config.device_name)
            result = await device_node.call_method(
                f"{ns_idx}:SetEMSMode",
                ua.Variant(int(mode), ua.VariantType.Int32),
                ua.Variant(int(duration_seconds), ua.VariantType.UInt32),
            )
            return bool(result)

    async def invoke_step(self, dt_seconds: float) -> Tuple[float, float]:
        """
        Call the OPC UA Step method on the TCL device node to advance by dt_seconds.

        Params:
            dt_seconds: Simulation time step duration in seconds
        Returns:
            Tuple of (current_power_kw, energy_tick_kwh)
        Raises:
            ValueError: If dt_seconds is not strictly positive
        """
        if dt_seconds <= 0.0:
            raise ValueError("dt_seconds must be strictly positive.")

        async with Client(url=self._config.endpoint_url, timeout=self._config.timeout_seconds) as client:
            ns_idx: int = await client.get_namespace_index(self._config.namespace_uri)
            device_node: Node = await self._resolve_object_node(client, ns_idx, self._config.device_name)
            power_kw, energy_kwh = await device_node.call_method(
                f"{ns_idx}:Step",
                ua.Variant(float(dt_seconds), ua.VariantType.Double),
            )
            return float(power_kw), float(energy_kwh)

    async def invoke_reset_simulation(self, params: Dict[str, float]) -> bool:
        """
        Call SimulationControl/ResetSimulation with updated safety and thermal parameters.

        Params:
            params: Dictionary of reset float parameters
        Returns:
            True if accepted by the simulation, False otherwise
        Raises:
            None
        """
        async with Client(url=self._config.endpoint_url, timeout=self._config.timeout_seconds) as client:
            ns_idx: int = await client.get_namespace_index(self._config.namespace_uri)
            sim_ctrl_node: Node = await self._resolve_object_node(client, ns_idx, "SimulationControl")
            result = await sim_ctrl_node.call_method(
                f"{ns_idx}:ResetSimulation",
                ua.Variant(float(params["nominal_power_kw"]), ua.VariantType.Double),
                ua.Variant(float(params["safety_min_temp_c"]), ua.VariantType.Double),
                ua.Variant(float(params["safety_max_temp_c"]), ua.VariantType.Double),
                ua.Variant(float(params["initial_temp_c"]), ua.VariantType.Double),
                ua.Variant(float(params["ambient_temp_c"]), ua.VariantType.Double),
                ua.Variant(float(params["thermal_resistance_c_per_kw"]), ua.VariantType.Double),
                ua.Variant(float(params["thermal_capacitance_kwh_per_c"]), ua.VariantType.Double),
            )
            return bool(result)

    # ------------------ Helper Functions ------------------

    async def _resolve_object_node(self, client: Client, ns_idx: int, browse_name: str) -> Node:
        """
        Locate a named object node beneath the OPC UA Objects folder.

        Params:
            client: Connected asyncua Client instance
            ns_idx: Registered custom namespace index
            browse_name: Browse name of the target OPC UA object
        Returns:
            OPC UA Node representing the target object
        Raises:
            None
        """
        objects_node: Node = client.get_objects_node()
        return await objects_node.get_child(f"{ns_idx}:{browse_name}")


def _render_sidebar(opc_client: TCLOpcUaClient) -> bool:
    """
    Render sidebar controls for thermostat settings, EMS overrides, step duration, and reset.

    Params:
        opc_client: Configured TCLOpcUaClient instance
    Returns:
        Boolean indicating whether auto-refresh polling is enabled
    Raises:
        None
    """
    with st.sidebar:
        st.header("OPC UA Controls")
        auto_refresh: bool = st.checkbox("Auto-refresh (1.5s)", value=True)
        new_sp: float = st.number_input("SetpointTemp (°C)", min_value=5.0, max_value=35.0, value=21.0, step=0.5)
        new_db: float = st.number_input("Deadband (°C)", min_value=0.1, max_value=5.0, value=1.0, step=0.1)
        if st.button("Write Thermostat Settings"):
            try:
                asyncio.run(opc_client.write_thermostat_settings(new_sp, new_db))
                st.success("Updated SetpointTemp and Deadband.")
            except Exception as exc:
                st.error(f"Write failed: {exc}")

        st.divider()
        selected_mode: int = st.selectbox("EMS Mode", options=[0, 1, 2], format_func=lambda m: EMS_LABELS[m])
        duration_sec: int = st.number_input("EMS Duration (s)", min_value=0, max_value=7200, value=900, step=300)
        if st.button("Send SetEMSMode RPC"):
            try:
                accepted: bool = asyncio.run(opc_client.invoke_set_ems_mode(selected_mode, int(duration_sec)))
                st.success(f"Accepted: {EMS_LABELS[selected_mode]}") if accepted else st.warning("Rejected by safety logic.")
            except Exception as exc:
                st.error(f"RPC failed: {exc}")

        st.divider()
        step_dt: float = st.number_input("Step Duration (s)", min_value=1.0, max_value=3600.0, value=900.0, step=60.0)
        if st.button("Update SimDtSeconds"):
            try:
                asyncio.run(opc_client.write_sim_dt(step_dt))
                st.success(f"Updated SimDtSeconds to {step_dt:.1f}s.")
            except Exception as exc:
                st.error(f"Update failed: {exc}")

        if st.button("Trigger Single Step RPC"):
            try:
                pwr, eng = asyncio.run(opc_client.invoke_step(step_dt))
                st.info(f"Step: {pwr:.2f} kW, {eng:.4f} kWh")
            except Exception as exc:
                st.error(f"Step RPC failed: {exc}")

        st.divider()
        st.subheader("Reset & Environment")
        reset_params: Dict[str, float] = {
            "nominal_power_kw": st.number_input("NominalPower (kW)", min_value=0.1, max_value=50.0, value=2.0, step=0.5),
            "safety_min_temp_c": st.number_input("SafetyMinTemp (°C)", min_value=-10.0, max_value=30.0, value=18.0, step=0.5),
            "safety_max_temp_c": st.number_input("SafetyMaxTemp (°C)", min_value=10.0, max_value=50.0, value=25.0, step=0.5),
            "initial_temp_c": st.number_input("InitialTemp (°C)", min_value=-10.0, max_value=45.0, value=20.0, step=0.5),
            "ambient_temp_c": st.number_input("AmbientTemp (°C)", min_value=-30.0, max_value=40.0, value=5.0, step=1.0),
            "thermal_resistance_c_per_kw": st.number_input("R_th (°C/kW)", min_value=0.1, max_value=100.0, value=10.0, step=1.0),
            "thermal_capacitance_kwh_per_c": st.number_input("C_th (kWh/°C)", min_value=0.05, max_value=50.0, value=1.5, step=0.1),
        }
        if st.button("Reset Simulation"):
            try:
                if asyncio.run(opc_client.invoke_reset_simulation(reset_params)):
                    st.session_state["history"] = []
                    st.session_state["tick_history"] = []
                    st.success("Simulation reset with new parameters.")
                else:
                    st.warning("Reset rejected: verify parameter bounds.")
            except Exception as exc:
                st.error(f"Reset RPC failed: {exc}")

    return auto_refresh


def _render_simulation_control_status(
    data: Dict[str, Any],
    tickgen_data: Optional[Dict[str, Any]],
) -> None:
    """
    Render the SimulationControl status panel showing TickGen synchronization and tick payload.

    Params:
        data: Telemetry dictionary read from the TCL OPC UA server
        tickgen_data: Optional status dictionary read directly from TickGen
    Returns:
        None
    Raises:
        None
    """
    st.subheader("Simulation Control & TickGen Reception Status")
    last_tick: int = int(data.get("LastProcessedTick", 0))
    sim_time_raw: str = str(data.get("LastSimulationTime", "")).strip()
    sim_dt_sec: float = float(data.get("SimDtSeconds", 0.0))

    if last_tick > 0:
        st.success(f"Receiving ticks from TickGen — TCL processed Tick #{last_tick}")
    else:
        st.info("Connected to SimulationControl — Waiting for TickGen to emit Tick #1 (LastProcessedTick = 0)")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Last Processed Tick", f"#{last_tick}" if last_tick > 0 else "0 (Idle)")
    c2.metric("Tick Simulation Time", sim_time_raw if sim_time_raw else "Awaiting Tick #1")
    c3.metric("Simulated Step (dt)", f"{sim_dt_sec:.0f} s", f"{sim_dt_sec / 60.0:.1f} min / tick")
    c4.metric("Last Tick Energy", f"{float(data['EnergyTick']):.4f} kWh")

    # Display upstream TickGen generator status when reachable on the shared network
    if tickgen_data is not None:
        tg_tick: int = int(tickgen_data.get("CurrentTick", 0))
        tg_running: bool = bool(tickgen_data.get("Running", False))
        tg_rem: int = int(tickgen_data.get("RemainingTicks", 0))
        tg_interval: float = float(tickgen_data.get("TickIntervalSeconds", 0.0))
        tg_sim_min: int = int(tickgen_data.get("SimulatedTickMinutes", 0))
        tg_sim_time: Any = tickgen_data.get("SimulationTime", "")
        state_label: str = "RUNNING" if tg_running else "STOPPED / IDLE"
        st.caption(
            f"TickGen Server ({state_label}) | CurrentTick: {tg_tick} | RemainingTicks: {tg_rem} | "
            f"Wall Interval: {tg_interval:.1f}s | SimulatedTickMinutes: {tg_sim_min} min | "
            f"Server SimulationTime: {tg_sim_time}"
        )


def _update_and_render_tick_log(data: Dict[str, Any]) -> None:
    """
    Record each newly received TickGen tick and display a structured log table.

    Params:
        data: Telemetry dictionary read from the TCL OPC UA server
    Returns:
        None
    Raises:
        None
    """
    last_tick: int = int(data.get("LastProcessedTick", 0))
    if last_tick == 0:
        st.session_state["tick_history"] = []
        return

    tick_history: List[Dict[str, Any]] = st.session_state["tick_history"]
    recorded_ticks = {row["Tick #"] for row in tick_history}
    if last_tick not in recorded_ticks:
        tick_history.append(
            {
                "Tick #": last_tick,
                "Simulation Time": str(data.get("LastSimulationTime", "")) or "-",
                "Received At": data["timestamp"],
                "dt (s)": float(data["SimDtSeconds"]),
                "Zone Temp (°C)": round(float(data["CurrentTemp"]), 2),
                "Heater": "ON" if data["IsActive"] else "OFF",
                "Power (kW)": round(float(data["CurrentPower"]), 2),
                "Tick Energy (kWh)": round(float(data["EnergyTick"]), 4),
                "EMS Mode": EMS_LABELS.get(int(data["EMSMode"]), "UNKNOWN"),
            }
        )
        st.session_state["tick_history"] = tick_history[-50:]

    with st.expander("Received TickGen Messages & TCL Step Responses", expanded=True):
        if st.session_state["tick_history"]:
            tick_df = pd.DataFrame(st.session_state["tick_history"]).iloc[::-1]
            st.dataframe(tick_df, use_container_width=True, hide_index=True)
        else:
            st.caption("No ticks recorded yet.")


def _render_telemetry_and_charts(data: Dict[str, Any]) -> None:
    """
    Render live TCL KPI metrics and vertically stacked temperature and power charts.

    Params:
        data: Telemetry dictionary read from the TCL OPC UA server
    Returns:
        None
    Raises:
        None
    """
    st.divider()
    st.subheader("TCL Device Telemetry")
    df = pd.DataFrame(st.session_state["history"])

    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Zone Temp (°C)", f"{data['CurrentTemp']:.2f}", f"Target {data['SetpointTemp']:.1f}°C")
    col2.metric("Heater Relay", "ON" if data["IsActive"] else "OFF", f"dt={data['SimDtSeconds']:.0f}s")
    col3.metric("Active Power (kW)", f"{data['CurrentPower']:.2f}", f"Nom {data['NominalPower']:.1f}kW")
    col4.metric("EMS Mode", EMS_LABELS.get(int(data["EMSMode"]), "UNKNOWN"), f"{data['EMSTimer']:.0f}s left")
    col5.metric("Total Energy (kWh)", f"{data['TotalEnergy']:.4f}")

    st.subheader("Zone Temperature vs. Setpoint (°C)")
    st.line_chart(df.set_index("timestamp")[["CurrentTemp", "SetpointTemp", "SafetyMinTemp", "SafetyMaxTemp"]])

    st.subheader("Electrical Power Draw (kW)")
    st.area_chart(df.set_index("timestamp")[["CurrentPower"]])


def render_dashboard() -> None:
    """
    Render the Streamlit user interface for monitoring and controlling the TCL digital twin.

    Params:
        None
    Returns:
        None
    Raises:
        None
    """
    st.set_page_config(page_title="Smart Grid TCL Digital Twin", layout="wide")
    st.title("Smart Grid TCL Heating Unit — OPC UA Monitor")

    if "history" not in st.session_state:
        st.session_state["history"] = []
    if "tick_history" not in st.session_state:
        st.session_state["tick_history"] = []

    config = DashboardConfig(
        endpoint_url=os.getenv("OPCUA_ENDPOINT", "opc.tcp://tcl:4841/smartgrid/tcl/"),
        device_name=os.getenv("DEVICE_NAME", "TCLHeatingUnit_01"),
        tickgen_endpoint_url=os.getenv(
            "TICKGEN_ENDPOINT",
            "opc.tcp://tickgen:4840/AdaptiveEnergySystem/TickGen",
        ),
    )
    opc_client = TCLOpcUaClient(config)
    auto_refresh: bool = _render_sidebar(opc_client)

    # Poll live OPC UA state with graceful recovery if server is booting
    try:
        data: Dict[str, Any] = asyncio.run(opc_client.fetch_telemetry())
    except Exception as exc:
        st.warning(f"Waiting for OPC UA server at {config.endpoint_url} ({exc})")
        if auto_refresh:
            asyncio.run(asyncio.sleep(1.5))
            st.rerun()
        return

    tickgen_data: Optional[Dict[str, Any]] = asyncio.run(opc_client.fetch_tickgen_status())

    st.session_state["history"].append(data)
    st.session_state["history"] = st.session_state["history"][-120:]

    _render_simulation_control_status(data, tickgen_data)
    _update_and_render_tick_log(data)
    _render_telemetry_and_charts(data)

    if auto_refresh:
        asyncio.run(asyncio.sleep(1.5))
        st.rerun()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    render_dashboard()
