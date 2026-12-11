"""Streamlit web dashboard acting as an OPC UA client for the refactored TCL heating unit."""

from __future__ import annotations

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
DEVICE_VARIABLES: Tuple[str, ...] = (
    "NominalPower",
    "IsActive",
    "Power",
    "ExpectedPower",
    "Scale",
    "CurrentTemp",
    "SetpointTemp",
    "Deadband",
    "SafetyMinTemp",
    "SafetyMaxTemp",
    "EMSMode",
    "EMSModeName",
    "EMSTimer",
    "EnergyTickKwh",
    "TotalEnergyKwh",
    "SimulationTime",
    "TickGenConnected",
)


class DashboardConfig(BaseModel):
    """Validated connection parameters for the Streamlit OPC UA client."""

    endpoint_url: str = Field(
        default="opc.tcp://tcl:4841/AdaptiveEnergySystem/TCLHeatingUnit"
    )                                                                          # TCL OPC UA server URL
    namespace_uri: str = Field(default="urn:AdaptiveEnergySystem")             # Shared OPC UA namespace
    device_name: str = Field(default="TCLHeatingUnit", min_length=1)           # Target device browse name
    tickgen_endpoint_url: str = Field(
        default="opc.tcp://tickgen:4840/AdaptiveEnergySystem/TickGen"
    )                                                                          # TickGen OPC UA URL
    client_cert_path: Optional[str] = Field(default=None)                      # Optional client cert path
    client_key_path: Optional[str] = Field(default=None)                       # Optional client key path
    timeout_seconds: float = Field(default=3.0, gt=0.0)                        # Client RPC timeout (s)


