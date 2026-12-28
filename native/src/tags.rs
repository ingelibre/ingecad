// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
//! The text of a DXF -> ezdxf's compiled tags, grouped by structure tag:
//! what `group_tags(tag_compiler(ascii_tags_loader(stream)))` yields.
use crate::py::*;
use std::os::raw::{c_char, c_int, c_long, c_void};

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

extern "C" {
    fn memchr(s: *const c_void, c: c_int, n: usize) -> *mut c_void;
}

/// The C library's search: many bytes at a time.
fn find(s: &[u8], byte: u8) -> Option<usize> {
    let from = s.as_ptr();
    // SAFETY: it reads at most `len` bytes, and what it finds is among them
    let at = unsafe { memchr(from.cast(), byte.into(), s.len()) } as *const u8;
    (!at.is_null()).then(|| at as usize - from as usize)
}

struct Lines<'a> { data: &'a [u8], at: usize }

impl<'a> Lines<'a> {
    /// The next line without its end; None at the end of the file.
    fn next(&mut self) -> Res<Option<&'a [u8]>> {
        let rest = &self.data[self.at..];
        if rest.is_empty() { return Ok(None); }
        let (mut line, used) = match find(rest, b'\n') {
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

/// The value of each hex digit; 0xFF for any other byte.
const DIGITS: [u8; 256] = {
    let mut t = [0xFFu8; 256];
    let mut i = 0;
    while i < 16 {
        t[b"0123456789ABCDEF"[i] as usize] = i as u8;
        t[b"0123456789abcdef"[i] as usize] = i as u8;
        i += 1;
    }
    t
};

fn all_hex(s: &[u8]) -> bool {
    s.iter().fold(0, |seen, &b| seen | DIGITS[b as usize]) <= 0xF
}

/// An embedded picture is megabytes of these: one check for the whole line.
fn hex(s: &[u8]) -> Res<Vec<u8>> {
    if s.len() % 2 != 0 { return Err(Unsure); }
    let mut wrong = 0u8;
    let bytes = s.chunks_exact(2).map(|c| {
        let (high, low) = (DIGITS[c[0] as usize], DIGITS[c[1] as usize]);
        wrong |= high | low;
        high << 4 | (low & 0xF)
    }).collect();
    if wrong > 0xF { Err(Unsure) } else { Ok(bytes) }
}

const CACHE: usize = 8192;
const CACHED_LEN: usize = 40;

struct Maker<'a> {
    tag: P, vertex: P, binary: P, tags: P, vec3: P,
    encoding: *const c_char,
    code_name: Own, value_name: Own, handle_name: Own, owner_name: Own,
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

/// A tag read and checked, not yet an object.
#[derive(Clone, Copy)]
enum Value<'a> { Text(&'a [u8]), Int(i64), Float(f64), Point([f64; 3], usize), Binary(&'a [u8]) }

impl<'a> Maker<'a> {
    fn tag(&mut self, code: usize, value: Value<'a>) -> Res<Own> {
        match value {
            Value::Point(xyz, n) => self.point(code, &xyz[..n]),
            Value::Binary(s) => {
                let bytes = hex(s)?;
                let value = own(unsafe {
                    PyBytes_FromStringAndSize(bytes.as_ptr() as *const c_char,
                                              bytes.len() as isize) })?;
                self.make(self.binary, code, value)
            }
            _ => {
                let value = self.plain(value)?;
                self.make(self.tag, code, value)
            }
        }
    }

    fn plain(&mut self, value: Value<'a>) -> Res<Own> {
        match value {
            Value::Text(s) => self.text(s),
            Value::Int(n) => own(unsafe { PyLong_FromLongLong(n) }),
            Value::Float(v) => own(unsafe { PyFloat_FromDouble(v) }),
            Value::Point(..) | Value::Binary(_) => Err(Unsure),
        }
    }

    /// `cast_value`: a point is a Vec3.
    fn cast(&mut self, value: Value<'a>) -> Res<Own> {
        let Value::Point(xyz, n) = value else { return self.plain(value) };
        unsafe {
            let args = own(PyTuple_New(3))?;
            for (i, v) in xyz.iter().enumerate() {
                let v = own(PyFloat_FromDouble(if i < n { *v } else { 0.0 }))?;
                if PyTuple_SetItem(args.0, i as isize, v.into_raw()) < 0 { return Err(Raised); }
            }
            own(PyObject_CallObject(self.vec3, args.0))
        }
    }
}

/// What a group code means to an entity type.
#[derive(Clone, Copy)]
enum Role { Ignored, Named(P), Odd }

/// An entity type whose attributes are all there is to load.
struct Plan<'a> {
    name: &'a [u8], class: P,
    /// Per subclass, or one for all of them.
    roles: Vec<Vec<Role>>,
}

fn plans<'a>(list: P) -> Res<Vec<Plan<'a>>> {
    unsafe {
        let mut found = Vec::new();
        for i in 0..PyTuple_Size(list) {
            // (name, class, ((flags, ((code, attribute name), ...)), ...))
            let plan = PyTuple_GetItem(list, i);
            let tables = PyTuple_GetItem(plan, 2);
            let mut roles = Vec::new();
            for j in 0..PyTuple_Size(tables) {
                let table = PyTuple_GetItem(tables, j);
                let flags = bytes(PyTuple_GetItem(table, 0)).ok_or(Raised)?;
                if flags.len() != CODES { return Err(Unsure); }
                let mut role: Vec<Role> = flags.iter()
                    .map(|&f| if f == 0 { Role::Ignored } else { Role::Odd }).collect();
                let names = PyTuple_GetItem(table, 1);
                for k in 0..PyTuple_Size(names) {
                    let pair = PyTuple_GetItem(names, k);
                    let code = PyLong_AsLongLong(PyTuple_GetItem(pair, 0));
                    if !(0..CODES as i64).contains(&code) { return Err(Unsure); }
                    role[code as usize] = Role::Named(PyTuple_GetItem(pair, 1));
                }
                roles.push(role);
            }
            found.push(Plan { name: bytes(PyTuple_GetItem(plan, 0)).ok_or(Raised)?,
                              class: PyTuple_GetItem(plan, 1), roles });
        }
        Ok(found)
    }
}

/// The entity's attributes in a dict, and a polyline's points as rows of
/// x, y, start width, end width, bulge; None: there is more to it.
fn attributes<'a>(plan: &Plan, tags: &[(usize, Value<'a>)], make: &mut Maker<'a>)
                  -> Res<Option<(Own, Option<Vec<f64>>)>> {
    // application data, extended data, embedded objects, a proxy graphic
    if tags.iter().any(|(c, _)| matches!(c, 101 | 102 | 1001)) { return Ok(None); }
    let base = tags.iter().position(|(c, _)| *c == 100).unwrap_or(tags.len());
    let many = |code| tags[..base].iter().filter(|(c, _)| *c == code).count();
    if base == tags.len() || many(5) != 1 || many(330) > 1 { return Ok(None); }
    let set = |dict: &Own, name: P, value: Own| {
        if unsafe { PyDict_SetItem(dict.0, name, value.0) } < 0 { Err(Raised) } else { Ok(()) }
    };
    let polyline = plan.roles.len() == 2;
    if polyline {
        if tags.iter().filter(|(c, _)| *c == 100).count() != 2
            || tags[..base].iter().any(|(c, _)| !matches!(c, 0 | 5 | 330)) {
            return Ok(None);
        }
    }
    let role = |part: usize, code: usize| {
        if polyline { plan.roles[part - 1][code] } else { plan.roles[0][code] }
    };
    let first = if polyline { base } else { 0 };
    let mut part = 0;
    // look before making anything: most of what is declined is declined here
    for (code, value) in &tags[first..] {
        if polyline && *code == 100 { part += 1; continue; }
        if polyline && part == 2 && matches!(code, 10 | 40 | 41 | 42) { continue; }
        match role(part, *code) {
            Role::Odd => return Ok(None),
            Role::Named(_) if matches!(value, Value::Binary(_)) => return Ok(None),
            _ => {}
        }
    }
    let dict = own(unsafe { PyDict_New() })?;
    for (code, value) in &tags[..base] {
        let name = match code { 5 => make.handle_name.share(), 330 => make.owner_name.share(),
                                _ => continue };
        let value = make.plain(*value)?;
        set(&dict, name.0, value)?;
    }
    let mut points: Vec<f64> = Vec::new();
    part = 0;
    for (code, value) in &tags[first..] {
        if polyline && *code == 100 { part += 1; continue; }
        if polyline && part == 2 {
            match (code, value) {
                (10, Value::Point(xyz, _)) => {
                    points.extend([xyz[0], xyz[1], 0.0, 0.0, 0.0]);
                    continue;
                }
                (40..=42, Value::Float(v)) => {
                    let n = points.len();
                    if n > 0 { points[n - 5 + code - 38] = *v; }
                    continue;
                }
                _ => {}
            }
        }
        if let Role::Named(name) = role(part, *code) {
            let value = make.cast(*value)?;
            set(&dict, name, value)?;
        }
    }
    if polyline && points.is_empty() { return Ok(None); }
    Ok(Some((dict, polyline.then_some(points))))
}

