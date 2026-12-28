// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
//! Entities -> their text in a DXF, to the byte what `DXFEntity.export_dxf`
//! writes. What a type writes is told by Python (core/native.py, `_steps`);
//! an entity with anything out of the ordinary is given back to it.
use crate::py::*;
use std::collections::HashMap;
use std::io::Write;
use std::os::raw::{c_char, c_int};
use std::rc::Rc;

/// Why an entity was not written here.
enum Stop {
    /// Not one this writer is sure about: Python's turn.
    Unsure,
    /// A Python call failed; its exception is set.
    Raised,
}
use Stop::*;

type Res<T> = Result<T, Stop>;

fn own(p: P) -> Res<Own> {
    Own::new(p).ok_or(Raised)
}

/// As Python's `repr(float)`: the shortest digits that read back the same.
pub fn number(v: f64, out: &mut Vec<u8>) -> bool {
    if !v.is_finite() { return false; }
    if v == v.trunc() && v.abs() < 1e15 {
        let whole = v as i64;
        if whole == 0 && v.is_sign_negative() { out.push(b'-'); }
        integer(whole, out);
        out.extend_from_slice(b".0");
        return true;
    }
    let mut text = [0u8; 32];
    let mut rest = &mut text[..];
    if write!(rest, "{:e}", v.abs()).is_err() { return false; }
    let used = 32 - rest.len();
    let text = &text[..used];
    let Some(e) = text.iter().position(|&b| b == b'e') else { return false };
    let mut digits = [0u8; 20];
    let mut n = 0;
    for &b in &text[..e] {
        if b != b'.' { digits[n] = b; n += 1; }
    }
    let Some(exponent) = std::str::from_utf8(&text[e + 1..]).ok()
        .and_then(|t| t.parse::<i32>().ok()) else { return false };
    even(v.abs(), &mut digits[..n], exponent);
    let digits = &digits[..n];
    if v.is_sign_negative() { out.push(b'-'); }
    if !(-4..16).contains(&exponent) {
        out.push(digits[0]);
        if n > 1 { out.push(b'.'); out.extend_from_slice(&digits[1..]); }
        let sign = if exponent < 0 { '-' } else { '+' };
        let _ = write!(out, "e{}{:02}", sign, exponent.abs());
    } else if exponent < 0 {
        out.extend_from_slice(b"0.");
        out.resize(out.len() + (-exponent - 1) as usize, b'0');
        out.extend_from_slice(digits);
    } else {
        let whole = exponent as usize + 1;
        if n > whole {
            out.extend_from_slice(&digits[..whole]);
            out.push(b'.');
            out.extend_from_slice(&digits[whole..]);
        } else {
            out.extend_from_slice(digits);
            out.resize(out.len() + whole - n, b'0');
            out.extend_from_slice(b".0");
        }
    }
    true
}

/// Half way between two shortest texts Python takes the even one, Rust the
/// upper: 713411.12353515625 is ...562 for one and ...563 for the other.
fn even(v: f64, digits: &mut [u8], exponent: i32) {
    let n = digits.len();
    if digits[n - 1] % 2 == 0 { return; }
    // half way, v ends in a 5 one digit later: that many binary places at most
    let places = n as i32 - exponent;
    if places > 0 && (v * 2f64.powi(places)).fract() != 0.0 { return; }
    let mut exact = [0u8; 48];
    let mut rest = &mut exact[..];
    if write!(rest, "{:.*e}", 36, v).is_err() { return; }
    let mut after = exact.iter().filter(|b| **b != b'.').skip(n - 1);
    if after.next() == Some(&(digits[n - 1] - 1)) && after.next() == Some(&b'5')
        && after.take_while(|b| **b != b'e').all(|b| *b == b'0') {
        digits[n - 1] -= 1;
        // the number below a power of two is nearer: it may read back as that
        let lower = std::str::from_utf8(digits).ok()
            .and_then(|d| format!("{}e{}", d, exponent - n as i32 + 1).parse::<f64>().ok());
        if lower != Some(v) { digits[n - 1] += 1; }
    }
}

