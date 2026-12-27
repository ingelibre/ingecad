// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
//! The text of a DXF -> ezdxf's compiled tags, grouped by structure tag:
//! what `group_tags(tag_compiler(ascii_tags_loader(stream)))` yields.
use crate::py::*;
use std::os::raw::{c_char, c_long};

/// Why the loop stopped before the end.
enum Stop {
    /// Not a file this reader is sure about: Python's turn.
    Unsure,
    /// A Python call failed; its exception is set.
    Raised,
}
use Stop::*;

type Res<T> = Result<T, Stop>;

fn own(p: P) -> Res<Own> {
    Own::new(p).ok_or(Raised)
}

#[derive(Clone, Copy, PartialEq)]
enum Kind { Text, Int, Float, Point, Binary }

/// ezdxf.lldxf.types: POINT_CODES, BINARY_DATA and TYPE_TABLE.
fn kind(code: usize) -> Kind {
    match code {
        10..=18 | 110..=112 | 210..=213 | 1010..=1013 => Kind::Point,
        310..=319 | 1004 => Kind::Binary,
        19..=59 | 113..=149 | 214..=239 | 460..=469 | 1014..=1059 => Kind::Float,
        60..=79 | 90..=99 | 160..=179 | 270..=299 | 370..=389 | 400..=409
        | 420..=429 | 440..=459 | 1060..=1071 => Kind::Int,
        _ => Kind::Text,
    }
}

const CODES: usize = 1072;

struct Lines<'a> { data: &'a [u8], at: usize }

impl<'a> Lines<'a> {
    /// The next line without its end; None at the end of the file.
    fn next(&mut self) -> Res<Option<&'a [u8]>> {
        let rest = &self.data[self.at..];
        if rest.is_empty() { return Ok(None); }
        let (mut line, used) = match rest.iter().position(|&b| b == b'\n') {
            Some(n) => (&rest[..n], n + 1),
            None => (rest, rest.len()),
        };
        self.at += used;
        if let [head @ .., b'\r'] = line { line = head; }
        // a lone "\r" ends a line for Python's text files
        if line.contains(&b'\r') { return Err(Unsure); }
        Ok(Some(line))
    }

    /// The next pair that is not a comment.
    fn pair(&mut self) -> Res<Option<(usize, &'a [u8])>> {
        loop {
            let Some(code) = self.next()? else { return Ok(None) };
            let code = int(code)?;
            if !(0..CODES as i64).contains(&code) { return Err(Unsure); }
            let Some(value) = self.next()? else { return Ok(None) };
            if code != 999 { return Ok(Some((code as usize, value))); }
        }
    }
}

fn blank(b: &u8) -> bool { matches!(b, b' ' | b'\t') }

fn trim(mut s: &[u8]) -> &[u8] {
    while let [b, rest @ ..] = s { if blank(b) { s = rest } else { break } }
    while let [rest @ .., b] = s { if blank(b) { s = rest } else { break } }
    s
}

fn int(s: &[u8]) -> Res<i64> {
    let s = trim(s);
    let (negative, digits) = match s {
        [b'-', d @ ..] => (true, d),
        [b'+', d @ ..] => (false, d),
        d => (false, d),
    };
    if digits.is_empty() || digits.len() > 18 { return Err(Unsure); }
    let mut n = 0i64;
    for &d in digits {
        if !d.is_ascii_digit() { return Err(Unsure); }
        n = n * 10 + (d - b'0') as i64;
    }
    Ok(if negative { -n } else { n })
}

fn float(s: &[u8]) -> Res<f64> {
    let s = trim(s);
    // digits, sign, point and exponent only: "nan", "inf" and "1_0" are Python's
    if !s.iter().all(|b| matches!(b, b'0'..=b'9' | b'+' | b'-' | b'.' | b'e' | b'E')) {
        return Err(Unsure);
    }
    std::str::from_utf8(s).ok().and_then(|t| t.parse().ok()).ok_or(Unsure)
}

