// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
//! The dashes of one hatch pattern line family inside a boundary: ezdxf's
//! `hatching.hatch_paths` + `PatternRenderer.render`, operation by operation,
//! so the last bit agrees. No Python here: it runs with the GIL released.
use std::collections::HashMap;
use std::time::{Duration, Instant};

const REL_TOL: f64 = 1e-9;
const ABS_TOL: f64 = 1e-12;
/// More lines or dashes than this is Python's problem, as it always was.
const TOO_MANY: usize = 20_000_000;

pub struct Unsure;
type Res<T> = Result<T, Unsure>;

#[derive(Clone, Copy)]
struct V { x: f64, y: f64 }

impl V {
    fn add(self, o: V) -> V { V { x: self.x + o.x, y: self.y + o.y } }
    fn sub(self, o: V) -> V { V { x: self.x - o.x, y: self.y - o.y } }
    fn mul(self, f: f64) -> V { V { x: self.x * f, y: self.y * f } }
    fn dot(self, o: V) -> f64 { self.x * o.x + self.y * o.y }
    fn det(self, o: V) -> f64 { self.x * o.y - self.y * o.x }
    fn lerp(self, o: V, f: f64) -> V {
        V { x: self.x + (o.x - self.x) * f, y: self.y + (o.y - self.y) * f }
    }
    fn close(self, o: V) -> bool { close(self.x, o.x) && close(self.y, o.y) }
}

fn close(a: f64, b: f64) -> bool {
    let diff = (b - a).abs();
    diff <= (REL_TOL * b).abs() || diff <= (REL_TOL * a).abs() || diff <= ABS_TOL
}

/// Python's round(x, digits): the decimal nearest to the exact value of x.
fn round(x: f64, digits: usize) -> f64 {
    let power = [1.0, 1e1, 1e2, 1e3, 1e4, 1e5, 1e6, 1e7, 1e8, 1e9, 1e10][digits];
    let scaled = x * power;
    if scaled.abs() < 1e15 {
        let whole = scaled.round();
        // far from a tie the product's own rounding error decides nothing,
        // and whole / power is the correctly rounded quotient
        if ((scaled - whole).abs() - 0.5).abs() > 1e-9 * scaled.abs().max(1.0) {
            return whole / power;
        }
    }
    format!("{x:.digits$}").parse().unwrap_or(x)
}

/// Python's divmod for floats.
fn divmod(v: f64, w: f64) -> (f64, f64) {
    let mut rest = v % w;
    let mut div = (v - rest) / w;
    if rest != 0.0 {
        if (w < 0.0) != (rest < 0.0) { rest += w; div -= 1.0; }
    } else {
        rest = 0f64.copysign(w);
    }
    let floor = if div != 0.0 {
        let f = div.floor();
        if div - f > 0.5 { f + 1.0 } else { f }
    } else {
        0f64.copysign(v / w)
    };
    (floor, rest)
}

pub struct Baseline<'a> {
    origin: V, direction: V, offset: V, normal: f64,
    pattern: &'a [f64], length: f64,
}

impl Baseline<'_> {
    fn signed_distance(&self, p: V) -> f64 {
        self.origin.sub(p).det(self.origin.add(self.direction).sub(p))
    }
    fn line_origin(&self, distance: f64) -> V {
        self.origin.add(self.offset.mul(distance / self.normal))
    }
    /// The hatch lines between the given distances, as their numbers.
    fn lines(&self, distances: &[f64]) -> Res<std::ops::Range<i64>> {
        let (mut low, mut high) = (f64::INFINITY, f64::NEG_INFINITY);
        for d in distances {
            let f = d / self.normal;
            if !f.is_finite() { return Err(Unsure); }
            low = low.min(f);
            high = high.max(f);
        }
        if high - low > TOO_MANY as f64 || low.abs().max(high.abs()) > 1e15 { return Err(Unsure); }
        Ok(low.ceil() as i64..high.ceil() as i64)
    }
}

fn side(distance: f64) -> i32 {
    if distance.abs() < 1e-12 { 0 } else if distance > 0.0 { 1 } else { -1 }
}