fn integer(v: i64, out: &mut Vec<u8>) {
    let mut text = [0u8; 20];
    let mut at = 20;
    let mut left = v.unsigned_abs();
    loop {
        at -= 1;
        text[at] = b'0' + (left % 10) as u8;
        left /= 10;
        if left == 0 { break; }
    }
    if v < 0 { out.push(b'-'); }
    out.extend_from_slice(&text[at..]);
}

#[derive(Clone, Copy, PartialEq)]
enum Kind { Text, Int, Float, Point, Flat }

enum Step {
    /// Lines that are always the same.
    Same(Vec<u8>),
    Attribute { name: Own, heads: [Vec<u8>; 3], kind: Kind, optional: bool, default: Own },
    /// How many points a polyline has.
    Count(Vec<u8>),
    /// Its points, with their widths and bulges.
    Points,
    /// Lines written if it has parts.
    WithParts(Vec<u8>),
}

#[derive(Clone, Copy, PartialEq)]
enum Parts { None, Always, IfAny }

struct Plan {
    /// What it writes depends on its flags.
    flagged: bool,
    /// The entities it is made of, written after it and closed by its SEQEND.
    parts: Parts,
    /// Without one of these it is Python's turn.
    needed: Vec<Own>,
    /// So it is with one of these, if there, not between two numbers.
    bounded: Vec<(Own, f64, f64)>,
    steps: Vec<Step>,
}

enum Class { Odd, Fixed(Rc<Plan>), Flagged }

struct Names {
    dict: Own, dxf: Own, handle: Own, owner: Own, flags: Own, appdata: Own,
    extension: Own, reactors: Own, xdata: Own, lwpoints: Own, values: Own,
    parts: Own, seqend: Own, x: Own, y: Own, z: Own,
}

struct Writer {
    out: Vec<u8>,
    names: Names,
    classes: HashMap<usize, Class>,
    flagged: HashMap<(usize, i64), Option<Rc<Plan>>>,
    /// Types: float, int, str, Vec3, Vec2.
    float: P, int: P, text: P, vec3: P, vec2: P,
    none: P,
    encode: P, encoding: P, errors: P,
    force: bool,
    ask: P, other: P,
    /// Text the codepage writes its own way: the same objects over and over.
    encoded: HashMap<usize, (Own, Vec<u8>)>,
}

fn name(s: &std::ffi::CStr) -> Res<Own> {
    // interned, as attribute names are: found by identity
    own(unsafe { PyUnicode_InternFromString(s.as_ptr()) })
}

/// A borrowed value of a dict, None if it is not there.
fn item(dict: P, key: &Own) -> Res<Option<P>> {
    let found = unsafe { PyDict_GetItemWithError(dict, key.0) };
    if found.is_null() {
        if unsafe { PyErr_Occurred() }.is_null() { Ok(None) } else { Err(Raised) }
    } else { Ok(Some(found)) }
}

fn attribute(o: P, key: &Own) -> Res<Own> {
    own(unsafe { PyObject_GetAttr(o, key.0) })
}

/// The type of an object, for comparing: it outlives the call.
fn kind_of(o: P) -> P {
    let t = unsafe { PyObject_Type(o) };
    unsafe { Py_DecRef(t) };
    t
}

const MAX_CACHED: usize = 4096;

impl Writer {
    fn call(&mut self, f: P, args: &[P]) -> Res<Own> {
        unsafe {
            let t = own(PyTuple_New(args.len() as isize))?;
            for (i, &a) in args.iter().enumerate() {
                Py_IncRef(a);
                if PyTuple_SetItem(t.0, i as isize, a) < 0 { return Err(Raised); }
            }
            own(PyObject_CallObject(f, t.0))
        }
    }

    /// What Python writes of an entity: all (0), its head (1) or tail (2).
    fn python(&mut self, entity: P, what: i64) -> Res<()> {
        let what = own(unsafe { PyLong_FromLongLong(what) })?;
        let written = self.call(self.other, &[entity, what.0])?;
        let data = unsafe { bytes(written.0) }.ok_or(Raised)?;
        self.out.extend_from_slice(data);
        Ok(())
    }