fn hex(s: &[u8]) -> Res<Vec<u8>> {
    fn digit(b: u8) -> Res<u8> {
        (b as char).to_digit(16).map(|d| d as u8).ok_or(Unsure)
    }
    if s.len() % 2 != 0 { return Err(Unsure); }
    s.chunks_exact(2).map(|c| Ok(digit(c[0])? << 4 | digit(c[1])?)).collect()
}

const CACHE: usize = 8192;
const CACHED_LEN: usize = 40;

struct Maker<'a> {
    tag: P, vertex: P, binary: P, tags: P,
    encoding: *const c_char,
    code_name: Own, value_name: Own,
    codes: Vec<Option<Own>>,
    /// Layer names, markers, types: the same text over and over, once in memory.
    texts: Vec<Option<(&'a [u8], Own)>>,
}

impl<'a> Maker<'a> {
    fn text(&mut self, s: &'a [u8]) -> Res<Own> {
        if s.len() > CACHED_LEN { return self.decode(s); }
        let mut h = 0xcbf29ce484222325u64;
        for &b in s { h = (h ^ b as u64).wrapping_mul(0x100000001b3); }
        let slot = (h ^ (h >> 29)) as usize % CACHE;
        if let Some((key, value)) = &self.texts[slot] {
            if *key == s { return Ok(value.share()); }
        }
        let value = self.decode(s)?;
        self.texts[slot] = Some((s, value.share()));
        Ok(value)
    }

    fn decode(&self, s: &[u8]) -> Res<Own> {
        let (p, n) = (s.as_ptr() as *const c_char, s.len() as isize);
        let errors = c"surrogateescape".as_ptr();
        own(unsafe {
            if self.encoding.is_null() || s.is_ascii() {
                PyUnicode_DecodeUTF8(p, n, errors)
            } else {
                PyUnicode_Decode(p, n, self.encoding, errors)
            }
        })
    }

    /// An instance as its __init__ leaves it: both slots set.
    fn make(&mut self, class: P, code: usize, value: Own) -> Res<Own> {
        unsafe {
            if self.codes[code].is_none() {
                self.codes[code] = Some(own(PyLong_FromLongLong(code as i64))?);
            }
            let number = self.codes[code].as_ref().unwrap().0;
            let tag = own(PyType_GenericAlloc(class, 0))?;
            if PyObject_SetAttr(tag.0, self.code_name.0, number) < 0
                || PyObject_SetAttr(tag.0, self.value_name.0, value.0) < 0 {
                return Err(Raised);
            }
            Ok(tag)
        }
    }

    fn point(&mut self, code: usize, xyz: &[f64]) -> Res<Own> {
        unsafe {
            let t = own(PyTuple_New(xyz.len() as isize))?;
            for (i, v) in xyz.iter().enumerate() {
                let v = own(PyFloat_FromDouble(*v))?;
                if PyTuple_SetItem(t.0, i as isize, v.into_raw()) < 0 { return Err(Raised); }
            }
            self.make(self.vertex, code, t)
        }
    }

    /// Tags(list): the group as ezdxf's own list class.
    fn group(&self, items: Own) -> Res<Own> {
        unsafe {
            let args = own(PyTuple_New(1))?;
            if PyTuple_SetItem(args.0, 0, items.into_raw()) < 0 { return Err(Raised); }
            own(PyObject_CallObject(self.tags, args.0))
        }
    }
}

fn append(list: P, item: Own) -> Res<()> {
    if unsafe { PyList_Append(list, item.0) } < 0 { Err(Raised) } else { Ok(()) }
}

/// The window's thread waits for the interpreter while this runs: offer it
/// every so many tags (about a millisecond).
const BREATH: usize = 4096;

