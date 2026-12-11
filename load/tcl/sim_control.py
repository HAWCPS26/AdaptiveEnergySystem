"""Optional local-testing SimulationControl OPC UA extension (disabled in production)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import math
from typing import TYPE_CHECKING, Any, Sequence, Tuple

from asyncua import Node, ua

from .schemas import TCLError

if TYPE_CHECKING:
    from .server import TCLHeatingUnitServer

_log = logging.getLogger(__name__)


class SimulationControlExtension:
    """Attach isolated SimulationControl nodes for strictly local testing."""

    def __init__(self, service: TCLHeatingUnitServer) -> None:
        """
        Initialize the local-testing extension bound to a TCLHeatingUnitServer.

        Params:
            service: Parent TCLHeatingUnitServer instance
        Returns:
            None
        Raises:
            ValueError: If service is None
        """
        if service is None:
            _log.error("SimulationControlExtension requires a valid service instance.")
            raise ValueError("service must not be None.")

        self._service: TCLHeatingUnitServer = service                       # Parent OPC UA service
        self._sim_dt_seconds: float = float(service.config.sim_dt_seconds)  # Fallback step (s)

    # ------------------ Public Functions ------------------

    async def attach(self) -> None:
        """
        Create the sibling SimulationControl object with SimDtSeconds, Step, and ResetSimulation.

        Params:
            None
        Returns:
            None
        Raises:
            RuntimeError: If registering the SimDtSeconds write callback fails
        """
        sim_obj_id: ua.NodeId = self._service._node_id("SimulationControl")
        self._service.nodes["SimulationControl"] = sim_obj_id
        sim_obj: Node = await self._service.server.nodes.objects.add_object(
            sim_obj_id,
            self._service._qualified_name("SimulationControl"),
        )

        variable_specs = (
            (
                "SimDtSeconds",
                self._sim_dt_seconds,
                ua.VariantType.Double,
                ua.ObjectIds.Double,
                "Local testing step duration in simulated seconds",
            ),
        )
        await self._service.add_variables(sim_obj, "SimulationControl", variable_specs)
        await self._service.variables["SimDtSeconds"].set_writable()

        status, _ = self._service.server.iserver.aspace.add_datachange_callback(
            self._service.nodes["SimDtSeconds"],
            ua.AttributeIds.Value,
            self._sim_dt_changed,
        )
        if status.is_bad():
            _log.error(f"Could not register SimDtSeconds callback: {status}")
            raise RuntimeError(f"Could not register SimDtSeconds callback: {status}")

        await self._add_method(
            sim_obj,
            "Step",
            self._step_method,
            (("DtSeconds", ua.ObjectIds.Double),),
        )
        await self._add_method(
            sim_obj,
            "ResetSimulation",
            self._reset_simulation_method,
            (
                ("NominalPowerKw", ua.ObjectIds.Double),
                ("SafetyMinTempC", ua.ObjectIds.Double),
                ("SafetyMaxTempC", ua.ObjectIds.Double),
                ("InitialTempC", ua.ObjectIds.Double),
                ("AmbientTempC", ua.ObjectIds.Double),
                ("ThermalResistanceCPerKw", ua.ObjectIds.Double),
                ("ThermalCapacitanceKwhPerC", ua.ObjectIds.Double),
            ),
        )
        _log.warning("SimulationControl attached; use strictly for local testing.")

    # ------------------ Helper Functions ------------------

    async def _add_method(
        self,
        parent: Node,
        name: str,
        callback: Any,
        arg_specs: Sequence[Tuple[str, int]],
    ) -> None:
        """
        Register a callable OPC UA method and its InputArguments property.

        Params:
            parent: Parent SimulationControl Node
            name: Method browse name
            callback: Async method handler
            arg_specs: Sequence of (argument_name, ua.ObjectIds data type) tuples
        Returns:
            None
        Raises:
            None
        """
        method_id: ua.NodeId = self._service._node_id(f"SimulationControl.{name}")
        method: Node = await parent.add_method(
            method_id,
            self._service._qualified_name(name),
            callback,
        )
        self._service.nodes[name] = method_id

        ua_args = []
        for arg_name, data_type in arg_specs:
            argument = ua.Argument()
            argument.Name = arg_name
            argument.DataType = ua.NodeId(data_type)
            argument.ValueRank = ua.ValueRank.Scalar
            argument.ArrayDimensions = []
            argument.Description = ua.LocalizedText("")
            ua_args.append(argument)

        input_args = await method.add_property(
            self._service._node_id(f"SimulationControl.{name}.InputArguments"),
            ua.QualifiedName("InputArguments", 0),
            ua_args,
            varianttype=ua.VariantType.ExtensionObject,
            datatype=ua.ObjectIds.Argument,
        )
        await input_args.set_modelling_rule(True)

    async def _sim_dt_changed(self, handle: int, value: ua.DataValue) -> None:
        """
        Validate client writes to SimDtSeconds and revert invalid inputs.

        Params:
            handle: AsyncUA callback registration handle
            value: Incoming OPC UA DataValue
        Returns:
            None
        Raises:
            None
        """
        raw: Any = value.Value.Value
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            candidate: float = float(raw)
            if math.isclose(candidate, self._sim_dt_seconds):
                return
            if math.isfinite(candidate) and candidate > 0.0:
                self._sim_dt_seconds = candidate
                _log.info(f"Updated local SimDtSeconds to {candidate:.2f}s")
                return

        _log.warning(f"Reverting invalid SimDtSeconds value: {raw!r}")
        await self._service.variables["SimDtSeconds"].write_value(
            ua.DataValue(
                Value=ua.Variant(self._sim_dt_seconds, ua.VariantType.Double),
                SourceTimestamp=datetime.now(timezone.utc),
            )
        )

    async def _step_method(
        self,
        parent: ua.NodeId,
        *arguments: ua.Variant,
    ) -> ua.StatusCode:
        """
        Manually advance the TCL simulation by DtSeconds during local testing.

        Params:
            parent: Invoking parent NodeId
            arguments: Single Double variant containing DtSeconds
        Returns:
            OPC UA StatusCode indicating Good or rejection reason
        Raises:
            None
        """
        if len(arguments) != 1 or arguments[0].VariantType != ua.VariantType.Double:
            return ua.StatusCode(ua.StatusCodes.BadInvalidArgument)

        dt_seconds: float = float(arguments[0].Value)
        if not math.isfinite(dt_seconds) or dt_seconds <= 0.0:
            _log.warning(f"Rejected local Step({dt_seconds}): must be finite and > 0.")
            return ua.StatusCode(ua.StatusCodes.BadOutOfRange)

        snapshot = self._service.unit.snapshot()
        base_time: datetime = snapshot.simulation_time or datetime.now(timezone.utc)
        next_time: datetime = base_time + timedelta(seconds=dt_seconds)
        try:
            self._service.unit.on_tick(next_time, dt_seconds / 60.0)
        except TCLError as exc:
            _log.warning(f"Rejected local Step({dt_seconds}): {exc}")
            return ua.StatusCode(ua.StatusCodes.BadOutOfRange)

        await self._service.publish_snapshot()
        return ua.StatusCode(ua.StatusCodes.Good)

    async def _reset_simulation_method(
        self,
        parent: ua.NodeId,
        *arguments: ua.Variant,
    ) -> ua.StatusCode:
        """
        Reset physical parameters and meters during local testing.

        Params:
            parent: Invoking parent NodeId
            arguments: Seven Double variants specifying thermal and safety parameters
        Returns:
            OPC UA StatusCode indicating Good or rejection reason
        Raises:
            None
        """
        if len(arguments) != 7 or any(
            arg.VariantType != ua.VariantType.Double for arg in arguments
        ):
            return ua.StatusCode(ua.StatusCodes.BadInvalidArgument)

        try:
            self._service.unit.reset_simulation(*(float(arg.Value) for arg in arguments))
        except TCLError as exc:
            _log.warning(f"Rejected local ResetSimulation: {exc}")
            return ua.StatusCode(ua.StatusCodes.BadOutOfRange)

        await self._service.publish_snapshot()
        _log.info("TCL simulation reset via local SimulationControl.")
        return ua.StatusCode(ua.StatusCodes.Good)