    fn string(&mut self, s: P) -> Res<()> {
        let mut n = 0isize;
        let p = unsafe { PyUnicode_AsUTF8AndSize(s, &mut n) };
        if !p.is_null() {
            let text = unsafe { std::slice::from_raw_parts(p as *const u8, n as usize) };
            // a line end is Python's to refuse; the others split a line too
            // for some readers, and are written as they are
            if text.iter().any(|b| matches!(b, b'\n' | b'\r')) { return Err(Unsure); }
            if text.is_ascii() {
                self.out.extend_from_slice(text);
                return Ok(());
            }
        } else {
            unsafe { PyErr_Clear() };         // half a surrogate pair
        }
        if let Some((_, data)) = self.encoded.get(&(s as usize)) {
            self.out.extend_from_slice(data);
            return Ok(());
        }
        let args = [s, self.encoding, self.errors];
        let data = self.call(self.encode, &args)?;
        let data = unsafe { bytes(data.0) }.ok_or(Raised)?;
        if data.iter().any(|b| matches!(b, b'\n' | b'\r')) { return Err(Unsure); }
        self.out.extend_from_slice(data);
        if self.encoded.len() < MAX_CACHED {
            unsafe { Py_IncRef(s) };
            self.encoded.insert(s as usize, (Own(s), data.to_vec()));
        }
        Ok(())
    }

    fn float(&mut self, v: f64) -> Res<()> {
        if !number(v, &mut self.out) { return Err(Unsure); }
        self.out.push(b'\n');
        Ok(())
    }

    fn attribute(&mut self, values: P, step: &Step) -> Res<()> {
        let Step::Attribute { name, heads, kind, optional, default } = step
            else { return Ok(()) };
        let mut value = item(values, name)?.unwrap_or(self.none);
        if value == self.none {
            if *optional || default.0 == self.none { return Ok(()); }
            value = default.0;
        }
        if *optional && !self.force && default.0 != self.none {
            let same = unsafe { PyObject_RichCompareBool(default.0, value, 2) };
            if same < 0 { return Err(Raised); }
            if same > 0 { return Ok(()); }
        }
        let class = kind_of(value);
        match kind {
            Kind::Point | Kind::Flat => {
                let axes: &[P] = if class == self.vec3 && *kind == Kind::Point {
                    &[self.names.x.0, self.names.y.0, self.names.z.0]
                } else if class == self.vec3 || class == self.vec2 {
                    &[self.names.x.0, self.names.y.0]
                } else { return Err(Unsure) };
                for (&axis, head) in axes.iter().zip(heads) {
                    let v = own(unsafe { PyObject_GetAttr(value, axis) })?;
                    if kind_of(v.0) != self.float { return Err(Unsure); }
                    self.out.extend_from_slice(head);
                    self.float(unsafe { PyFloat_AsDouble(v.0) })?;
                }
                return Ok(());
            }
            Kind::Text if class == self.text => {
                self.out.extend_from_slice(&heads[0]);
                self.string(value)?;
                self.out.push(b'\n');
            }
            Kind::Int if class == self.int => {
                let v = unsafe { PyLong_AsLongLong(value) };
                if v == -1 && !unsafe { PyErr_Occurred() }.is_null() {
                    unsafe { PyErr_Clear() };
                    return Err(Unsure);
                }
                self.out.extend_from_slice(&heads[0]);
                integer(v, &mut self.out);
                self.out.push(b'\n');
            }
            Kind::Float if class == self.float => {
                self.out.extend_from_slice(&heads[0]);
                self.float(unsafe { PyFloat_AsDouble(value) })?;
            }
            Kind::Float if class == self.int => {
                let v = unsafe { PyLong_AsLongLong(value) };
                // (an error is -1, and Python's turn like any big number)
                if v.unsigned_abs() > 1 << 52 || v == -1 {
                    unsafe { PyErr_Clear() };
                    return Err(Unsure);
                }
                self.out.extend_from_slice(&heads[0]);
                self.float(v as f64)?;
            }
            _ => return Err(Unsure),
        }
        Ok(())
    }

