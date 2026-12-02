#!/bin/sh
# Prints the first Python >= 3.12 it finds, or exits 1. Used by the Makefile when PYTHON= is not given.
ok() { "$1" -c 'import sys; sys.exit(sys.version_info < (3, 12))' >/dev/null 2>&1; }

for candidate in python3.14 python3.13 python3.12 python3; do
  if command -v "$candidate" >/dev/null 2>&1 && ok "$candidate"; then
    echo "$candidate"
    exit 0
  fi
done
if command -v uv >/dev/null 2>&1; then
  found=$(uv python find '>=3.12' 2>/dev/null) && [ -n "$found" ] && ok "$found" && { echo "$found"; exit 0; }
fi
exit 1
