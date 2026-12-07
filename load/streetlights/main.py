"""Run the streetlight group digital twin and its TickGen bridge."""

from __future__ import annotations

import asyncio
import logging
import os
import time

from aes_opcua import run_service

from src.config import StreetlightsConfig
from src.digital_twin import StreetlightsDigitalTwin
from src.simulation import StreetlightsSimulation
from src.tick_client import TickGenClient

_VERBOSE_VALUES = {"1", "true", "yes", "on"}


def _configure_logging() -> None:
    """Print one INFO line per tick; keep diagnostics behind the verbose flag."""
    verbose = os.environ.get("STREETLIGHTS_VERBOSE", "").strip().lower() in _VERBOSE_VALUES
    # Log wall-clock timestamps in UTC, with second precision.
    logging.Formatter.converter = time.gmtime
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S+00:00",
    )
    logging.getLogger("aes_opcua").setLevel(logging.DEBUG if verbose else logging.ERROR)
    # asyncua logs every address-space node at INFO; keep those out of both
    # modes and let the streetlights loggers provide the verbose diagnostics.
    logging.getLogger("asyncua").setLevel(logging.ERROR)


async def main() -> None:
    _configure_logging()

    config = StreetlightsConfig.from_env()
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


if __name__ == "__main__":
    asyncio.run(main())
