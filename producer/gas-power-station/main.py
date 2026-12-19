"""Run the gas power station and follow TickGen."""

from __future__ import annotations

import asyncio
import logging
import sys
import time

from aes_opcua import TickGenClient, run_service

from config import ConfigurationError, StationConfig
from server import GasPowerStation

logger = logging.getLogger("gas_power_station")


def _configure_logging(log_level: str) -> None:
    """Apply one log level to every gas power station logger."""
    # Log wall-clock timestamps in UTC, with second precision.
    logging.Formatter.converter = time.gmtime
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S+00:00",
    )
    logging.getLogger("aes_opcua").setLevel(log_level)
    # asyncua logs every address-space node at INFO; keep those out of the
    # way and let the station's loggers provide the diagnostics.
    logging.getLogger("asyncua").setLevel(logging.ERROR)


def _connection_changed(station: GasPowerStation):
    """Log TickGen connections and publish them on the station."""

    async def on_connection_change(connected: bool) -> None:
        logger.info("TickGen %s", "connected" if connected else "disconnected")
        await station.set_tickgen_connected(connected)

    return on_connection_change


async def _run() -> None:
    config = StationConfig.from_env()
    _configure_logging(config.log_level)
    station = GasPowerStation(config)
    await station.setup()
    await station.start_server()
    # TickGen may start later or go away; the station keeps its state and
    # the client connects again.
    tick_client = TickGenClient(
        lds_url=config.lds_url or "",
        on_tick=station.step,
        on_connection_change=_connection_changed(station),
        client_name="Gas Power Station TickGen Client",
    )
    tick_task = asyncio.create_task(tick_client.run(), name="tickgen-client")

    try:
        await run_service(station)
    finally:
        tick_task.cancel()
        await asyncio.gather(tick_task, return_exceptions=True)


def main() -> None:
    """Run the service and exit cleanly on invalid environment settings."""
    try:
        asyncio.run(_run())
    except ConfigurationError as error:
        print(f"gas-power-station: configuration error: {error}", file=sys.stderr)
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