    /// The rows of a polyline's array: x, y, start width, end width, bulge.
    fn rows(&mut self, fields: P) -> Res<Vec<f64>> {
        let Some(points) = item(fields, &self.names.lwpoints)? else { return Err(Unsure) };
        let values = attribute(points, &self.names.values)?;
        let mut view = Buffer::empty();
        // C contiguous, with its format: nothing is copied by the array
        if unsafe { PyObject_GetBuffer(values.0, &mut view, 0x38 | 0x4) } < 0 {
            unsafe { PyErr_Clear() };
            return Err(Unsure);
        }
        let double = !view.format.is_null()
            && unsafe { std::ffi::CStr::from_ptr(view.format) } == c"d";
        let rows = if double && view.itemsize == 8 && view.len > 0 && view.len % 40 == 0 {
            // SAFETY: `len` bytes of doubles, held by the view
            Some(unsafe { std::slice::from_raw_parts(view.buf as *const f64,
                                                     view.len as usize / 8) }.to_vec())
        } else { None };
        unsafe { PyBuffer_Release(&mut view) };
        rows.ok_or(Unsure)
    }

    fn points(&mut self, rows: &[f64]) -> Res<()> {
        for row in rows.chunks_exact(5) {
            self.out.extend_from_slice(b" 10\n");
            self.float(row[0])?;
            self.out.extend_from_slice(b" 20\n");
            self.float(row[1])?;
            if row[2] != 0.0 || row[3] != 0.0 {
                self.out.extend_from_slice(b" 40\n");
                self.float(row[2])?;
                self.out.extend_from_slice(b" 41\n");
                self.float(row[3])?;
            }
            if row[4] != 0.0 {
                self.out.extend_from_slice(b" 42\n");
                self.float(row[4])?;
            }
        }
        Ok(())
    }

    fn plan(&mut self, entity: P, values: P) -> Res<Rc<Plan>> {
        let class = kind_of(entity) as usize;
        match self.classes.get(&class) {
            Some(Class::Odd) => return Err(Unsure),
            Some(Class::Fixed(plan)) => return Ok(plan.clone()),
            _ => {}
        }
        let flags = match item(values, &self.names.flags)? {
            Some(v) if kind_of(v) == self.int => unsafe { PyLong_AsLongLong(v) },
            None => 0,
            _ => return Err(Unsure),
        };
        if let Some(known) = self.flagged.get(&(class, flags)) {
            return known.clone().ok_or(Unsure);
        }
        let number = own(unsafe { PyLong_FromLongLong(flags) })?;
        let told = self.call(self.ask, &[entity, number.0])?;
        if told.0 == self.none {
            if matches!(self.classes.get(&class), Some(Class::Flagged)) {
                self.flagged.insert((class, flags), None);
            } else {
                self.classes.insert(class, Class::Odd);
            }
            return Err(Unsure);
        }
        let plan = Rc::new(unsafe { read_plan(told.0) }?);
        if plan.flagged {
            self.classes.insert(class, Class::Flagged);
            self.flagged.insert((class, flags), Some(plan.clone()));
        } else {
            self.classes.insert(class, Class::Fixed(plan.clone()));
        }
        Ok(plan)
    }

    /// One entity and those it is made of.
    fn entity(&mut self, entity: P) -> Res<()> {
        let start = self.out.len();
        match self.known(entity) {
            Err(Unsure) => {
                self.out.truncate(start);
                self.python(entity, 0)
            }
            done => done,
        }
    }

