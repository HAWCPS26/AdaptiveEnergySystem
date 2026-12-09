# Build the Rust applications together to share compilation work.
FROM rust:bookworm AS builder
WORKDIR /app
COPY Cargo.toml Cargo.lock ./
COPY example_subscriber ./example_subscriber
COPY load ./load
RUN cargo build --release --workspace

FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /uvx /usr/local/bin/
RUN useradd --create-home sim
COPY --from=builder /app/target/release/example_subscriber /usr/local/bin/example_subscriber
COPY --from=builder /app/target/release/deferrable_load /usr/local/bin/deferrable_load
COPY tickgen/main.py tickgen/main.py.lock /opt/tickgen/
COPY tickgen/tickgen /opt/tickgen/tickgen
COPY meta_server/main.py /opt/meta_server/main.py
COPY tickgen/main.py.lock /opt/meta_server/main.py.lock
COPY meta_server/meta_server /opt/meta_server/meta_server
COPY example_server/main.py /opt/example_server/main.py
COPY tickgen/main.py.lock /opt/example_server/main.py.lock
COPY example_server/example_server /opt/example_server/example_server
COPY energystorage/main.py tickgen/main.py.lock /opt/energystorage/
COPY energystorage/energystorage /opt/energystorage/energystorage
ENV UV_CACHE_DIR=/opt/uv-cache
RUN uv sync --locked --script /opt/tickgen/main.py \
    && uv sync --locked --script /opt/meta_server/main.py \
    && uv sync --locked --script /opt/example_server/main.py \
    && uv sync --locked --script /opt/energystorage/main.py \
    && chmod -R a+rX /opt/tickgen \
    && chmod -R a+rX /opt/meta_server \
    && chmod -R a+rX /opt/example_server \
    && chmod -R a+rX /opt/energystorage \
    && chown -R sim:sim /opt/uv-cache
USER sim
WORKDIR /home/sim
CMD ["uv", "run", "--locked", "--no-project", "/opt/tickgen/main.py"]
