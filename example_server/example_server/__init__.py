"""Example OPC UA server importing the shared Kilowatt DataType."""

from .config import ServerConfig
from .server import ExampleServer

__all__ = ["ExampleServer", "ServerConfig"]