    fn known(&mut self, entity: P) -> Res<()> {
        let fields = attribute(entity, &self.names.dict)?;
        let Some(dxf) = item(fields.0, &self.names.dxf)? else {
            return Ok(());                    // deleted: nothing is written
        };
        let values = attribute(dxf, &self.names.dict)?;
        let values = values.0;
        let plan = self.plan(entity, values)?;
        for name in &plan.needed {
            if item(values, name)?.is_none() { return Err(Unsure); }
        }
        for (name, low, high) in &plan.bounded {
            if let Some(v) = item(values, name)? {
                let class = kind_of(v);
                if class != self.int && class != self.float { return Err(Unsure); }
                let v = unsafe { PyFloat_AsDouble(v) };
                if !(*low..=*high).contains(&v) {
                    unsafe { PyErr_Clear() };
                    return Err(Unsure);
                }
            }
        }
        let parts = if plan.parts == Parts::None { None } else {
            let Some(list) = item(fields.0, &self.names.parts)? else { return Err(Unsure) };
            // a tuple of its own: it stays as it is while this goes on
            let parts = own(unsafe { PySequence_Tuple(list) })?;
            let any = unsafe { PyTuple_Size(parts.0) } > 0;
            (any || plan.parts == Parts::Always).then_some(parts)
        };
        let given = |key: &Own| -> Res<bool> {
            Ok(item(fields.0, key)?.ok_or(Unsure)? != self.none)
        };
        let more = given(&self.names.appdata)? || given(&self.names.extension)?
            || given(&self.names.reactors)?;
        let tail = given(&self.names.xdata)?;
        let mut steps = plan.steps.iter();
        if more {
            self.python(entity, 1)?;
            steps.next();
        } else {
            let Some(Step::Same(kind)) = steps.next() else { return Err(Unsure) };
            self.out.extend_from_slice(kind);
            self.out.extend_from_slice(b"  5\n");
            let handle = item(values, &self.names.handle)?.ok_or(Unsure)?;
            if kind_of(handle) != self.text { return Err(Unsure); }
            self.string(handle)?;
            self.out.extend_from_slice(b"\n330\n");
            match item(values, &self.names.owner)? {
                Some(owner) if kind_of(owner) == self.text => self.string(owner)?,
                None => self.out.push(b'0'),
                _ => return Err(Unsure),
            }
            self.out.push(b'\n');
        }
        let mut rows = None;
        for step in steps {
            match step {
                Step::Same(lines) => self.out.extend_from_slice(lines),
                Step::Attribute { .. } => self.attribute(values, step)?,
                Step::Count(head) => {
                    let found = self.rows(fields.0)?;
                    self.out.extend_from_slice(head);
                    integer(found.len() as i64 / 5, &mut self.out);
                    self.out.push(b'\n');
                    rows = Some(found);
                }
                Step::WithParts(lines) => if parts.is_some() {
                    self.out.extend_from_slice(lines);
                },
                Step::Points => {
                    let found = rows.take().ok_or(Unsure)?;
                    self.points(&found)?;
                }
            }
        }
        if tail { self.python(entity, 2)?; }
        if let Some(parts) = parts {
            for i in 0..unsafe { PyTuple_Size(parts.0) } {
                self.entity(unsafe { PyTuple_GetItem(parts.0, i) })?;
            }
            if let Some(end) = item(fields.0, &self.names.seqend)? {
                if end != self.none {
                    unsafe { Py_IncRef(end) };
                    let end = Own(end);
                    self.entity(end.0)?;
                }
            }
        }
        Ok(())
    }
}

/// (flagged, parts, needed, bounded, steps), as core/native.py makes it.
unsafe fn read_plan(told: P) -> Res<Plan> {
    let get = |t: P, i: isize| -> Res<P> {
        let p = PyTuple_GetItem(t, i);
        if p.is_null() { Err(Raised) } else { Ok(p) }
    };
    let long = |t: P, i: isize| -> Res<i64> { Ok(PyLong_AsLongLong(get(t, i)?)) };
    let list = |t: P, i: isize| -> Res<Vec<Own>> {
        let t = get(t, i)?;
        (0..PyTuple_Size(t)).map(|k| { let p = get(t, k)?; Py_IncRef(p); Ok(Own(p)) }).collect()
    };
    let mut steps = Vec::new();
    let told_steps = get(told, 4)?;
    for i in 0..PyTuple_Size(told_steps) {
        let step = get(told_steps, i)?;
        let text = |k| -> Res<Vec<u8>> { Ok(bytes(get(step, k)?).ok_or(Raised)?.to_vec()) };
        steps.push(match long(step, 0)? {
            0 => Step::Same(text(1)?),
            1 => {
                // (1, name, (head, head, head), kind, optional, default)
                let name = get(step, 1)?;
                let default = get(step, 5)?;
                Py_IncRef(name);
                Py_IncRef(default);
                let (name, default) = (Own(name), Own(default));
                let heads = get(step, 2)?;
                let head = |k| -> Res<Vec<u8>> {
                    Ok(bytes(get(heads, k)?).ok_or(Raised)?.to_vec())
                };
                Step::Attribute {
                    name, default, heads: [head(0)?, head(1)?, head(2)?],
                    kind: match long(step, 3)? {
                        0 => Kind::Text, 1 => Kind::Int, 2 => Kind::Float,
                        3 => Kind::Point, _ => Kind::Flat,
                    },
                    optional: long(step, 4)? != 0,
                }
            }
            2 => Step::Count(text(1)?),
            3 => Step::Points,
            _ => Step::WithParts(text(1)?),
        });
    }
    let mut bounded = Vec::new();
    for bound in list(told, 3)? {
        let name = get(bound.0, 0)?;
        Py_IncRef(name);
        bounded.push((Own(name), PyFloat_AsDouble(get(bound.0, 1)?),
                      PyFloat_AsDouble(get(bound.0, 2)?)));
    }
    Ok(Plan {
        flagged: long(told, 0)? != 0,
        parts: match long(told, 1)? { 0 => Parts::None, 1 => Parts::Always, _ => Parts::IfAny },
        needed: list(told, 2)?, bounded, steps,
    })
}