/// The window's thread waits for the interpreter while this runs: offer it
/// every so many tags (about a millisecond).
const BREATH: usize = 4096;

struct Reader<'a> {
    make: Maker<'a>, plans: Vec<Plan<'a>>, out: P,
    /// The entities of a drawing of R2000 or later are being read.
    entities: bool, modern: bool, made: bool,
}

impl<'a> Reader<'a> {
    /// A structure tag and what follows it, complete.
    fn group(&mut self, tags: &[(usize, Value<'a>)]) -> Res<()> {
        let Some((0, Value::Text(name))) = tags.first() else { return Ok(()) };
        if *name == b"SECTION" {
            let section = match tags.get(1) { Some((2, Value::Text(s))) => *s, _ => b"" };
            self.entities = matches!(section, b"ENTITIES" | b"BLOCKS");
            if section == b"HEADER" {
                // it says how everything is to be read: it comes first
                if self.made { return Err(Unsure); }
                self.modern = false;
                for pair in tags.windows(2) {
                    if let [(9, Value::Text(b"$ACADVER")), (1, Value::Text(v))] = pair {
                        self.modern = v.len() == 6 && v.starts_with(b"AC10") && *v >= b"AC1015";
                    }
                }
            }
        }
        if self.entities && self.modern {
            if let Some(plan) = self.plans.iter().find(|p| p.name == *name) {
                if let Some((dict, points)) = attributes(plan, tags, &mut self.make)? {
                    self.made = true;
                    return unsafe {
                        let item = own(PyTuple_New(if points.is_some() { 3 } else { 2 }))?;
                        Py_IncRef(plan.class);
                        if PyTuple_SetItem(item.0, 0, plan.class) < 0
                            || PyTuple_SetItem(item.0, 1, dict.into_raw()) < 0 {
                            return Err(Raised);
                        }
                        if let Some(points) = points {
                            let raw = own(PyBytes_FromStringAndSize(
                                points.as_ptr() as *const c_char, points.len() as isize * 8))?;
                            if PyTuple_SetItem(item.0, 2, raw.into_raw()) < 0 {
                                return Err(Raised);
                            }
                        }
                        append(self.out, item)
                    };
                }
            }
        }
        let list = own(unsafe { PyList_New(0) })?;
        for (code, value) in tags { append(list.0, self.make.tag(*code, *value)?)?; }
        append(self.out, self.make.group(list)?)
    }
}

fn load<'a>(text: &'a [u8], reader: &mut Reader<'a>) -> Res<()> {
    let mut lines = Lines { data: text, at: 0 };
    let mut group: Vec<(usize, Value)> = Vec::new();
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
        let value = match kind(code) {
            Kind::Text => Value::Text(if code == 0 {
                last = value == b"EOF";
                // str.strip() knows more blanks than trim()
                if !value.iter().all(|b| b.is_ascii_graphic() || blank(b)) {
                    return Err(Unsure);
                }
                trim(value)
            } else { value }),
            Kind::Int => Value::Int(int(value)?),
            Kind::Float => Value::Float(float(value)?),
            Kind::Binary => {
                if value.len() % 2 != 0 || !all_hex(value) {
                    return Err(Unsure);
                }
                Value::Binary(value)
            }
            Kind::Point => {
                let Some((cy, y)) = lines.pair()? else { return Err(Unsure) };
                if cy != code + 10 { return Err(Unsure); }
                let Some((cz, z)) = lines.pair()? else { return Err(Unsure) };
                let (x, y) = (float(value)?, float(y)?);
                if cz == code + 20 {
                    Value::Point([x, y, float(z)?], 3)
                } else {
                    // the EOF tag may be what follows
                    back = Some((cz, z));
                    Value::Point([x, y, 0.0], 2)
                }
            }
        };
        if code == 0 {
            reader.group(&group)?;
            group.clear();
        }
        // tags in front of the first structure tag belong to nothing
        if code == 0 || !group.is_empty() { group.push((code, value)); }
        if last { break; }
    }
    reader.group(&group)
}

