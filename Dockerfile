# T3 agent image. Gossip-only by default:
#   docker build -t t3-agent:latest .
# Include the routing classifier (torch + transformers) with:
#   docker build -t t3-agent:routing --build-arg EXTRAS="--extra routing" .
FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

WORKDIR /app

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1 \
    PATH="/app/.venv/bin:$PATH"

ARG EXTRAS=""

COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-install-project $EXTRAS

COPY src ./src
RUN uv sync --locked $EXTRAS

EXPOSE 9000
CMD ["t3-agent"]
