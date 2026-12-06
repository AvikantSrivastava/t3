#!/bin/sh
# Run the fake engine in the background and the agent as PID 1,
# so `docker stop` reaches uvicorn directly.
set -e

python /opt/t3/fake_engine.py "${ENGINE_PORT:-8000}" &

exec t3-agent
