"""Verify that applications can register and be found through the LDS."""

import socket
import unittest

from aes_opcua import EndpointConfig
from asyncua import Client, Server
from local_discovery import APPLICATION_URI, DiscoveryServer


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_registration_and_find_servers(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"opc.tcp://127.0.0.1:{port}/AdaptiveEnergySystem/Discovery"
        discovery = DiscoveryServer(
            EndpointConfig(host="127.0.0.1", port=port, discovery_url=url)
        )
        await discovery.setup()
        await discovery.start_server()
        application = Server()
        await application.init()
        await application.set_application_uri("urn:AdaptiveEnergySystem:TestLoad")
        application.product_uri = "urn:AdaptiveEnergySystem:TestLoad"
        application.set_server_name("Test load")
        application.set_endpoint("opc.tcp://test-load:4842/AdaptiveEnergySystem/Load")
        try:
            await application.register_to_discovery(url, period=0)
            client = Client(url)
            servers = await client.connect_and_find_servers()
            by_uri = {server.ApplicationUri: server for server in servers}

            self.assertIn(APPLICATION_URI, by_uri)
            self.assertIn("urn:AdaptiveEnergySystem:TestLoad", by_uri)
            self.assertEqual(
                by_uri["urn:AdaptiveEnergySystem:TestLoad"].DiscoveryUrls,
                ["opc.tcp://test-load:4842/AdaptiveEnergySystem/Load"],
            )
        finally:
            await application.stop()
            await discovery.stop()


if __name__ == "__main__":
    unittest.main()