fn load<'a>(text: &'a [u8], out: P, make: &mut Maker<'a>) -> Res<()> {
    let mut lines = Lines { data: text, at: 0 };
    let mut group: Option<Own> = None;
    let mut back = None;
    let mut count = 0usize;
    loop {
        let next = match back.take() { Some(p) => Some(p), None => lines.pair()? };
        let Some((code, value)) = next else { break };
        count += 1;
        if count % BREATH == 0 {
            unsafe { PyEval_RestoreThread(PyEval_SaveThread()) };
        }
        let mut last = false;
        let tag = match kind(code) {
            Kind::Text => {
                let value = if code == 0 {
                    last = value == b"EOF";
                    // str.strip() knows more blanks than trim()
                    if !value.iter().all(|b| b.is_ascii_graphic() || blank(b)) {
                        return Err(Unsure);
                    }
                    trim(value)
                } else { value };
                let value = make.text(value)?;
                make.make(make.tag, code, value)?
            }
            Kind::Int => {
                let value = own(unsafe { PyLong_FromLongLong(int(value)?) })?;
                make.make(make.tag, code, value)?
            }
            Kind::Float => {
                let value = own(unsafe { PyFloat_FromDouble(float(value)?) })?;
                make.make(make.tag, code, value)?
            }
            Kind::Binary => {
                let bytes = hex(value)?;
                let value = own(unsafe {
                    PyBytes_FromStringAndSize(bytes.as_ptr() as *const c_char,
                                              bytes.len() as isize) })?;
                make.make(make.binary, code, value)?
            }
            Kind::Point => {
                let Some((cy, y)) = lines.pair()? else { return Err(Unsure) };
                if cy != code + 10 { return Err(Unsure); }
                let Some((cz, z)) = lines.pair()? else { return Err(Unsure) };
                let (x, y) = (float(value)?, float(y)?);
                if cz == code + 20 {
                    make.point(code, &[x, y, float(z)?])?
                } else {
                    // the EOF tag may be what follows
                    back = Some((cz, z));
                    make.point(code, &[x, y])?
                }
            }
        };
        if code == 0 {
            if let Some(done) = group.take() {
                append(out, make.group(done)?)?;
            }
            group = Some(own(unsafe { PyList_New(0) })?);
        }
        // tags in front of the first structure tag belong to nothing
        if let Some(g) = &group { append(g.0, tag)?; }
        if last { break; }
    }
    if let Some(done) = group { append(out, make.group(done)?)?; }
    Ok(())
}

/// Fill the list `out` with one Tags per structure tag of the DXF text.
///
/// `types` is (DXFTag, DXFVertex, DXFBinaryTag, Tags); `encoding` is NULL for
/// UTF-8. True when done; False when the file has anything this reader does
/// not vouch for, and `out` is then worth nothing; NULL with an exception.
///
/// # Safety
/// Called with the GIL held (ctypes.PyDLL); `data` holds `len` bytes.
#[no_mangle]
pub unsafe extern "C" fn ingecad_load_tags(data: *const u8, len: usize, encoding: *const c_char,
                                           types: P, out: P) -> P {
    let text = std::slice::from_raw_parts(data, len);
    let run = || -> Res<()> {
        let mut make = Maker {
            tag: PyTuple_GetItem(types, 0), vertex: PyTuple_GetItem(types, 1),
            binary: PyTuple_GetItem(types, 2), tags: PyTuple_GetItem(types, 3),
            encoding,
            code_name: own(PyUnicode_FromString(c"_code".as_ptr()))?,
            value_name: own(PyUnicode_FromString(c"_value".as_ptr()))?,
            codes: (0..CODES).map(|_| None).collect(),
            texts: (0..CACHE).map(|_| None).collect(),
        };
        load(text, out, &mut make)
    };
    match run() {
        Ok(()) => PyBool_FromLong(1 as c_long),
        Err(Unsure) => PyBool_FromLong(0 as c_long),
        Err(Raised) => std::ptr::null_mut(),
    }
}
