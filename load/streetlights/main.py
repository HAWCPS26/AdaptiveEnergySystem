"""Run the streetlight group digital twin and its TickGen bridge."""

from __future__ import annotations

import asyncio
import logging
import sys
import time

from aes_opcua import run_service

from src.config import ConfigurationError, StreetlightsConfig
from src.digital_twin import StreetlightsDigitalTwin
from src.simulation import StreetlightsSimulation
from src.tick_client import TickGenClient


def _configure_logging(log_level: str) -> None:
    """Apply one log level to every streetlights component logger."""
    # Log wall-clock timestamps in UTC, with second precision.
    logging.Formatter.converter = time.gmtime
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S+00:00",
    )
    # digital_twin, simulation and tick_client all live below this logger,
    # so they share the configured level.
    logging.getLogger("streetlights").setLevel(log_level)
    logging.getLogger("aes_opcua").setLevel(log_level)
    # asyncua logs every address-space node at INFO; keep those out of the
    # way and let the streetlights loggers provide the diagnostics.
    logging.getLogger("asyncua").setLevel(logging.ERROR)


async def _run() -> None:
    config = StreetlightsConfig.from_env()
    _configure_logging(config.log_level)
    simulation = StreetlightsSimulation(
        nominal_power_kw=config.nominal_power_kw,
        scale=config.initial_scale,
    )
    twin = StreetlightsDigitalTwin(config, simulation)
    tick_bridge = TickGenClient(
        lds_url=config.lds_url or "",
        streetlights_url=config.local_client_url,
        namespace_uri=config.namespace_uri,
        device_name=config.device_name,
        reconnect_seconds=config.reconnect_seconds,
    )

    await twin.setup()
    await twin.start_server()
    tick_task = asyncio.create_task(tick_bridge.run(), name="tickgen-bridge")

    try:
        await run_service(twin)
    finally:
        tick_task.cancel()
        await asyncio.gather(tick_task, return_exceptions=True)


def main() -> None:
    """Run the service and exit cleanly on invalid environment settings."""
    try:
        asyncio.run(_run())
    except ConfigurationError as exc:
        print(f"streetlights: configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
