FROM rust:1.82-slim AS builder
WORKDIR /build
COPY Cargo.toml ./
COPY src ./src
RUN cargo build --release

FROM debian:bookworm-slim
WORKDIR /app
COPY --from=builder /build/target/release/zero-trust-agent-gateway /usr/local/bin/zero-trust-agent-gateway
EXPOSE 8088
ENV GATEWAY_BIND=0.0.0.0:8088
ENV HONEYTOKEN_FAIL_MODE=deny_on_failure
ENV HONEYTOKEN_STREAMING=true
CMD ["zero-trust-agent-gateway"]
