"""OPC-UA-Server der PV-Anlage, LDS-Registrierung und TickGen-Synchronisation."""

from __future__ import annotations

import asyncio
import contextlib
import os
from datetime import timezone

from asyncua import Client, Server, ua

from pv_anlage import PVAnlage

NAMESPACE = "urn:AdaptiveEnergySystem"
APPLICATION_URI = "urn:AdaptiveEnergySystem:PVGenerator"

HOST = os.getenv("PV_HOST", "127.0.0.1")
PORT = int(os.getenv("PV_PORT", "4847"))
DISCOVERY_URL = os.getenv("PV_DISCOVERY_URL")
LDS_URL = os.getenv("LDS_URL")
TICKGEN_URL = os.getenv("TICKGEN_URL", "opc.tcp://127.0.0.1:4840/AdaptiveEnergySystem/TickGen")
PROFILE = os.getenv("PV_PROFILE", "summer")  # summer | cloudy | winter | sine
FORECAST_K = int(os.getenv("PV_FORECAST_STEPS", "4"))


async def publish_state(anlage: PVAnlage, nodes: dict) -> None:
    """Schreibt den aktuellen Zustand des PVAnlage-Objekts in die OPC-UA-Knoten."""
    p_kw = float(anlage.current_power_kw)
    exp_kw = float(anlage.expected_power_kw)
    await nodes["Power"].write_value(ua.Variant(p_kw, ua.VariantType.Double))
    await nodes["ExpectedPower"].write_value(ua.Variant(exp_kw, ua.VariantType.Double))
    await nodes["CurrentPowerKw"].write_value(ua.Variant(p_kw, ua.VariantType.Double))
    await nodes["EnergyDeliveredKwh"].write_value(ua.Variant(float(anlage.energy_delivered_kwh), ua.VariantType.Double))
    await nodes["State"].write_value(ua.Variant(anlage.state, ua.VariantType.String))
    await nodes["PowerForecast"].write_value(ua.Variant(anlage.power_forecast, ua.VariantType.Double))
    await nodes["AvailableFlexibility"].write_value(ua.Variant(anlage.available_flexibility, ua.VariantType.Double))
    await nodes["SimulationTime"].write_value(ua.Variant(anlage.simulation_time, ua.VariantType.DateTime))
    await nodes["TickGenConnected"].write_value(ua.Variant(anlage.tickgen_connected, ua.VariantType.Boolean))


async def register_at_lds(server: Server, lds_url: str | None) -> None:
    """Registriert den PV-Server beim Local Discovery Server (LDS)."""
    while lds_url:
        try:
            await server.register_to_discovery(lds_url, period=30)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            print(f"[PV] LDS nicht erreichbar ({exc}); neuer Versuch in 1s", flush=True)
            await asyncio.sleep(1.0)
        else:
            print(f"[PV] Beim LDS registriert ({lds_url})", flush=True)
            return