/// Fill the list `out` with one item per structure tag of the DXF text: its
/// Tags, or for an entity of a type in `plans` with nothing out of the
/// ordinary, (class, attributes) or (class, attributes, points).
///
/// `types` is (DXFTag, DXFVertex, DXFBinaryTag, Tags, Vec3); `encoding` is NULL for
/// UTF-8. True when done; False when the file has anything this reader does
/// not vouch for, and `out` is then worth nothing; NULL with an exception.
///
/// # Safety
/// Called with the GIL held (ctypes.PyDLL); `data` holds `len` bytes.
#[no_mangle]
pub unsafe extern "C" fn ingecad_load_tags(data: *const u8, len: usize, encoding: *const c_char,
                                           types: P, known: P, out: P) -> P {
    let text = std::slice::from_raw_parts(data, len);
    let run = || -> Res<()> {
        let make = Maker {
            tag: PyTuple_GetItem(types, 0), vertex: PyTuple_GetItem(types, 1),
            binary: PyTuple_GetItem(types, 2), tags: PyTuple_GetItem(types, 3),
            vec3: PyTuple_GetItem(types, 4),
            encoding,
            code_name: own(PyUnicode_FromString(c"_code".as_ptr()))?,
            value_name: own(PyUnicode_FromString(c"_value".as_ptr()))?,
            handle_name: own(PyUnicode_FromString(c"handle".as_ptr()))?,
            owner_name: own(PyUnicode_FromString(c"owner".as_ptr()))?,
            codes: (0..CODES).map(|_| None).collect(),
            texts: (0..CACHE).map(|_| None).collect(),
        };
        let mut reader = Reader { make, plans: plans(known)?, out,
                                  entities: false, modern: false, made: false };
        load(text, &mut reader)
    };
    match run() {
        Ok(()) => PyBool_FromLong(1 as c_long),
        Err(Unsure) => PyBool_FromLong(0 as c_long),
        Err(Raised) => std::ptr::null_mut(),
    }
}
