FROM python:3.14-slim AS agent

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


# Dev node: agent + fake llama.cpp engine in one container
FROM agent AS dev-node

COPY dev/fake_engine.py dev/node-entrypoint.sh /opt/t3/

EXPOSE 8000
CMD ["/opt/t3/node-entrypoint.sh"]


# Default target: the agent alone
FROM agent
