#!/bin/sh
set -eu
export QDRANT__SERVICE__API_KEY="$(cat /run/secrets/qdrant_writer_key)"
export QDRANT__SERVICE__READ_ONLY_API_KEY="$(cat /run/secrets/qdrant_reader_key)"
exec /qdrant/entrypoint.sh