fn quadratic(a: f64, b: f64, c: f64, out: &mut Vec<f64>) {
    if a.abs() < 1e-12 {
        out.push(if b.abs() < 1e-12 { -c } else { -c / b });
        return;
    }
    let d = b * b - 4.0 * a * c;
    if d < 0.0 { return; }
    let d = d.sqrt();
    out.push((-b + d) / (2.0 * a));
    out.push((-b - d) / (2.0 * a));
}

#[allow(non_snake_case)]
fn cubic(a: f64, b: f64, c: f64, d: f64, out: &mut Vec<f64>) {
    if a.abs() < 1e-12 { return quadratic(b, c, d, out); }
    let (A, B, C) = (b / a, c / a, d / a);
    let AA = A * A;
    let A3 = A / 3.0;
    let Q = (3.0 * B - AA) / 9.0;
    let R = (9.0 * A * B - 27.0 * C - 2.0 * (AA * A)) / 54.0;
    let QQQ = Q * Q * Q;
    let D = QQQ + (R * R);
    if D >= 0.0 {
        let root = D.sqrt();
        let exp = 1.0 / 3.0;
        let S = 1f64.copysign(R + root) * (R + root).abs().powf(exp);
        let T = 1f64.copysign(R - root) * (R - root).abs().powf(exp);
        let ST = S + T;
        out.push(-A3 + ST);
        if S - T == 0.0 {
            out.push(-A3 - ST / 2.0);
            out.push(-A3 - ST / 2.0);
        }
        return;
    }
    let pi = std::f64::consts::PI;
    let th = (R / (-QQQ).sqrt()).acos();
    let q2 = (-Q).sqrt() * 2.0;
    out.push(q2 * (th / 3.0).cos() - A3);
    out.push(q2 * ((th + 2.0 * pi) / 3.0).cos() - A3);
    out.push(q2 * ((th + 4.0 * pi) / 3.0).cos() - A3);
}

/// Where the ray p0 -> p1 crosses a cubic Bézier curve, along the curve.
fn curve_hits(p0: V, p1: V, c: &[V; 4], roots: &mut Vec<f64>, out: &mut Vec<V>) -> Res<()> {
    fn poly(a: f64, b: f64, c: f64, d: f64) -> [f64; 4] {
        let (a3, b3, c3) = (a * 3.0, b * 3.0, c * 3.0);
        [-a + b3 - c3 + d, a3 - b * 6.0 + c3, -a3 + b3, a]
    }
    let a = p1.y - p0.y;
    let b = p0.x - p1.x;
    let k = p0.x * (p0.y - p1.y) + p0.y * (p1.x - p0.x);
    let bx = poly(c[0].x, c[1].x, c[2].x, c[3].x);
    let by = poly(c[0].y, c[1].y, c[2].y, c[3].y);
    roots.clear();
    cubic(a * bx[0] + b * by[0], a * bx[1] + b * by[1], a * bx[2] + b * by[2],
          a * bx[3] + b * by[3] + k, roots);
    // a domain error in Python: let it raise there
    if roots.iter().any(|t| t.is_nan()) { return Err(Unsure); }
    roots.retain(|t| (0.0..=1.0).contains(t));
    roots.sort_by(|a, b| a.partial_cmp(b).unwrap());
    let (p1, p2, p3) = (c[1].sub(c[0]), c[2].sub(c[0]), c[3].sub(c[0]));
    for &t in roots.iter() {
        let t2 = t * t;
        let s = 1.0 - t;
        let (b, c_, d) = (3.0 * s * s * t, 3.0 * s * t2, t2 * t);
        let mut p = V { x: 0.0, y: 0.0 };
        for (v, f) in [(p1, b), (p2, c_), (p3, d)] {
            p.x += v.x * f;
            p.y += v.y * f;
        }
        out.push(p.add(c[0]));
    }
    Ok(())
}

struct Dashes<'a, 'b> { base: &'a Baseline<'b>, origin: V, out: &'a mut Vec<f64> }

impl Dashes<'_, '_> {
    fn push(&mut self, a: V, b: V) { self.out.extend([a.x, a.y, b.x, b.y]); }

