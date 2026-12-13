#!/bin/sh
cd "$(dirname "$0")/.." && exec python3 -m analysis_gui "$@"
