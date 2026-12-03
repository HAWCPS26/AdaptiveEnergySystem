"""Streamlit web dashboard acting as an OPC UA client for the TCL heating unit."""

import asyncio
from datetime import datetime
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from asyncua import ua
from asyncua.client.client import Client
import pandas as pd
from pydantic import BaseModel, Field
import streamlit as st

_log = logging.getLogger(__name__)
EMS_LABELS: Dict[int, str] = {0: "NORMAL", 1: "CURTAIL", 2: "BOOST"}


class DashboardConfig(BaseModel):
    """Validated connection parameters for the Streamlit OPC UA client."""

    endpoint_url: str = Field(default="opc.tcp://tcl-heater:4840/smartgrid/tcl/")  # OPC UA server URL
    namespace_uri: str = Field(default="http://smartgrid.org/opcua/tcl/")         # Custom namespace URI
    device_name: str = Field(default="TCLHeatingUnit_01", min_length=1)             # Target device node name
    timeout_seconds: float = Field(default=3.0, gt=0.0)                           # Client RPC timeout (s)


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
        Connect to the OPC UA server and read all TCL device variables.

        Params:
            None
        Returns:
            Dictionary mapping variable names to current values
        Raises:
            RuntimeError: If connection or node read fails
        """
        async with Client(url=self._config.endpoint_url, timeout=self._config.timeout_seconds) as client:
            ns_idx: int = await client.get_namespace_index(self._config.namespace_uri)
            device_node = await self._resolve_device_node(client, ns_idx)
            var_names: List[str] = [
                "NominalPower", "IsActive", "CurrentPower", "CurrentTemp",
                "SafetyMinTemp", "SafetyMaxTemp", "EMSMode", "EMSTimer",
                "EnergyTick", "TotalEnergy", "SetpointTemp", "Deadband",
            ]
            telemetry: Dict[str, Any] = {"timestamp": datetime.now().strftime("%H:%M:%S")}
            for name in var_names:
                node = await device_node.get_child(f"{ns_idx}:{name}")
                telemetry[name] = await node.read_value()
            return telemetry

    async def write_thermostat_settings(self, setpoint_c: float, deadband_c: float) -> None:
        """
        Write updated SetpointTemp and Deadband values to writable OPC UA nodes.

        Params:
            setpoint_c: Desired target temperature in degrees Celsius
            deadband_c: Desired hysteresis deadband in degrees Celsius
        Returns:
            None
        Raises:
            ValueError: If parameters are non-numeric or non-positive deadband
        """
        if deadband_c <= 0.0:
            raise ValueError("Deadband must be strictly positive.")

        async with Client(url=self._config.endpoint_url, timeout=self._config.timeout_seconds) as client:
            ns_idx: int = await client.get_namespace_index(self._config.namespace_uri)
            device_node = await self._resolve_device_node(client, ns_idx)
            sp_node = await device_node.get_child(f"{ns_idx}:SetpointTemp")
            db_node = await device_node.get_child(f"{ns_idx}:Deadband")
            await sp_node.write_value(ua.Variant(float(setpoint_c), ua.VariantType.Double))
            await db_node.write_value(ua.Variant(float(deadband_c), ua.VariantType.Double))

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
            device_node = await self._resolve_device_node(client, ns_idx)
            result = await device_node.call_method(
                f"{ns_idx}:SetEMSMode",
                ua.Variant(int(mode), ua.VariantType.Int32),
                ua.Variant(int(duration_seconds), ua.VariantType.UInt32),
            )
            return bool(result)

    async def invoke_step(self, dt_seconds: float) -> Tuple[float, float]:
        """
        Call the OPC UA Step method to advance the simulation by dt_seconds.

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
            device_node = await self._resolve_device_node(client, ns_idx)
            power_kw, energy_kwh = await device_node.call_method(
                f"{ns_idx}:Step",
                ua.Variant(float(dt_seconds), ua.VariantType.Double),
            )
            return float(power_kw), float(energy_kwh)

    # ------------------ Helper Functions ------------------

    async def _resolve_device_node(self, client: Client, ns_idx: int) -> Any:
        """
        Locate the TCL device object node beneath the OPC UA Objects folder.

        Params:
            client: Connected asyncua Client instance
            ns_idx: Registered custom namespace index
        Returns:
            OPC UA Node representing the TCL device
        Raises:
            None
        """
        objects_node = client.get_objects_node()
        return await objects_node.get_child(f"{ns_idx}:{self._config.device_name}")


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

    config = DashboardConfig(
        endpoint_url=os.getenv("OPCUA_ENDPOINT", "opc.tcp://tcl-heater:4840/smartgrid/tcl/"),
        device_name=os.getenv("DEVICE_NAME", "TCLHeatingUnit_01"),
    )
    opc_client = TCLOpcUaClient(config)

    # Sidebar controls for OPC UA writes, RPC methods, and polling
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
        duration_sec: int = st.number_input("EMS Duration (s)", min_value=0, max_value=7200, value=300, step=60)
        if st.button("Send SetEMSMode RPC"):
            try:
                accepted: bool = asyncio.run(opc_client.invoke_set_ems_mode(selected_mode, int(duration_sec)))
                if accepted:
                    st.success(f"Accepted: {EMS_LABELS[selected_mode]}")
                else:
                    st.warning("Rejected by device safety logic.")
            except Exception as exc:
                st.error(f"RPC failed: {exc}")

        st.divider()
        step_dt: float = st.number_input("Manual Step dt (s)", min_value=1.0, max_value=3600.0, value=60.0, step=10.0)
        if st.button("Trigger Step RPC"):
            try:
                pwr, eng = asyncio.run(opc_client.invoke_step(step_dt))
                st.info(f"Step result: {pwr:.2f} kW, {eng:.4f} kWh")
            except Exception as exc:
                st.error(f"Step RPC failed: {exc}")

    # Poll live OPC UA state with graceful error recovery if server is booting
    try:
        data: Dict[str, Any] = asyncio.run(opc_client.fetch_telemetry())
    except Exception as exc:
        st.warning(f"Waiting for OPC UA server at {config.endpoint_url} ({exc})")
        if auto_refresh:
            asyncio.run(asyncio.sleep(1.5))
            st.rerun()
        return

    st.session_state["history"].append(data)
    st.session_state["history"] = st.session_state["history"][-120:]
    df = pd.DataFrame(st.session_state["history"])

    # Display live KPI metrics
    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Zone Temp (°C)", f"{data['CurrentTemp']:.2f}", f"Target {data['SetpointTemp']:.1f}°C")
    col2.metric("Heater Relay", "ON" if data["IsActive"] else "OFF")
    col3.metric("Active Power (kW)", f"{data['CurrentPower']:.2f}")
    col4.metric("EMS Mode", EMS_LABELS.get(int(data["EMSMode"]), "UNKNOWN"), f"{data['EMSTimer']:.0f}s left")
    col5.metric("Total Energy (kWh)", f"{data['TotalEnergy']:.4f}")

    # Render live temperature and electrical power charts
    chart_left, chart_right = st.columns(2)
    with chart_left:
        st.subheader("Zone Temperature vs. Setpoint (°C)")
        st.line_chart(df.set_index("timestamp")[["CurrentTemp", "SetpointTemp", "SafetyMinTemp", "SafetyMaxTemp"]])
    with chart_right:
        st.subheader("Electrical Power Draw (kW)")
        st.area_chart(df.set_index("timestamp")[["CurrentPower"]])

    if auto_refresh:
        asyncio.run(asyncio.sleep(1.5))
        st.rerun()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    render_dashboard()