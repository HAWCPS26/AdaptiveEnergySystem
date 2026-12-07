"""Small helpers for discovering applications through an LDS."""

from __future__ import annotations

from asyncua import Client, ua


async def find_servers(lds_url: str) -> list[ua.ApplicationDescription]:
    return await Client(lds_url).connect_and_find_servers()


async def find_server_url(lds_url: str, application_uri: str) -> str:
    """Resolve an application URI to its first advertised endpoint URL."""
    descriptions = await find_servers(lds_url)
    for description in descriptions:
        if description.ApplicationUri == application_uri and description.DiscoveryUrls:
            return description.DiscoveryUrls[0]
    raise LookupError(f"{application_uri} has no advertised endpoint")