async def follow_tickgen(anlage: PVAnlage, nodes: dict, lock: asyncio.Lock) -> None:
    """Abonniert TickGen.CurrentTick und ruft pro Tick anlage.on_tick(...) auf."""
    last_tick = 0  # bleibt über Reconnects erhalten -> kein Tick wird doppelt gezählt
    last_sim_time = None
    while True:
        try:
            queue: asyncio.Queue[int | None] = asyncio.Queue()

            class TickHandler:
                def datachange_notification(self, _node, val, _data):
                    if val is not None:
                        queue.put_nowait(int(val))

                def status_change_notification(self, _status):
                    queue.put_nowait(None)

            async with Client(url=TICKGEN_URL) as client:
                ns = await client.get_namespace_index(NAMESPACE)
                tick_node = client.get_node(ua.NodeId("TickGenerator.CurrentTick", ns))
                time_node = client.get_node(ua.NodeId("TickGenerator.SimulationTime", ns))
                min_node = client.get_node(ua.NodeId("TickGenerator.SimulatedTickMinutes", ns))

                sub = await client.create_subscription(100, TickHandler())
                await sub.subscribe_data_change(tick_node)

                async with lock:
                    anlage.tickgen_connected = True
                    await publish_state(anlage, nodes)
                print(f"[PV] Verbunden mit TickGen ({TICKGEN_URL})", flush=True)

                while True:
                    try:
                        tick = await asyncio.wait_for(queue.get(), timeout=2.0)
                    except asyncio.TimeoutError:
                        await client.check_connection()
                        continue
                    if tick is None:
                        raise ConnectionError("TickGen-Subscription beendet")
                    if tick == 0 or tick == last_tick:
                        continue
                    if tick < last_tick:
                        print(f"[PV] TickGen-Reset erkannt (Tick {last_tick} -> {tick})", flush=True)
                    last_tick = tick

                    sim_time, tick_min = await client.read_values([time_node, min_node])
                    if sim_time.tzinfo is None:
                        sim_time = sim_time.replace(tzinfo=timezone.utc)
                    if sim_time == last_sim_time:
                        # SimulationTime evtl. noch nicht aktualisiert -> kurz nachlesen
                        await asyncio.sleep(0.05)
                        sim_time, tick_min = await client.read_values([time_node, min_node])
                        if sim_time.tzinfo is None:
                            sim_time = sim_time.replace(tzinfo=timezone.utc)
                    last_sim_time = sim_time

                    async with lock:
                        anlage.on_tick(sim_time, float(tick_min or 15.0))
                        await publish_state(anlage, nodes)

                    print(
                        f"[Tick {tick:03d} | {sim_time:%H:%M}] State={anlage.state:<9} "
                        f"P={anlage.current_power_kw:6.1f} kW  "
                        f"Exp={anlage.expected_power_kw:6.1f} kW  "
                        f"E={anlage.energy_delivered_kwh:7.2f} kWh  "
                        f"Flex={anlage.available_flexibility}  "
                        f"Forecast={anlage.power_forecast}",
                        flush=True,
                    )
        except Exception as exc:
            async with lock:
                anlage.tickgen_connected = False
                await publish_state(anlage, nodes)
            print(f"[PV] Warte auf TickGen ({exc}) ...", flush=True)
            await asyncio.sleep(1.0)