class TCLOpcUaClient:
    """Async OPC UA client wrapper for reading telemetry and invoking TCL controls."""

    def __init__(self, config: DashboardConfig) -> None:
        """
        Initialize the OPC UA client wrapper with validated connection settings.

        Params:
            config: Validated DashboardConfig instance
        Returns:
            None
        Raises:
            ValueError: If config is None or has an invalid type
        """
        if config is None or not isinstance(config, DashboardConfig):
            _log.error("TCLOpcUaClient requires a valid DashboardConfig instance.")
            raise ValueError("config must be a DashboardConfig instance.")
        self._config: DashboardConfig = config.model_copy(deep=True)  # Immutable connection copy

    # ------------------ Public Functions ------------------

    async def fetch_telemetry(self) -> Dict[str, Any]:
        """
        Read device telemetry from TCLHeatingUnit and optional local SimulationControl.

        Params:
            None
        Returns:
            Dictionary mapping telemetry keys to current OPC UA values
        Raises:
            Exception: Propagates connection or device-read failures to the UI loop
        """
        async with self._build_client(self._config.endpoint_url) as client:
            ns_idx: int = await client.get_namespace_index(self._config.namespace_uri)
            device_node: Node = await self._resolve_object_node(
                client, ns_idx, self._config.device_name
            )

            telemetry: Dict[str, Any] = {
                "timestamp": datetime.now().strftime("%H:%M:%S"),
                "SimControlAvailable": False,
                "SimDtSeconds": None,
            }
            for name in DEVICE_VARIABLES:
                node: Node = await device_node.get_child(f"{ns_idx}:{name}")
                telemetry[name] = await node.read_value()

            # SimulationControl is strictly opt-in for local testing
            sim_dt = await self._read_optional_sim_dt(client, ns_idx)
            if sim_dt is not None:
                telemetry["SimControlAvailable"] = True
                telemetry["SimDtSeconds"] = sim_dt

            return telemetry

    async def fetch_tickgen_status(self) -> Optional[Dict[str, Any]]:
        """
        Query the TickGen OPC UA server for live clock status if reachable.

        Params:
            None
        Returns:
            Dictionary of TickGen state values, or None if unreachable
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
            async with self._build_client(
                self._config.tickgen_endpoint_url, timeout_override=1.5
            ) as client:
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

    async def write_device_settings(
        self,
        setpoint_c: float,
        deadband_c: float,
        scale: int,
    ) -> None:
        """
        Write SetpointTemp, Deadband, and Scale to writable TCLHeatingUnit nodes.

        Params:
            setpoint_c: Desired target temperature in degrees Celsius
            deadband_c: Desired hysteresis deadband width in degrees Celsius
            scale: Non-negative integer power scale multiplier
        Returns:
            None
        Raises:
            ValueError: If deadband_c is non-positive or scale is negative
        """
        if deadband_c <= 0.0:
            raise ValueError("Deadband must be strictly positive.")
        if scale < 0:
            raise ValueError("Scale must be non-negative.")

        async with self._build_client(self._config.endpoint_url) as client:
            ns_idx: int = await client.get_namespace_index(self._config.namespace_uri)
            device_node: Node = await self._resolve_object_node(
                client, ns_idx, self._config.device_name
            )
            sp_node: Node = await device_node.get_child(f"{ns_idx}:SetpointTemp")
            db_node: Node = await device_node.get_child(f"{ns_idx}:Deadband")
            scale_node: Node = await device_node.get_child(f"{ns_idx}:Scale")
            await sp_node.write_value(ua.Variant(float(setpoint_c), ua.VariantType.Double))
            await db_node.write_value(ua.Variant(float(deadband_c), ua.VariantType.Double))
            await scale_node.write_value(ua.Variant(int(scale), ua.VariantType.Int32))

    async def write_sim_dt(self, sim_dt_seconds: float) -> None:
        """
        Write a new step duration to local SimulationControl/SimDtSeconds.

        Params:
            sim_dt_seconds: Simulated step duration in seconds
        Returns:
            None
        Raises:
            ValueError: If sim_dt_seconds is not strictly positive
        """
        if sim_dt_seconds <= 0.0:
            raise ValueError("SimDtSeconds must be strictly positive.")

        async with self._build_client(self._config.endpoint_url) as client:
            ns_idx: int = await client.get_namespace_index(self._config.namespace_uri)
            sim_ctrl_node: Node = await self._resolve_object_node(
                client, ns_idx, "SimulationControl"
            )
            dt_node: Node = await sim_ctrl_node.get_child(f"{ns_idx}:SimDtSeconds")
            await dt_node.write_value(ua.Variant(float(sim_dt_seconds), ua.VariantType.Double))

    async def invoke_set_ems_mode(self, mode: int, duration_seconds: int) -> Tuple[bool, str]:
        """
        Invoke TCLHeatingUnit/SetEMSMode and interpret the returned OPC UA StatusCode.

        Params:
            mode: EMS mode integer (0=NORMAL, 1=CURTAIL, 2=BOOST)
            duration_seconds: Override duration in seconds
        Returns:
            Tuple of (accepted, detail_message)
        Raises:
            ValueError: If duration_seconds is negative
        """
        if duration_seconds < 0:
            raise ValueError("duration_seconds must be non-negative.")

        async with self._build_client(self._config.endpoint_url) as client:
            ns_idx: int = await client.get_namespace_index(self._config.namespace_uri)
            device_node: Node = await self._resolve_object_node(
                client, ns_idx, self._config.device_name
            )
            try:
                await device_node.call_method(
                    f"{ns_idx}:SetEMSMode",
                    ua.Variant(int(mode), ua.VariantType.Int32),
                    ua.Variant(int(duration_seconds), ua.VariantType.UInt32),
                )
                return True, f"Accepted: {EMS_LABELS.get(mode, str(mode))}"
            except ua.UaStatusCodeError as exc:
                return False, f"Rejected by server ({exc})"

    async def invoke_step(self, dt_seconds: float) -> Tuple[bool, str]:
        """
        Invoke local SimulationControl/Step to manually advance by dt_seconds.

        Params:
            dt_seconds: Simulated step duration in seconds
        Returns:
            Tuple of (succeeded, detail_message)
        Raises:
            ValueError: If dt_seconds is not strictly positive
        """
        if dt_seconds <= 0.0:
            raise ValueError("dt_seconds must be strictly positive.")

        async with self._build_client(self._config.endpoint_url) as client:
            ns_idx: int = await client.get_namespace_index(self._config.namespace_uri)
            sim_ctrl_node: Node = await self._resolve_object_node(
                client, ns_idx, "SimulationControl"
            )
            try:
                await sim_ctrl_node.call_method(
                    f"{ns_idx}:Step",
                    ua.Variant(float(dt_seconds), ua.VariantType.Double),
                )
                return True, f"Advanced local simulation by {dt_seconds:.1f}s."
            except ua.UaStatusCodeError as exc:
                return False, f"Step rejected ({exc})"

    async def invoke_reset_simulation(self, params: Dict[str, float]) -> Tuple[bool, str]:
        """
        Invoke local SimulationControl/ResetSimulation with updated parameters.

        Params:
            params: Dictionary of seven thermal and safety float parameters
        Returns:
            Tuple of (succeeded, detail_message)
        Raises:
            ValueError: If required keys are missing
        """
        required_keys = (
            "nominal_power_kw",
            "safety_min_temp_c",
            "safety_max_temp_c",
            "initial_temp_c",
            "ambient_temp_c",
            "thermal_resistance_c_per_kw",
            "thermal_capacitance_kwh_per_c",
        )
        missing = [key for key in required_keys if key not in params]
        if missing:
            raise ValueError(f"Missing reset parameters: {', '.join(missing)}")

        async with self._build_client(self._config.endpoint_url) as client:
            ns_idx: int = await client.get_namespace_index(self._config.namespace_uri)
            sim_ctrl_node: Node = await self._resolve_object_node(
                client, ns_idx, "SimulationControl"
            )
            try:
                await sim_ctrl_node.call_method(
                    f"{ns_idx}:ResetSimulation",
                    *(ua.Variant(float(params[key]), ua.VariantType.Double) for key in required_keys),
                )
                return True, "Simulation reset with updated parameters."
            except ua.UaStatusCodeError as exc:
                return False, f"Reset rejected ({exc})"

    # ------------------ Helper Functions ------------------

    def _build_client(
        self,
        url: str,
        timeout_override: Optional[float] = None,
    ) -> Client:
        """
        Construct a configured asyncua Client, optionally enabling PKI security.

        Params:
            url: Target OPC UA endpoint URL
            timeout_override: Optional timeout in seconds replacing default config timeout
        Returns:
            Configured asyncua Client instance
        Raises:
            None
        """
        timeout: float = timeout_override or self._config.timeout_seconds
        client = Client(url=url, timeout=timeout)
        if self._config.client_cert_path and self._config.client_key_path:
            client.set_security_string(
                f"Basic256Sha256,SignAndEncrypt,"
                f"{self._config.client_cert_path},{self._config.client_key_path}"
            )
        return client

    async def _resolve_object_node(
        self,
        client: Client,
        ns_idx: int,
        browse_name: str,
    ) -> Node:
        """
        Locate a named object node beneath the OPC UA Objects folder.

        Params:
            client: Connected asyncua Client instance
            ns_idx: Registered namespace index
            browse_name: Browse name of the target object node
        Returns:
            Resolved OPC UA Node
        Raises:
            Exception: If the target object does not exist in the address space
        """
        objects_node: Node = client.get_objects_node()
        return await objects_node.get_child(f"{ns_idx}:{browse_name}")

    async def _read_optional_sim_dt(
        self,
        client: Client,
        ns_idx: int,
    ) -> Optional[float]:
        """
        Read SimDtSeconds from SimulationControl if attached, returning None otherwise.

        Params:
            client: Connected asyncua Client instance
            ns_idx: Registered namespace index
        Returns:
            Float SimDtSeconds value when SimulationControl is enabled, else None
        Raises:
            None
        """
        try:
            sim_ctrl_node: Node = await self._resolve_object_node(
                client, ns_idx, "SimulationControl"
            )
            dt_node: Node = await sim_ctrl_node.get_child(f"{ns_idx}:SimDtSeconds")
            raw_val = await dt_node.read_value()
            return float(raw_val)
        except Exception:
            return None


def _render_sidebar(
    opc_client: TCLOpcUaClient,
    sim_control_available: bool,
) -> bool:
    """
    Render sidebar controls for thermostat settings, EMS overrides, and optional local testing.

    Params:
        opc_client: Configured TCLOpcUaClient instance
        sim_control_available: True when SimulationControl is exposed by the server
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
        new_scale: int = int(st.number_input("Scale", min_value=0, max_value=10000, value=1, step=1))
        if st.button("Write Device Settings"):
            try:
                asyncio.run(opc_client.write_device_settings(new_sp, new_db, new_scale))
                st.success("Updated SetpointTemp, Deadband, and Scale.")
            except Exception as exc:
                st.error(f"Write failed: {exc}")

        st.divider()
        selected_mode: int = st.selectbox("EMS Mode", options=[0, 1, 2], format_func=lambda m: EMS_LABELS[m])
        duration_sec: int = int(st.number_input("EMS Duration (s)", min_value=0, max_value=7200, value=900, step=300))
        if st.button("Send SetEMSMode RPC"):
            try:
                accepted, msg = asyncio.run(opc_client.invoke_set_ems_mode(selected_mode, duration_sec))
                st.success(msg) if accepted else st.warning(msg)
            except Exception as exc:
                st.error(f"RPC failed: {exc}")

        st.divider()
        st.subheader("Local SimulationControl")
        if not sim_control_available:
            st.caption("Disabled on server (set TCL_ENABLE_SIM_CONTROL=true for local testing).")
            return auto_refresh

        step_dt: float = st.number_input("Step Duration (s)", min_value=1.0, max_value=3600.0, value=900.0, step=60.0)
        if st.button("Update SimDtSeconds"):
            try:
                asyncio.run(opc_client.write_sim_dt(step_dt))
                st.success(f"Updated SimDtSeconds to {step_dt:.1f}s.")
            except Exception as exc:
                st.error(f"Update failed: {exc}")

        if st.button("Trigger Single Step RPC"):
            try:
                ok, msg = asyncio.run(opc_client.invoke_step(step_dt))
                st.info(msg) if ok else st.warning(msg)
            except Exception as exc:
                st.error(f"Step RPC failed: {exc}")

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
                ok, msg = asyncio.run(opc_client.invoke_reset_simulation(reset_params))
                if ok:
                    st.session_state["history"] = []
                    st.session_state["tick_history"] = []
                    st.success(msg)
                else:
                    st.warning(msg)
            except Exception as exc:
                st.error(f"Reset RPC failed: {exc}")

    return auto_refresh


