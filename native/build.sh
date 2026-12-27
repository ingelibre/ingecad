#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
#
# Build native/bin/libingecad_native.so (ingecad_native.dll on Windows).
# Needs cargo and nothing else: no crate is downloaded. IngeCAD runs without
# the library too, slower (core/native.py).
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$PWD/target}"
cargo build --release --offline --locked
mkdir -p bin
for lib in libingecad_native.so ingecad_native.dll; do
    if [ -f "$CARGO_TARGET_DIR/release/$lib" ]; then
        # a new file, never over one a running IngeCAD has loaded
        rm -f "bin/$lib"
        cp "$CARGO_TARGET_DIR/release/$lib" "bin/$lib"
        ls -l "bin/$lib"
    fi
done