async def main() -> None:
    anlage = PVAnlage(profile=PROFILE, forecast_steps=FORECAST_K)
    lock = asyncio.Lock()

    server = Server()
    await server.init()
    await server.set_application_uri(APPLICATION_URI)
    server.product_uri = APPLICATION_URI
    server.set_server_name("PV Generator")

    endpoint = DISCOVERY_URL or f"opc.tcp://{HOST}:{PORT}/AdaptiveEnergySystem/PVGenerator"
    server.set_endpoint(endpoint)
    server.socket_address = (HOST, PORT)
    server.set_security_policy([ua.SecurityPolicyType.NoSecurity])
    server.set_match_discovery_endpoint_url(False)
    server.set_match_discovery_client_ip(False)
    ns = await server.register_namespace(NAMESPACE)

    pv = await server.nodes.objects.add_object(
        ua.NodeId("PVGenerator", ns), ua.QualifiedName("PVGenerator", ns)
    )
    cfg = await pv.add_object(
        ua.NodeId("PVGenerator.Configuration", ns), ua.QualifiedName("Configuration", ns)
    )
    for name, val in anlage.config.items():
        await cfg.add_property(
            ua.NodeId(f"PVGenerator.Configuration.{name}", ns),
            ua.QualifiedName(name, ns),
            float(val),
        )

    nodes = {
        # Aggregator-Pflichtknoten (BrowseName muss im Namespace urn:AdaptiveEnergySystem liegen)
        "Power": await pv.add_variable(
            ua.NodeId("PVGenerator.Power", ns), ua.QualifiedName("Power", ns), 0.0, datatype=ua.ObjectIds.Double
        ),
        "ExpectedPower": await pv.add_variable(
            ua.NodeId("PVGenerator.ExpectedPower", ns), ua.QualifiedName("ExpectedPower", ns), 0.0, datatype=ua.ObjectIds.Double
        ),
        # PV-spezifische Knoten
        "CurrentPowerKw": await pv.add_variable(
            ua.NodeId("PVGenerator.CurrentPowerKw", ns), ua.QualifiedName("CurrentPowerKw", ns), 0.0, datatype=ua.ObjectIds.Double
        ),
        "EnergyDeliveredKwh": await pv.add_variable(
            ua.NodeId("PVGenerator.EnergyDeliveredKwh", ns), ua.QualifiedName("EnergyDeliveredKwh", ns), 0.0, datatype=ua.ObjectIds.Double
        ),
        "State": await pv.add_variable(
            ua.NodeId("PVGenerator.State", ns), ua.QualifiedName("State", ns), anlage.state, datatype=ua.ObjectIds.String
        ),
        "PowerForecast": await pv.add_variable(
            ua.NodeId("PVGenerator.PowerForecast", ns), ua.QualifiedName("PowerForecast", ns), anlage.power_forecast, datatype=ua.ObjectIds.Double
        ),
        "AvailableFlexibility": await pv.add_variable(
            ua.NodeId("PVGenerator.AvailableFlexibility", ns), ua.QualifiedName("AvailableFlexibility", ns), anlage.available_flexibility, datatype=ua.ObjectIds.Double
        ),
        "SimulationTime": await pv.add_variable(
            ua.NodeId("PVGenerator.SimulationTime", ns), ua.QualifiedName("SimulationTime", ns), anlage.simulation_time, datatype=ua.ObjectIds.DateTime
        ),
        "TickGenConnected": await pv.add_variable(
            ua.NodeId("PVGenerator.TickGenConnected", ns), ua.QualifiedName("TickGenConnected", ns), False, datatype=ua.ObjectIds.Boolean
        ),
    }

    async def set_curtailment(_parent: ua.NodeId, *arguments: ua.Variant) -> ua.StatusCode:
        if len(arguments) != 1 or not isinstance(arguments[0].Value, (int, float)) or isinstance(arguments[0].Value, bool):
            return ua.StatusCode(ua.StatusCodes.BadInvalidArgument)
        p_limit = float(arguments[0].Value)
        async with lock:
            try:
                anlage.set_curtailment(p_limit)
            except ValueError:
                return ua.StatusCode(ua.StatusCodes.BadOutOfRange)
            await publish_state(anlage, nodes)
        print(f"[EMS] SetCurtailment({p_limit:.1f} kW) -> aktiv ab nächstem Tick", flush=True)
        return ua.StatusCode(ua.StatusCodes.Good)

    async def trigger_fault(_parent: ua.NodeId, *arguments: ua.Variant) -> ua.StatusCode:
        if arguments:
            return ua.StatusCode(ua.StatusCodes.BadInvalidArgument)
        async with lock:
            anlage.trigger_fault()
            await publish_state(anlage, nodes)
        return ua.StatusCode(ua.StatusCodes.Good)

    async def clear_fault(_parent: ua.NodeId, *arguments: ua.Variant) -> ua.StatusCode:
        if arguments:
            return ua.StatusCode(ua.StatusCodes.BadInvalidArgument)
        async with lock:
            anlage.clear_fault()
            await publish_state(anlage, nodes)
        return ua.StatusCode(ua.StatusCodes.Good)

    await pv.add_method(
        ua.NodeId("PVGenerator.SetCurtailment", ns),
        ua.QualifiedName("SetCurtailment", ns),
        set_curtailment,
        [ua.VariantType.Double],
        [],
    )
    await pv.add_method(
        ua.NodeId("PVGenerator.TriggerFault", ns),
        ua.QualifiedName("TriggerFault", ns),
        trigger_fault,
        [],
        [],
    )
    await pv.add_method(
        ua.NodeId("PVGenerator.ClearFault", ns),
        ua.QualifiedName("ClearFault", ns),
        clear_fault,
        [],
        [],
    )

    async with server:
        print(f"[PV] Server läuft auf {HOST}:{PORT} ({endpoint}, Profil: {PROFILE})", flush=True)
        lds_task = asyncio.create_task(register_at_lds(server, LDS_URL))
        try:
            await follow_tickgen(anlage, nodes, lock)
        finally:
            lds_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await lds_task


if __name__ == "__main__":
    asyncio.run(main())
