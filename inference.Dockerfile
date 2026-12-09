FROM ghcr.io/avikantsrivastava/llm-inference-engine/base

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

WORKDIR /opt/t3

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_DEV=1 \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/opt/t3/.venv/bin:$PATH"

ARG EXTRAS=""

COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-install-project $EXTRAS

COPY src ./src
RUN uv sync --locked $EXTRAS

COPY dev/inference-entrypoint.sh /usr/local/bin/t3-node

EXPOSE 8000 9000
ENTRYPOINT ["t3-node"]