def _format_sim_time(value: Any) -> str:
    """
    Format an OPC UA SimulationTime value as an ISO-8601 string.

    Params:
        value: Datetime or raw value read from SimulationTime
    Returns:
        Formatted ISO timestamp string
    Raises:
        None
    """
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value) if value is not None else ""


def _render_sync_status(
    data: Dict[str, Any],
    tickgen_data: Optional[Dict[str, Any]],
) -> None:
    """
    Render TickGen synchronization status and optional SimulationControl metadata.

    Params:
        data: Telemetry dictionary read from the TCL OPC UA server
        tickgen_data: Optional status dictionary read directly from TickGen
    Returns:
        None
    Raises:
        None
    """
    st.subheader("TickGen Synchronization & Control Status")
    connected: bool = bool(data.get("TickGenConnected", False))
    sim_time_str: str = _format_sim_time(data.get("SimulationTime"))
    sim_dt_sec: Optional[float] = data.get("SimDtSeconds")

    if connected:
        st.success("Connected to TickGen via shared discovery network.")
    else:
        st.warning("Disconnected from TickGen — waiting for discovery or TickGen startup.")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("TickGen Link", "Connected" if connected else "Disconnected")
    c2.metric("Simulation Time", sim_time_str if sim_time_str else "N/A")
    c3.metric("Last Tick Energy", f"{float(data['EnergyTickKwh']):.4f} kWh")
    c4.metric(
        "Local SimControl",
        f"Enabled ({sim_dt_sec:.0f}s)" if sim_dt_sec is not None else "Disabled (Prod)",
    )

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


