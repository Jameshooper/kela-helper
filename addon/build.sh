#!/bin/bash
# Assemble a self-contained Home Assistant add-on folder: build.sh <output-dir>
# Copy the result to /addons/kela_helper on the Home Assistant server.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(dirname "$here")"
out="${1:?usage: build.sh <output-dir>}"
rm -rf "$out"
mkdir -p "$out/app"
cp "$here/addon-config.yaml" "$out/config.yaml"
cp "$here/Dockerfile" "$here/run.sh" "$here/requirements.lock" "$out/"
cp "$root/pyproject.toml" "$out/app/"
cp -r "$root/kelahelper" "$out/app/"
mkdir -p "$out/integration"
cp -r "$root/custom_components/kela" "$out/integration/"
find "$out" -name __pycache__ -type d -prune -exec rm -rf {} +
