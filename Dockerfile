FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /uvx /usr/local/bin/
RUN useradd --create-home sim
COPY pyproject.toml uv.lock /opt/

# framework
COPY framework/pyproject.toml framework/README.md /opt/framework/
COPY framework/aes_opcua /opt/framework/aes_opcua
# tickgen
COPY tickgen/pyproject.toml tickgen/main.py tickgen/README.md /opt/tickgen/
COPY tickgen/tickgen /opt/tickgen/tickgen
# aggregator
COPY aggregator/pyproject.toml aggregator/main.py aggregator/README.md /opt/aggregator/
COPY aggregator/power_aggregator /opt/aggregator/power_aggregator
# discovery
COPY discovery/pyproject.toml discovery/main.py discovery/README.md /opt/discovery/
COPY discovery/local_discovery /opt/discovery/local_discovery
# load/dl
COPY load/dl/pyproject.toml load/dl/main.py load/dl/README.md /opt/load/dl/
COPY load/dl/deferrable_load /opt/load/dl/deferrable_load
# load/streetlights
COPY load/streetlights/pyproject.toml load/streetlights/main.py load/streetlights/README.md /opt/load/streetlights/
COPY load/streetlights/src /opt/load/streetlights/src
# energystorage
COPY energystorage/pyproject.toml energystorage/main.py energystorage/README.md /opt/energystorage/
COPY energystorage/energystorage /opt/energystorage/energystorage
# producer/gas-power-station
COPY producer/gas-power-station/pyproject.toml producer/gas-power-station/README.md /opt/producer/gas-power-station/
COPY producer/gas-power-station/main.py producer/gas-power-station/config.py producer/gas-power-station/constants.py producer/gas-power-station/server.py /opt/producer/gas-power-station/
COPY producer/gas-power-station/components /opt/producer/gas-power-station/components
# meta_server
COPY meta_server/pyproject.toml meta_server/main.py meta_server/README.md /opt/meta_server/
COPY meta_server/meta_server /opt/meta_server/meta_server

WORKDIR /opt
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
RUN uv sync --locked --package aes-opcua --package tickgen --package deferrable-load --package power-aggregator --package local-discovery-server --package streetlights --package meta-server --package energystorage --package gas-power-station \
    && chmod -R a+rX /opt/framework /opt/tickgen /opt/load/dl /opt/load/streetlights /opt/aggregator /opt/discovery /opt/meta_server /opt/energystorage /opt/producer/gas-power-station
ENV PATH="/opt/venv/bin:${PATH}"
USER sim
WORKDIR /home/sim
CMD ["python", "/opt/tickgen/main.py"]