def _update_and_render_tick_log(
    data: Dict[str, Any],
    tickgen_data: Optional[Dict[str, Any]],
) -> None:
    """
    Record each new simulation timestamp update and render a structured tick history table.

    Params:
        data: Telemetry dictionary read from the TCL OPC UA server
        tickgen_data: Optional status dictionary read directly from TickGen
    Returns:
        None
    Raises:
        None
    """
    sim_time_str: str = _format_sim_time(data.get("SimulationTime"))
    tick_history: List[Dict[str, Any]] = st.session_state["tick_history"]
    recorded_times = {row["Simulation Time"] for row in tick_history}

    if sim_time_str and sim_time_str not in recorded_times:
        tg_tick = tickgen_data.get("CurrentTick") if tickgen_data else None
        tick_history.append(
            {
                "TickGen #": int(tg_tick) if tg_tick is not None else "-",
                "Simulation Time": sim_time_str,
                "Received At": data["timestamp"],
                "Zone Temp (°C)": round(float(data["CurrentTemp"]), 2),
                "Heater": "ON" if data["IsActive"] else "OFF",
                "Power (kW)": round(float(data["Power"]), 3),
                "ExpectedPower (kW)": round(float(data["ExpectedPower"]), 3),
                "Scale": int(data["Scale"]),
                "Tick Energy (kWh)": round(float(data["EnergyTickKwh"]), 4),
                "EMS Mode": str(data.get("EMSModeName", EMS_LABELS.get(int(data["EMSMode"]), "UNKNOWN"))),
            }
        )
        st.session_state["tick_history"] = tick_history[-50:]

    with st.expander("Recorded TCL Simulation Updates", expanded=True):
        if st.session_state["tick_history"]:
            tick_df = pd.DataFrame(st.session_state["tick_history"]).iloc[::-1]
            st.dataframe(tick_df, use_container_width=True, hide_index=True)
        else:
            st.caption("No simulation updates recorded yet.")