    fn sequence_origin(&self, index: f64) -> V {
        self.origin.add(self.base.direction.mul(self.base.length * index))
    }

    fn render(&mut self, mut start: V, mut end: V) -> Res<()> {
        if start.close(end) { return Ok(()); }
        let length = self.base.length;
        if length < 1e-9 { self.push(start, end); return Ok(()); }
        let direction = self.base.direction;
        if direction.dot(end.sub(start)) < 0.0 { std::mem::swap(&mut start, &mut end); }
        let (mut index, s_offset) = divmod(direction.dot(start.sub(self.origin)), length);
        let (e_index, e_offset) = divmod(direction.dot(end.sub(self.origin)), length);
        if (e_index - index) * self.base.pattern.len() as f64 > TOO_MANY as f64 {
            return Err(Unsure);
        }
        if index == e_index {
            self.part(index, s_offset, e_offset);
            return Ok(());
        }
        if s_offset > 0.0 {
            self.part(index, s_offset, length);
            index += 1.0;
        }
        while index < e_index {
            self.full(index);
            index += 1.0;
        }
        if e_offset > 0.0 { self.part(index, 0.0, e_offset); }
        Ok(())
    }

    fn full(&mut self, index: f64) {
        let mut start = self.sequence_origin(index);
        for &dash in self.base.pattern {
            if dash == 0.0 {
                self.push(start, start);
            } else {
                let end = start.add(self.base.direction.mul(dash.abs()));
                if dash > 0.0 { self.push(start, end); }
                start = end;
            }
        }
    }

    fn part(&mut self, index: f64, s_offset: f64, e_offset: f64) {
        let direction = self.base.direction;
        let origin = self.sequence_origin(index);
        let mut start = origin.add(direction.mul(s_offset));
        let mut distance = 0.0;
        for &dash in self.base.pattern {
            distance += dash.abs();
            if distance < s_offset { continue; }
            if dash == 0.0 {
                self.push(start, start);
            } else {
                let reach = if e_offset < distance { e_offset } else { distance };
                let end = origin.add(direction.mul(reach));
                if dash > 0.0 { self.push(start, end); }
                if distance >= e_offset { return; }
                start = end;
            }
        }
    }
}

/// Fills `out` with x0 y0 x1 y1 per dash; true if the time ran out first.
fn dashes(base: &Baseline, kinds: &[u8], coords: &[f64], limit: Duration,
          out: &mut Vec<f64>) -> Res<bool> {
    let begun = Instant::now();
    if coords.iter().chain(base.pattern).any(|v| !v.is_finite())
        || ![base.origin.x, base.origin.y, base.direction.x, base.direction.y, base.offset.x,
             base.offset.y, base.normal, base.length].iter().all(|v| v.is_finite())
        || base.normal == 0.0 {
        return Err(Unsure);
    }
    // the points of each hatch line, lines in the order they are first met
    let mut found: Vec<(f64, Vec<V>)> = Vec::new();
    let mut line_of: HashMap<u64, usize> = HashMap::new();
    let mut total = 0usize;
    let mut put = |distance: f64, p: V| -> Res<()> {
        total += 1;
        if total > TOO_MANY || !(p.x.is_finite() && p.y.is_finite()) { return Err(Unsure); }
        let key = round(distance, 4) + 0.0;            // -0.0 is 0.0
        let at = *line_of.entry(key.to_bits()).or_insert_with(|| {
            found.push((key, Vec::new()));
            found.len() - 1
        });
        found[at].1.push(p);
        Ok(())
    };
    let mut at = 0;
    let (mut roots, mut hits) = (Vec::new(), Vec::new());
    for &kind in kinds {
        if begun.elapsed() > limit { return Ok(true); }
        let p = |i: usize| V { x: coords[at + 2 * i], y: coords[at + 2 * i + 1] };
        if kind == 2 {
            let (a, b) = (p(0), p(1));
            at += 4;
            let (da, db) = (base.signed_distance(a), base.signed_distance(b));
            for number in base.lines(&[da, db])? {
                let line = base.normal * number as f64;
                let (sa, sb) = (side(da - line), side(db - line));
                if sa == 0 {
                    if sb != 0 { put(line, a)?; }
                } else if sb == 0 {
                    put(line, b)?;
                } else if sa != sb {
                    put(line, a.lerp(b, ((da - line) / (da - db)).abs()))?;
                }
            }
        } else {
            let c = [p(0), p(1), p(2), p(3)];
            at += 8;
            let d = c.map(|v| base.signed_distance(v));
            for number in base.lines(&d)? {
                let line = base.normal * number as f64;
                let origin = base.line_origin(line);
                hits.clear();
                curve_hits(origin, origin.add(base.direction), &c, &mut roots, &mut hits)?;
                for &h in &hits { put(line, h)?; }
            }
        }
    }
    let mut sorted: Vec<(f64, f64, V)> = Vec::new();
    for (distance, points) in &found {
        if begun.elapsed() > limit { return Ok(true); }
        if points.len() < 2 { continue; }
        sorted.clear();
        sorted.extend(points.iter().map(|p| (round(p.x, 10), round(p.y, 10), *p)));
        sorted.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap()
            .then(a.1.partial_cmp(&b.1).unwrap()));
        let origin = base.line_origin(*distance);
        let mut draw = Dashes { base, origin, out };
        // inside between the 1st and 2nd point, the 3rd and 4th...; stretches
        // that touch are one
        let mut open: Option<(V, V)> = None;
        for pair in sorted.chunks_exact(2) {
            let (a, b) = (pair[0].2, pair[1].2);
            open = match open {
                None => Some((a, b)),
                Some((start, end)) if a.close(end) => Some((start, b)),
                Some((start, end)) => { draw.render(start, end)?; Some((a, b)) }
            };
        }
        if let Some((start, end)) = open { draw.render(start, end)?; }
        if out.len() > 4 * TOO_MANY { return Err(Unsure); }
    }
    Ok(false)
}

