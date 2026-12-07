FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /uvx /usr/local/bin/
RUN useradd --create-home sim
COPY pyproject.toml uv.lock /opt/
COPY framework/pyproject.toml framework/README.md /opt/framework/
COPY framework/aes_opcua /opt/framework/aes_opcua
COPY tickgen/pyproject.toml tickgen/main.py tickgen/README.md /opt/tickgen/
COPY tickgen/tickgen /opt/tickgen/tickgen
COPY load/dl/pyproject.toml load/dl/main.py load/dl/README.md /opt/load/dl/
COPY load/dl/deferrable_load /opt/load/dl/deferrable_load
COPY aggregator/pyproject.toml aggregator/main.py aggregator/README.md /opt/aggregator/
COPY aggregator/power_aggregator /opt/aggregator/power_aggregator
COPY discovery/pyproject.toml discovery/main.py discovery/README.md /opt/discovery/
COPY discovery/local_discovery /opt/discovery/local_discovery
WORKDIR /opt
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
RUN uv sync --locked --package aes-opcua --package tickgen --package deferrable-load --package power-aggregator --package local-discovery-server \
    && chmod -R a+rX /opt/framework /opt/tickgen /opt/load/dl /opt/aggregator /opt/discovery
ENV PATH="/opt/venv/bin:${PATH}"
USER sim
WORKDIR /home/sim
CMD ["python", "/opt/tickgen/main.py"]