/// The window's thread waits for the interpreter while this runs: offer it
/// every so many entities (well under a millisecond).
const BREATH: isize = 256;

/// The text of the entities in the tuple `entities`, as bytes, line ends "\n".
///
/// `types` is (float, int, str, Vec3, Vec2, None, str.encode). `ask(entity,
/// flags)` tells what its type writes or None; `other(entity, part)` writes
/// it in Python. NULL with an exception, which is Python's own.
///
/// # Safety
/// Called with the GIL held (ctypes.PyDLL).
#[no_mangle]
pub unsafe extern "C" fn ingecad_write_entities(entities: P, types: P, encoding: P, errors: P,
                                                force: c_int, ask: P, other: P) -> P {
    let run = || -> Res<Own> {
        let get = |i| PyTuple_GetItem(types, i);
        let mut writer = Writer {
            out: Vec::new(),
            names: Names {
                dict: name(c"__dict__")?, dxf: name(c"dxf")?, handle: name(c"handle")?,
                owner: name(c"owner")?, flags: name(c"flags")?, appdata: name(c"appdata")?,
                extension: name(c"extension_dict")?, reactors: name(c"reactors")?,
                xdata: name(c"xdata")?, lwpoints: name(c"lwpoints")?,
                values: name(c"values")?, parts: name(c"_sub_entities")?,
                seqend: name(c"seqend")?, x: name(c"x")?, y: name(c"y")?, z: name(c"z")?,
            },
            classes: HashMap::new(), flagged: HashMap::new(),
            float: get(0), int: get(1), text: get(2), vec3: get(3), vec2: get(4),
            none: get(5), encode: get(6), encoding, errors, force: force != 0, ask, other,
            encoded: HashMap::new(),
        };
        for i in 0..PyTuple_Size(entities) {
            if i % BREATH == BREATH - 1 {
                PyEval_RestoreThread(PyEval_SaveThread());
            }
            writer.entity(PyTuple_GetItem(entities, i))?;
        }
        own(PyBytes_FromStringAndSize(writer.out.as_ptr() as *const c_char,
                                      writer.out.len() as isize))
    };
    match run() {
        Ok(data) => data.into_raw(),
        Err(_) => std::ptr::null_mut(),
    }
}

/// `repr` of `n` floats, one per line; the bytes used, 0 for what is not
/// a number. For the tests.
///
/// # Safety
/// `values` holds `n` doubles and `out` room for 32 bytes each.
#[no_mangle]
pub unsafe extern "C" fn ingecad_repr(values: *const f64, n: usize, out: *mut u8) -> usize {
    let mut text = Vec::new();
    for &v in std::slice::from_raw_parts(values, n) {
        if !number(v, &mut text) { return 0; }
        text.push(b'\n');
    }
    if text.len() > n * 32 { return 0; }
    std::ptr::copy_nonoverlapping(text.as_ptr(), out, text.len());
    text.len()
}
