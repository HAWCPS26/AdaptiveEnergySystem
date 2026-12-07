"""Public OPC UA identity and endpoint defaults for the aggregator."""

NAMESPACE_URI = "urn:AdaptiveEnergySystem"
APPLICATION_URI = "urn:AdaptiveEnergySystem:PowerAggregator"
SOFTWARE_VERSION = "0.1.0"
DEFAULT_ENDPOINT_PATH = "/AdaptiveEnergySystem/PowerAggregator"
DEFAULT_TICKGEN_URL = "opc.tcp://127.0.0.1:4840/AdaptiveEnergySystem/TickGen"
DEFAULT_SOURCE_URL = "opc.tcp://127.0.0.1:4842/AdaptiveEnergySystem/DeferrableLoad"
