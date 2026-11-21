"""Fuel tank of the gas power station."""

from asyncua import ua

NAME = "Tank"
INLET = f"GasPowerStation.{NAME}.Inlet"


async def build(station, ns: int):
    """Add this component with its inlet to the address space."""
    tank = await station.add_object(ua.NodeId(f"GasPowerStation.{NAME}", ns), NAME)
    await tank.add_object(ua.NodeId(INLET, ns), "Inlet")
    return tank
