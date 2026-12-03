"""Streamlit web dashboard acting as an OPC UA client for the TCL heating unit."""

import asyncio
from datetime import datetime
import logging
import os
from typing import Any, Dict, List, Tuple

from asyncua import ua
from asyncua.client.client import Client
from asyncua.common.node import Node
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
        Connect to the OPC UA server and read TCL device and SimulationControl variables.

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

            var_names: List[str] = [
                "NominalPower", "IsActive", "CurrentPower", "CurrentTemp",
                "SafetyMinTemp", "SafetyMaxTemp", "EMSMode", "EMSTimer",
                "EnergyTick", "TotalEnergy", "SetpointTemp", "Deadband",
            ]
            telemetry: Dict[str, Any] = {"timestamp": datetime.now().strftime("%H:%M:%S")}
            for name in var_names:
                node: Node = await device_node.get_child(f"{ns_idx}:{name}")
                telemetry[name] = await node.read_value()

            sim_dt_node: Node = await sim_ctrl_node.get_child(f"{ns_idx}:SimDtSeconds")
            telemetry["SimDtSeconds"] = await sim_dt_node.read_value()
            return telemetry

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
        Write a new automatic simulation step duration to SimulationControl/SimDtSeconds.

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
        duration_sec: int = st.number_input("EMS Duration (s)", min_value=0, max_value=7200, value=300, step=60)
        if st.button("Send SetEMSMode RPC"):
            try:
                accepted: bool = asyncio.run(opc_client.invoke_set_ems_mode(selected_mode, int(duration_sec)))
                st.success(f"Accepted: {EMS_LABELS[selected_mode]}") if accepted else st.warning("Rejected by safety logic.")
            except Exception as exc:
                st.error(f"RPC failed: {exc}")

        st.divider()
        auto_dt: float = st.number_input("Auto Step Duration (s)", min_value=1.0, max_value=3600.0, value=60.0, step=10.0)
        if st.button("Update Auto Step Duration"):
            try:
                asyncio.run(opc_client.write_sim_dt(auto_dt))
                st.success(f"Updated auto step to {auto_dt:.1f}s.")
            except Exception as exc:
                st.error(f"Update failed: {exc}")

        if st.button("Trigger Single Step RPC"):
            try:
                pwr, eng = asyncio.run(opc_client.invoke_step(auto_dt))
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
                    st.success("Simulation reset with new parameters.")
                else:
                    st.warning("Reset rejected: verify parameter bounds.")
            except Exception as exc:
                st.error(f"Reset RPC failed: {exc}")

    return auto_refresh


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

    st.session_state["history"].append(data)
    st.session_state["history"] = st.session_state["history"][-120:]
    df = pd.DataFrame(st.session_state["history"])

    # Display live KPI metrics
    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Zone Temp (°C)", f"{data['CurrentTemp']:.2f}", f"Target {data['SetpointTemp']:.1f}°C")
    col2.metric("Heater Relay", "ON" if data["IsActive"] else "OFF", f"dt={data['SimDtSeconds']:.0f}s")
    col3.metric("Active Power (kW)", f"{data['CurrentPower']:.2f}", f"Nom {data['NominalPower']:.1f}kW")
    col4.metric("EMS Mode", EMS_LABELS.get(int(data["EMSMode"]), "UNKNOWN"), f"{data['EMSTimer']:.0f}s left")
    col5.metric("Total Energy (kWh)", f"{data['TotalEnergy']:.4f}")

    # Render temperature and electrical power charts stacked vertically
    st.subheader("Zone Temperature vs. Setpoint (°C)")
    st.line_chart(df.set_index("timestamp")[["CurrentTemp", "SetpointTemp", "SafetyMinTemp", "SafetyMaxTemp"]])

    st.subheader("Electrical Power Draw (kW)")
    st.area_chart(df.set_index("timestamp")[["CurrentPower"]])

    if auto_refresh:
        asyncio.run(asyncio.sleep(1.5))
        st.rerun()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    render_dashboard()
