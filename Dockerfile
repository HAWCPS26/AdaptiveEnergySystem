# Build the remaining Rust application.
FROM rust:bookworm AS builder
WORKDIR /app
COPY Cargo.toml Cargo.lock ./
COPY example_subscriber ./example_subscriber
RUN cargo build --release --workspace

FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /uvx /usr/local/bin/
RUN useradd --create-home sim
COPY --from=builder /app/target/release/example_subscriber /usr/local/bin/example_subscriber
COPY pyproject.toml uv.lock /opt/
COPY tickgen/pyproject.toml tickgen/main.py tickgen/README.md /opt/tickgen/
COPY tickgen/tickgen /opt/tickgen/tickgen
COPY load/dl/pyproject.toml load/dl/main.py load/dl/README.md /opt/load/dl/
COPY load/dl/deferrable_load /opt/load/dl/deferrable_load
WORKDIR /opt
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
RUN uv sync --locked --package tickgen --package deferrable-load \
    && chmod -R a+rX /opt/tickgen /opt/load/dl
ENV PATH="/opt/venv/bin:${PATH}"
USER sim
WORKDIR /home/sim
CMD ["python", "/opt/tickgen/main.py"]
