#!/bin/bash
set -e

PATCH_FILE="$(dirname "$0")/solution.patch"

if [ ! -f "$PATCH_FILE" ]; then
    echo "Reference patch not found: $PATCH_FILE"
    exit 1
fi

git apply --check "$PATCH_FILE"
git apply "$PATCH_FILE"
echo "Reference solution applied."
