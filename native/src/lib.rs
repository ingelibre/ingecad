// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
//! IngeCAD's native loops. Python owns the behaviour: each function here has
//! a Python twin that gives the same result, and gives the work back to it
//! (returns False) on anything out of the ordinary.
mod fill;
mod hatch;
mod py;
mod tags;
mod write;

/// Bumped when a function changes its signature or its meaning; core/native.py
/// uses no other number.
#[no_mangle]
pub extern "C" fn ingecad_native_abi() -> i32 {
    5
}