def _render_telemetry_and_charts(data: Dict[str, Any]) -> None:
    """
    Render live TCL KPI metrics, signed Power vs. ExpectedPower, and temperature trends.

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

    col1, col2, col3, col4, col5, col6 = st.columns(6)
    col1.metric("Zone Temp (°C)", f"{data['CurrentTemp']:.2f}", f"Target {data['SetpointTemp']:.1f}°C")
    col2.metric("Heater Relay", "ON" if data["IsActive"] else "OFF", f"Scale x{int(data['Scale'])}")
    col3.metric("Signed Power (kW)", f"{data['Power']:.2f}", f"Nom {data['NominalPower']:.1f}kW")
    col4.metric("Expected Next (kW)", f"{data['ExpectedPower']:.2f}", "Next-tick forecast")
    col5.metric("EMS Mode", str(data["EMSModeName"]), f"{data['EMSTimer']:.0f}s left")
    col6.metric("Total Energy (kWh)", f"{data['TotalEnergyKwh']:.4f}")

    st.subheader("Zone Temperature vs. Setpoint (°C)")
    st.line_chart(
        df.set_index("timestamp")[["CurrentTemp", "SetpointTemp", "SafetyMinTemp", "SafetyMaxTemp"]]
    )

    st.subheader("Signed Electrical Power vs. Expected Next-Tick Power (kW)")
    st.line_chart(df.set_index("timestamp")[["Power", "ExpectedPower"]])


def render_dashboard() -> None:
    """
    Render the Streamlit interface for monitoring and controlling the refactored TCL service.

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
        endpoint_url=os.getenv(
            "TCL_ENDPOINT",
            os.getenv("OPCUA_ENDPOINT", "opc.tcp://tcl:4841/AdaptiveEnergySystem/TCLHeatingUnit"),
        ),
        namespace_uri=os.getenv("TCL_NAMESPACE_URI", "urn:AdaptiveEnergySystem"),
        device_name=os.getenv("TCL_DEVICE_NAME", "TCLHeatingUnit"),
        tickgen_endpoint_url=os.getenv(
            "TICKGEN_ENDPOINT",
            "opc.tcp://tickgen:4840/AdaptiveEnergySystem/TickGen",
        ),
        client_cert_path=os.getenv("TCL_CLIENT_CERT"),
        client_key_path=os.getenv("TCL_CLIENT_KEY"),
    )
    opc_client = TCLOpcUaClient(config)

    # Poll live OPC UA telemetry first so sidebar reflects optional SimulationControl presence
    data: Optional[Dict[str, Any]] = None
    fetch_error: Optional[Exception] = None
    try:
        data = asyncio.run(opc_client.fetch_telemetry())
    except Exception as exc:
        fetch_error = exc

    sim_control_available: bool = bool(data.get("SimControlAvailable", False)) if data else False
    auto_refresh: bool = _render_sidebar(opc_client, sim_control_available)

    if data is None:
        st.warning(f"Waiting for OPC UA server at {config.endpoint_url} ({fetch_error})")
        if auto_refresh:
            asyncio.run(asyncio.sleep(1.5))
            st.rerun()
        return

    tickgen_data: Optional[Dict[str, Any]] = asyncio.run(opc_client.fetch_tickgen_status())

    st.session_state["history"].append(data)
    st.session_state["history"] = st.session_state["history"][-120:]

    _render_sync_status(data, tickgen_data)
    _update_and_render_tick_log(data, tickgen_data)
    _render_telemetry_and_charts(data)

    if auto_refresh:
        asyncio.run(asyncio.sleep(1.5))
        st.rerun()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    render_dashboard()