/// `line`: origin, direction, offset (x y each), normal distance, pattern
/// length. `kinds`: 2 for a segment (4 numbers in `coords`), 4 for a cubic
/// Bézier (8). 0: done, 1: out of time (what there is, is given), 2: Python's
/// turn. `out` is to be handed back to `ingecad_free`.
///
/// # Safety
/// The pointers hold as many items as their lengths say.
#[no_mangle]
pub unsafe extern "C" fn ingecad_hatch_dashes(
    line: *const f64, pattern: *const f64, n_pattern: usize, kinds: *const u8, n_kinds: usize,
    coords: *const f64, n_coords: usize, seconds: f64, out: *mut *mut f64, n_out: *mut usize,
) -> i32 {
    fn items<'a, T>(p: *const T, n: usize) -> &'a [T] {
        if n == 0 { &[] } else { unsafe { std::slice::from_raw_parts(p, n) } }
    }
    *out = std::ptr::null_mut();
    *n_out = 0;
    let l = items(line, 8);
    let base = Baseline {
        origin: V { x: l[0], y: l[1] }, direction: V { x: l[2], y: l[3] },
        offset: V { x: l[4], y: l[5] }, normal: l[6], length: l[7],
        pattern: items(pattern, n_pattern),
    };
    let (kinds, coords) = (items(kinds, n_kinds), items(coords, n_coords));
    let needed: usize = kinds.iter().map(|&k| if k == 2 { 4 } else { 8 }).sum();
    if needed != coords.len() || !(0.0..1e6).contains(&seconds) { return 2; }
    let mut found = Vec::new();
    match dashes(&base, kinds, coords, Duration::from_secs_f64(seconds), &mut found) {
        Err(Unsure) => 2,
        Ok(late) => {
            let boxed = found.into_boxed_slice();
            *n_out = boxed.len();
            *out = Box::into_raw(boxed) as *mut f64;
            late as i32
        }
    }
}

/// # Safety
/// `p` and `n` as `ingecad_hatch_dashes` gave them, once.
#[no_mangle]
pub unsafe extern "C" fn ingecad_free(p: *mut f64, n: usize) {
    if !p.is_null() {
        drop(Box::from_raw(std::ptr::slice_from_raw_parts_mut(p, n)));
    }
}
