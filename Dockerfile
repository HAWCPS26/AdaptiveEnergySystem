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
COPY tickgen/main.py tickgen/main.py.lock /opt/tickgen/
COPY tickgen/tickgen /opt/tickgen/tickgen
COPY load/dl/main.py load/dl/main.py.lock /opt/dl/
COPY load/dl/deferrable_load /opt/dl/deferrable_load
ENV UV_CACHE_DIR=/opt/uv-cache
RUN uv sync --locked --script /opt/tickgen/main.py \
    && uv sync --locked --script /opt/dl/main.py \
    && chmod -R a+rX /opt/tickgen /opt/dl \
    && chown -R sim:sim /opt/uv-cache
USER sim
WORKDIR /home/sim
CMD ["uv", "run", "--locked", "--no-project", "/opt/tickgen/main.py"]
