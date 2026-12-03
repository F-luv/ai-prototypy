#!/bin/sh
set -eu
cd "$(dirname "$0")/../backend"
. ./dev.env.sh
PYTHONPATH=. uv run python ../scripts/gen_api_docs.py
