// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
//! The few functions of Python's stable ABI this library calls (3.12+).
//! Declared by hand: no crate to download, and one binary for every Python.
#![allow(non_snake_case, non_camel_case_types)]
use std::os::raw::{c_char, c_int, c_longlong, c_void};

pub enum Obj {}
pub type P = *mut Obj;

#[cfg_attr(windows, link(name = "python3", kind = "raw-dylib"))]
extern "C" {
    pub fn Py_IncRef(o: P);
    pub fn Py_DecRef(o: P);
    pub fn PyList_New(n: isize) -> P;
    pub fn PyList_GetItem(list: P, i: isize) -> P;
    pub fn PyList_Append(list: P, item: P) -> c_int;
    pub fn PyTuple_New(n: isize) -> P;
    pub fn PyTuple_SetItem(t: P, i: isize, item: P) -> c_int;
    pub fn PyTuple_GetItem(t: P, i: isize) -> P;
    pub fn PyTuple_Size(t: P) -> isize;
    pub fn PyDict_New() -> P;
    pub fn PyDict_SetItem(d: P, key: P, value: P) -> c_int;
    pub fn PyBytes_AsStringAndSize(o: P, s: *mut *mut c_char, n: *mut isize) -> c_int;
    pub fn PyLong_AsLongLong(o: P) -> c_longlong;
    pub fn PyLong_FromLongLong(v: c_longlong) -> P;
    pub fn PyFloat_FromDouble(v: f64) -> P;
    pub fn PyBytes_FromStringAndSize(s: *const c_char, n: isize) -> P;
    pub fn PyUnicode_FromString(s: *const c_char) -> P;
    pub fn PyUnicode_DecodeUTF8(s: *const c_char, n: isize, errors: *const c_char) -> P;
    pub fn PyUnicode_Decode(s: *const c_char, n: isize, encoding: *const c_char,
                            errors: *const c_char) -> P;
    pub fn PyObject_SetAttr(o: P, name: P, value: P) -> c_int;
    pub fn PyObject_CallObject(f: P, args: P) -> P;
    pub fn PyType_GenericAlloc(t: P, n: isize) -> P;
    pub fn PyBool_FromLong(v: std::os::raw::c_long) -> P;
    pub fn PyUnicode_InternFromString(s: *const c_char) -> P;
    pub fn PyUnicode_AsUTF8AndSize(o: P, n: *mut isize) -> *const c_char;
    pub fn PyDict_GetItemWithError(d: P, key: P) -> P;
    pub fn PyErr_Occurred() -> P;
    pub fn PyErr_Clear();
    pub fn PyObject_GetAttr(o: P, name: P) -> P;
    pub fn PyObject_Type(o: P) -> P;
    pub fn PyObject_RichCompareBool(a: P, b: P, op: c_int) -> c_int;
    pub fn PyFloat_AsDouble(o: P) -> f64;
    pub fn PySequence_Tuple(o: P) -> P;
    pub fn PyObject_GetBuffer(o: P, view: *mut Buffer, flags: c_int) -> c_int;
    pub fn PyBuffer_Release(view: *mut Buffer);
    pub fn PyEval_SaveThread() -> *mut c_void;
    pub fn PyEval_RestoreThread(state: *mut c_void);
}

/// `Py_buffer`, whose layout the stable ABI fixes (3.11+).
#[repr(C)]
pub struct Buffer {
    pub buf: *mut c_void,
    pub obj: P,
    pub len: isize,
    pub itemsize: isize,
    pub readonly: c_int,
    pub ndim: c_int,
    pub format: *mut c_char,
    pub shape: *mut isize,
    pub strides: *mut isize,
    pub suboffsets: *mut isize,
    pub internal: *mut c_void,
}

impl Buffer {
    pub fn empty() -> Buffer {
        // SAFETY: null pointers and zeros, which is how Python wants it
        unsafe { std::mem::zeroed() }
    }
}

/// The bytes of a bytes object, for as long as it lives.
pub unsafe fn bytes<'a>(o: P) -> Option<&'a [u8]> {
    let (mut s, mut n) = (std::ptr::null_mut(), 0);
    if PyBytes_AsStringAndSize(o, &mut s, &mut n) < 0 { return None; }
    Some(std::slice::from_raw_parts(s as *const u8, n as usize))
}

/// An owned reference; NULL is an error Python already knows about.
pub struct Own(pub P);

impl Own {
    pub fn new(p: P) -> Option<Own> {
        if p.is_null() { None } else { Some(Own(p)) }
    }
    pub fn into_raw(self) -> P {
        let p = self.0;
        std::mem::forget(self);
        p
    }
    pub fn share(&self) -> Own {
        unsafe { Py_IncRef(self.0) };
        Own(self.0)
    }
}

impl Drop for Own {
    fn drop(&mut self) {
        unsafe { Py_DecRef(self.0) }
    }
}
