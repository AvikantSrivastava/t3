#!/bin/sh
set -e

fake-engine --port "${ENGINE_PORT:-8000}" &

exec agent
