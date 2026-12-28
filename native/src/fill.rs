// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
//! Paths -> segments and filled outlines -> triangles: what render/backend.py
//! does with ezdxf's `flattening` and `mapbox_earcut_2d`, with the same sums
//! in the same order, so the coordinates are the same to the last bit.
//!
//! The triangulation is mapbox's earcut as ezdxf has it:
//! Copyright (c) 2016, Mapbox (ISC License) - https://github.com/mapbox/earcut
//! Translation to Python: Copyright (c) 2022, Manfred Moitzi (MIT License)
use crate::py::*;
use std::os::raw::{c_char, c_int};

type V = [f64; 2];

/// Something out of the ordinary: Python's turn, which decides what to do.
struct Unsure;
type Res<T> = Result<T, Unsure>;

// -- curves ------------------------------------------------------------------

/// A Bezier curve with its start at the origin, two or three points more.
struct Curve { offset: V, p: [V; 3], cubic: bool }

impl Curve {
    fn point(&self, t: f64) -> V {
        let u = 1.0 - t;
        let mut out = [0.0; 2];
        for (k, value) in out.iter_mut().enumerate() {
            if self.cubic {
                *value += self.p[0][k] * (3.0 * u * u * t);
                *value += self.p[1][k] * (3.0 * u * (t * t));
                *value += self.p[2][k] * (t * t * t);
            } else {
                *value += self.p[0][k] * (2.0 * t * u);
                *value += self.p[1][k] * (t * t);
            }
            *value += self.offset[k];
        }
        out
    }

    fn halve(&self, a: V, b: V, t0: f64, t1: f64, distance: f64, depth: u32,
             out: &mut Vec<V>) -> Res<()> {
        if depth > 200 { return Err(Unsure); }
        let mid = (t0 + t1) * 0.5;
        let p = self.point(mid);
        let half = [a[0] + (b[0] - a[0]) * 0.5, a[1] + (b[1] - a[1]) * 0.5];
        let (dx, dy) = (p[0] - half[0], p[1] - half[1]);
        if (dx * dx + dy * dy).sqrt() < distance {
            out.push(b);
            return Ok(());
        }
        self.halve(a, p, t0, mid, distance, depth + 1, out)?;
        self.halve(p, b, mid, t1, distance, depth + 1, out)
    }

    /// The points after the first, in four parts to begin with.
    fn flatten(&self, start: V, end: V, distance: f64, out: &mut Vec<V>) -> Res<()> {
        let mut from = start;
        for part in 0..4 {
            let (t0, t1) = (part as f64 * 0.25, (part + 1) as f64 * 0.25);
            let to = if part == 3 { end } else { self.point(t1) };
            self.halve(from, to, t0, t1, distance, 0, out)?;
            from = to;
        }
        Ok(())
    }
}

const LINE_TO: i8 = 1;
const CURVE3_TO: i8 = 2;
const CURVE4_TO: i8 = 3;
const MOVE_TO: i8 = 4;

/// `NumpyPath2d.flattening` of the commands, from `points[0]`.
fn flatten(points: &[V], commands: &[i8], distance: f64, out: &mut Vec<V>) -> Res<()> {
    if commands.is_empty() { return Ok(()); }
    let mut start = *points.first().ok_or(Unsure)?;
    out.push(start);
    let mut at = 1;
    let minus = |a: V, b: V| [a[0] - b[0], a[1] - b[1]];
    for &command in commands {
        let used = match command {
            LINE_TO | MOVE_TO => 1, CURVE3_TO => 2, CURVE4_TO => 3, _ => return Err(Unsure),
        };
        let p = points.get(at..at + used).ok_or(Unsure)?;
        at += used;
        let end = p[used - 1];
        if used == 1 { out.push(end); } else {
            // stored as control points first, end last
            let mut from = [[0.0; 2]; 3];
            for (to, q) in from.iter_mut().zip(p) { *to = minus(*q, start); }
            Curve { offset: start, p: from, cubic: used == 3 }
                .flatten(start, end, distance, out)?;
        }
        start = end;
    }
    Ok(())
}

/// `NumpyPath2d.sub_paths`, each flattened; those of three points or more.
fn rings(points: &[V], commands: &[i8], distance: f64, out: &mut Vec<Vec<V>>) -> Res<()> {
    let mut add = |points: &[V], commands: &[i8]| -> Res<()> {
        let mut ring = Vec::with_capacity(points.len());
        flatten(points, commands, distance, &mut ring)?;
        if ring.len() >= 3 { out.push(ring); }
        Ok(())
    };
    let (mut first, mut at, mut begin) = (0, 0, 0);
    for (i, &command) in commands.iter().enumerate() {
        match command {
            LINE_TO => at += 1, CURVE3_TO => at += 2, CURVE4_TO => at += 3,
            MOVE_TO => {
                add(points.get(first..=at).ok_or(Unsure)?, &commands[begin..i])?;
                at += 1;
                first = at;
                begin = i + 1;
            }
            _ => return Err(Unsure),
        }
    }
    if begin < commands.len() {
        add(points.get(first..=at).ok_or(Unsure)?, &commands[begin..])?;
    }
    Ok(())
}

// -- nesting -----------------------------------------------------------------

fn boxed(ring: &[V]) -> [f64; 4] {
    let mut b = [ring[0][0], ring[0][1], ring[0][0], ring[0][1]];
    for p in ring {
        if p[0] < b[0] { b[0] = p[0]; }
        if p[1] < b[1] { b[1] = p[1]; }
        if p[0] > b[2] { b[2] = p[0]; }
        if p[1] > b[3] { b[3] = p[1]; }
    }
    b
}

fn inside(p: V, ring: &[V]) -> bool {
    let (x, y) = (p[0], p[1]);
    let mut inside = false;
    let mut b = ring[ring.len() - 1];
    for &a in ring {
        if (a[1] > y) != (b[1] > y)
            && x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0] {
            inside = !inside;
        }
        b = a;
    }
    inside
}

/// Exteriors with their holes, big to small: a ring inside an even number of
/// others is an exterior, inside an odd number a hole of the innermost.
fn nest(rings: Vec<Vec<V>>) -> Vec<Vec<Vec<V>>> {
    let mut sorted: Vec<([f64; 4], Vec<V>)> =
        rings.into_iter().map(|r| (boxed(&r), r)).collect();
    let extent = |b: &[f64; 4]| (b[2] - b[0]) * (b[3] - b[1]);
    sorted.sort_by(|a, b| extent(&b.0).total_cmp(&extent(&a.0)));
    let mut group_of: Vec<Option<usize>> = Vec::with_capacity(sorted.len());
    let mut members: Vec<Vec<usize>> = Vec::new();
    for (i, (_, ring)) in sorted.iter().enumerate() {
        let p = ring[0];
        let around: Vec<usize> = (0..i).filter(|&j| {
            let b = &sorted[j].0;
            b[0] <= p[0] && p[0] <= b[2] && b[1] <= p[1] && p[1] <= b[3]
                && inside(p, &sorted[j].1)
        }).collect();
        if around.len() % 2 == 0 {
            group_of.push(Some(members.len()));
            members.push(vec![i]);
        } else {
            let owner = around.iter().rev().find_map(|&j| group_of[j])
                .or(group_of[0]).unwrap_or(0);
            group_of.push(None);
            members[owner].push(i);
        }
    }
    let mut taken: Vec<Vec<V>> = sorted.into_iter().map(|(_, r)| r).collect();
    members.into_iter()
        .map(|m| m.into_iter().map(|i| std::mem::take(&mut taken[i])).collect()).collect()
}

// -- earcut ------------------------------------------------------------------

type N = usize;
const NONE: N = usize::MAX;

#[derive(Clone, Copy)]
struct Node { i: i32, x: f64, y: f64, z: i32, steiner: bool,
              prev: N, next: N, prev_z: N, next_z: N }

struct Ear<'a> { n: Vec<Node>, out: &'a mut Vec<f64>, min: V, inv: f64, depth: u32 }

fn sign(v: f64) -> i32 { if v < 0.0 { -1 } else if v > 0.0 { 1 } else { 0 } }

fn in_triangle(a: V, b: V, c: V, p: V) -> bool {
    (c[0] - p[0]) * (a[1] - p[1]) >= (a[0] - p[0]) * (c[1] - p[1])
        && (a[0] - p[0]) * (b[1] - p[1]) >= (b[0] - p[0]) * (a[1] - p[1])
        && (b[0] - p[0]) * (c[1] - p[1]) >= (c[0] - p[0]) * (b[1] - p[1])
}

fn signed_area(points: &[V]) -> f64 {
    let mut s = 0.0;
    let mut prev = points[points.len() - 1];
    for &p in points {
        s += (p[0] - prev[0]) * (p[1] + prev[1]);
        prev = p;
    }
    s
}

impl Ear<'_> {
    fn next(&self, p: N) -> N { self.n[p].next }
    fn prev(&self, p: N) -> N { self.n[p].prev }
    fn at(&self, p: N) -> V { [self.n[p].x, self.n[p].y] }
    fn same(&self, a: N, b: N) -> bool {
        self.n[a].x == self.n[b].x && self.n[a].y == self.n[b].y
    }

    fn area(&self, p: N, q: N, r: N) -> f64 {
        let (p, q, r) = (&self.n[p], &self.n[q], &self.n[r]);
        (q.y - p.y) * (r.x - q.x) - (q.x - p.x) * (r.y - q.y)
    }

    fn triangle(&mut self, a: N, b: N, c: N) {
        let (a, b, c) = (self.at(a), self.at(b), self.at(c));
        self.out.extend([a[0], a[1], b[0], b[1], c[0], c[1]]);
    }

    fn node(&mut self, i: i32, p: V) -> N {
        self.n.push(Node { i, x: p[0], y: p[1], z: 0, steiner: false,
                           prev: NONE, next: NONE, prev_z: NONE, next_z: NONE });
        self.n.len() - 1
    }

    fn insert(&mut self, i: i32, point: V, last: N) -> N {
        let p = self.node(i, point);
        if last == NONE {
            self.n[p].prev = p;
            self.n[p].next = p;
        } else {
            let after = self.next(last);
            self.n[p].next = after;
            self.n[p].prev = last;
            self.n[after].prev = p;
            self.n[last].next = p;
        }
        p
    }

    fn remove(&mut self, p: N) {
        let Node { prev, next, prev_z, next_z, .. } = self.n[p];
        self.n[next].prev = prev;
        self.n[prev].next = next;
        if prev_z != NONE { self.n[prev_z].next_z = next_z; }
        if next_z != NONE { self.n[next_z].prev_z = prev_z; }
    }

    fn linked(&mut self, points: &[V], start: i32, ccw: bool) -> N {
        let mut last = NONE;
        if ccw == (signed_area(points) < 0.0) {
            for (k, &p) in points.iter().enumerate() {
                last = self.insert(start + k as i32, p, last);
            }
        } else {
            let end = start + points.len() as i32;
            for (k, &p) in points.iter().rev().enumerate() {
                last = self.insert(end - k as i32, p, last);
            }
        }
        if last != NONE && self.same(last, self.next(last)) {
            self.remove(last);
            last = self.next(last);
        }
        last
    }

    fn filter(&mut self, start: N, end: N) -> N {
        if start == NONE { return start; }
        let mut end = if end == NONE { start } else { end };
        let mut p = start;
        loop {
            let mut again = false;
            let (prev, next) = (self.prev(p), self.next(p));
            if !self.n[p].steiner && (self.same(p, next) || self.area(prev, p, next) == 0.0) {
                self.remove(p);
                p = self.prev(p);
                end = p;
                if p == self.next(p) { break; }
                again = true;
            } else {
                p = next;
            }
            if !(again || p != end) { break; }
        }
        end
    }

    fn slice(&mut self, mut ear: N, pass: i32) -> Res<()> {
        if ear == NONE { return Ok(()); }
        self.depth += 1;
        if self.depth > 500 { return Err(Unsure); }
        if pass == 0 && self.inv != 0.0 { self.index(ear)?; }
        let mut stop = ear;
        while self.prev(ear) != self.next(ear) {
            let (prev, next) = (self.prev(ear), self.next(ear));
            let good = if self.inv != 0.0 { self.is_ear_hashed(ear)? } else { self.is_ear(ear) };
            if good {
                self.triangle(prev, ear, next);
                self.remove(ear);
                ear = self.next(next);
                stop = ear;
                continue;
            }
            ear = next;
            if ear == stop {
                if pass == 0 {
                    let again = self.filter(ear, NONE);
                    self.slice(again, 1)?;
                } else if pass == 1 {
                    let start = self.filter(ear, NONE);
                    ear = self.cure(start);
                    self.slice(ear, 2)?;
                } else if pass == 2 {
                    self.split_and_slice(ear)?;
                }
                break;
            }
        }
        self.depth -= 1;
        Ok(())
    }

    fn bounds(&self, a: N, b: N, c: N) -> [f64; 4] {
        let (a, b, c) = (self.at(a), self.at(b), self.at(c));
        [a[0].min(b[0].min(c[0])), a[1].min(b[1].min(c[1])),
         a[0].max(b[0].max(c[0])), a[1].max(b[1].max(c[1]))]
    }

    /// Point `p` stands in the way of the ear a, b, c.
    fn blocks(&self, p: N, a: N, b: N, c: N, r: &[f64; 4]) -> bool {
        let q = self.at(p);
        r[0] <= q[0] && q[0] <= r[2] && r[1] <= q[1] && q[1] <= r[3]
            && in_triangle(self.at(a), self.at(b), self.at(c), q)
            && self.area(self.prev(p), p, self.next(p)) >= 0.0
    }

    fn is_ear(&self, b: N) -> bool {
        let (a, c) = (self.prev(b), self.next(b));
        if self.area(a, b, c) >= 0.0 { return false; }
        let r = self.bounds(a, b, c);
        let mut p = self.next(c);
        while p != a {
            if self.blocks(p, a, b, c, &r) { return false; }
            p = self.next(p);
        }
        true
    }

    fn is_ear_hashed(&self, b: N) -> Res<bool> {
        let (a, c) = (self.prev(b), self.next(b));
        if self.area(a, b, c) >= 0.0 { return Ok(false); }
        let r = self.bounds(a, b, c);
        let (low, high) = (self.z_order(r[0], r[1])?, self.z_order(r[2], r[3])?);
        let (mut p, mut n) = (self.n[b].prev_z, self.n[b].next_z);
        let in_way = |q: N| q != a && q != c && self.blocks(q, a, b, c, &r);
        while p != NONE && self.n[p].z >= low && n != NONE && self.n[n].z <= high {
            if in_way(p) { return Ok(false); }
            p = self.n[p].prev_z;
            if in_way(n) { return Ok(false); }
            n = self.n[n].next_z;
        }
        while p != NONE && self.n[p].z >= low {
            if in_way(p) { return Ok(false); }
            p = self.n[p].prev_z;
        }
        while n != NONE && self.n[n].z <= high {
            if in_way(n) { return Ok(false); }
            n = self.n[n].next_z;
        }
        Ok(true)
    }

    fn z_order(&self, x: f64, y: f64) -> Res<i32> {
        let spread = |v: f64| -> Res<i32> {
            if v.is_nan() || v.abs() >= 2147483648.0 { return Err(Unsure); }
            let mut v = v as i32;
            v = (v | v.wrapping_shl(8)) & 0x00FF00FF;
            v = (v | v.wrapping_shl(4)) & 0x0F0F0F0F;
            v = (v | v.wrapping_shl(2)) & 0x33333333;
            Ok((v | v.wrapping_shl(1)) & 0x55555555)
        };
        Ok(spread((x - self.min[0]) * self.inv)?
            | spread((y - self.min[1]) * self.inv)?.wrapping_shl(1))
    }

    fn index(&mut self, start: N) -> Res<()> {
        let mut p = start;
        loop {
            if self.n[p].z == 0 { self.n[p].z = self.z_order(self.n[p].x, self.n[p].y)?; }
            self.n[p].prev_z = self.n[p].prev;
            self.n[p].next_z = self.n[p].next;
            p = self.next(p);
            if p == start { break; }
        }
        let before = self.n[p].prev_z;
        self.n[before].next_z = NONE;
        self.n[p].prev_z = NONE;
        self.sort(p);
        Ok(())
    }

    /// Simon Tatham's merge sort of a linked list.
    fn sort(&mut self, mut head: N) {
        let mut size = 1usize;
        loop {
            let mut p = head;
            head = NONE;
            let mut tail = NONE;
            let mut merges = 0;
            while p != NONE {
                merges += 1;
                let mut q = p;
                let mut p_size = 0;
                for _ in 0..size {
                    p_size += 1;
                    q = self.n[q].next_z;
                    if q == NONE { break; }
                }
                let mut q_size = size;
                while p_size > 0 || (q_size > 0 && q != NONE) {
                    let e;
                    if p_size != 0 && (q_size == 0 || q == NONE || self.n[p].z <= self.n[q].z) {
                        e = p;
                        p = self.n[p].next_z;
                        p_size -= 1;
                    } else {
                        e = q;
                        q = self.n[q].next_z;
                        q_size -= 1;
                    }
                    if tail != NONE { self.n[tail].next_z = e; } else { head = e; }
                    self.n[e].prev_z = tail;
                    tail = e;
                }
                p = q;
            }
            self.n[tail].next_z = NONE;
            size *= 2;
            if merges <= 1 { break; }
        }
    }

    fn split(&mut self, a: N, b: N) -> N {
        let (a2, b2) = (self.node(self.n[a].i, self.at(a)), self.node(self.n[b].i, self.at(b)));
        let (an, bp) = (self.next(a), self.prev(b));
        self.n[a].next = b;
        self.n[b].prev = a;
        self.n[a2].next = an;
        self.n[an].prev = a2;
        self.n[b2].next = a2;
        self.n[a2].prev = b2;
        self.n[bp].next = b2;
        self.n[b2].prev = bp;
        b2
    }

    fn on_segment(&self, p: N, q: N, r: N) -> bool {
        let (p, q, r) = (self.at(p), self.at(q), self.at(r));
        p[0].max(r[0]) >= q[0] && q[0] >= p[0].min(r[0])
            && p[1].max(r[1]) >= q[1] && q[1] >= p[1].min(r[1])
    }

    fn cross(&self, p1: N, q1: N, p2: N, q2: N) -> bool {
        let o1 = sign(self.area(p1, q1, p2));
        let o2 = sign(self.area(p1, q1, q2));
        let o3 = sign(self.area(p2, q2, p1));
        let o4 = sign(self.area(p2, q2, q1));
        (o1 != o2 && o3 != o4)
            || (o1 == 0 && self.on_segment(p1, p2, q1))
            || (o2 == 0 && self.on_segment(p1, q2, q1))
            || (o3 == 0 && self.on_segment(p2, p1, q2))
            || (o4 == 0 && self.on_segment(p2, q1, q2))
    }

    fn cure(&mut self, mut start: N) -> N {
        let mut p = start;
        loop {
            let next = self.next(p);
            let (a, b) = (self.prev(p), self.next(next));
            if !self.same(a, b) && self.cross(a, p, next, b)
                && self.locally_inside(a, b) && self.locally_inside(b, a) {
                self.triangle(a, p, b);
                self.remove(p);
                let next = self.next(p);
                self.remove(next);
                p = b;
                start = b;
            }
            p = self.next(p);
            if p == start { break; }
        }
        self.filter(p, NONE)
    }

    fn split_and_slice(&mut self, start: N) -> Res<()> {
        let mut a = start;
        loop {
            let mut b = self.next(self.next(a));
            while b != self.prev(a) {
                if self.n[a].i != self.n[b].i && self.diagonal(a, b) {
                    let c = self.split(a, b);
                    let a = self.filter(a, self.next(a));
                    let c = self.filter(c, self.next(c));
                    self.slice(a, 0)?;
                    return self.slice(c, 0);
                }
                b = self.next(b);
            }
            a = self.next(a);
            if a == start { break; }
        }
        Ok(())
    }

    fn diagonal(&self, a: N, b: N) -> bool {
        let i = |p: N| self.n[p].i;
        i(self.next(a)) != i(b) && i(self.prev(a)) != i(b) && !self.crosses(a, b)
            && ((self.locally_inside(a, b) && self.locally_inside(b, a)
                 && self.middle_inside(a, b)
                 && (self.area(self.prev(a), a, self.prev(b)) != 0.0
                     || self.area(a, self.prev(b), b) != 0.0))
                || (self.same(a, b) && self.area(self.prev(a), a, self.next(a)) > 0.0
                    && self.area(self.prev(b), b, self.next(b)) > 0.0))
    }

    fn crosses(&self, a: N, b: N) -> bool {
        let (ia, ib) = (self.n[a].i, self.n[b].i);
        let mut p = a;
        loop {
            let next = self.next(p);
            let (i, j) = (self.n[p].i, self.n[next].i);
            if i != ia && j != ia && i != ib && j != ib && self.cross(p, next, a, b) {
                return true;
            }
            p = next;
            if p == a { return false; }
        }
    }

    fn locally_inside(&self, a: N, b: N) -> bool {
        let (prev, next) = (self.prev(a), self.next(a));
        if self.area(prev, a, next) < 0.0 {
            self.area(a, b, next) >= 0.0 && self.area(a, prev, b) >= 0.0
        } else {
            self.area(a, b, prev) < 0.0 || self.area(a, next, b) < 0.0
        }
    }

    fn middle_inside(&self, a: N, b: N) -> bool {
        let (qa, qb) = (self.at(a), self.at(b));
        let (px, py) = ((qa[0] + qb[0]) / 2.0, (qa[1] + qb[1]) / 2.0);
        let mut inside = false;
        let mut p = a;
        loop {
            let (u, v) = (self.at(p), self.at(self.next(p)));
            if (u[1] > py) != (v[1] > py) && v[1] != u[1]
                && px < (v[0] - u[0]) * (py - u[1]) / (v[1] - u[1]) + u[0] {
                inside = !inside;
            }
            p = self.next(p);
            if p == a { return inside; }
        }
    }

    fn leftmost(&self, start: N) -> N {
        let (mut p, mut found) = (start, start);
        loop {
            let (u, v) = (self.at(p), self.at(found));
            if u[0] < v[0] || (u[0] == v[0] && u[1] < v[1]) { found = p; }
            p = self.next(p);
            if p == start { return found; }
        }
    }

    fn bridge(&self, hole: N, outer: N) -> N {
        let [hx, hy] = self.at(hole);
        let mut qx = f64::NEG_INFINITY;
        let mut m = NONE;
        let mut p = outer;
        loop {
            let next = self.next(p);
            let (u, v) = (self.at(p), self.at(next));
            if u[1] >= hy && hy >= v[1] && v[1] != u[1] {
                let x = u[0] + (hy - u[1]) * (v[0] - u[0]) / (v[1] - u[1]);
                if hx >= x && x > qx {
                    qx = x;
                    m = if u[0] < v[0] { p } else { next };
                    if x == hx { return m; }
                }
            }
            p = next;
            if p == outer { break; }
        }
        if m == NONE { return NONE; }
        let stop = m;
        let [mx, my] = self.at(m);
        let mut least = f64::INFINITY;
        let left = [if hy < my { hx } else { qx }, hy];
        let right = [if hy < my { qx } else { hx }, hy];
        p = m;
        loop {
            let q = self.at(p);
            if hx >= q[0] && q[0] >= mx && hx != q[0] && in_triangle(left, [mx, my], right, q) {
                let tan = (hy - q[1]).abs() / (hx - q[0]);
                let best = self.at(m);
                if self.locally_inside(p, hole) && (tan < least || (tan == least
                    && (q[0] > best[0] || (q[0] == best[0] && self.sector(m, p))))) {
                    m = p;
                    least = tan;
                }
            }
            p = self.next(p);
            if p == stop { return m; }
        }
    }

    fn sector(&self, m: N, p: N) -> bool {
        self.area(self.prev(m), m, self.prev(p)) < 0.0
            && self.area(self.next(p), m, self.next(m)) < 0.0
    }
}

/// The triangles of one exterior (`rings[0]`) and its holes, appended to `out`.
fn earcut(rings: &[Vec<V>], out: &mut Vec<f64>) -> Res<()> {
    let exterior = &rings[0];
    let count: usize = rings.iter().map(Vec::len).sum();
    let mut ear = Ear { n: Vec::with_capacity(count + 2 * rings.len()), out,
                        min: [0.0; 2], inv: 0.0, depth: 0 };
    let mut outer = ear.linked(exterior, 0, true);
    if outer == NONE || ear.next(outer) == ear.prev(outer) { return Ok(()); }
    let mut start = exterior.len() as i32;
    let mut queue = Vec::new();
    for hole in &rings[1..] {
        let list = ear.linked(hole, start, false);
        if list == ear.next(list) { ear.n[list].steiner = true; }
        start += hole.len() as i32;
        queue.push(ear.leftmost(list));
    }
    queue.sort_by(|&a, &b| {
        let (a, b) = (ear.at(a), ear.at(b));
        a.partial_cmp(&b).unwrap_or(std::cmp::Ordering::Equal)
    });
    for hole in queue {
        let bridge = ear.bridge(hole, outer);
        if bridge == NONE { continue; }
        let back = ear.split(bridge, hole);
        ear.filter(back, ear.next(back));
        outer = ear.filter(bridge, ear.next(bridge));
    }
    if exterior.len() > 80 {
        let b = boxed(exterior);
        ear.min = [b[0], b[1]];
        let size = (b[2] - b[0]).max(b[3] - b[1]);
        ear.inv = if size != 0.0 { 32767.0 / size } else { 0.0 };
    }
    ear.slice(outer, 0)
}

// -- what Python calls ---------------------------------------------------------

/// The numbers of a contiguous array of `T`, while `held` lives.
struct Held(Buffer);

impl Held {
    unsafe fn new(o: P, format: &std::ffi::CStr, size: isize) -> Res<Held> {
        let mut view = Buffer::empty();
        if PyObject_GetBuffer(o, &mut view, 0x38 | 0x4) < 0 {
            PyErr_Clear();
            return Err(Unsure);
        }
        let held = Held(view);
        if held.0.format.is_null() || std::ffi::CStr::from_ptr(held.0.format) != format
            || held.0.itemsize != size { return Err(Unsure); }
        Ok(held)
    }
    unsafe fn slice<T>(&self) -> &[T] {
        if self.0.len == 0 { return &[]; }
        std::slice::from_raw_parts(self.0.buf as *const T,
                                   self.0.len as usize / std::mem::size_of::<T>())
    }
}

impl Drop for Held {
    fn drop(&mut self) { unsafe { PyBuffer_Release(&mut self.0) } }
}

/// The path `i` of a tuple of vertices, commands, vertices, commands...
unsafe fn path(paths: P, i: isize) -> Res<(Held, Held)> {
    let points = Held::new(PyTuple_GetItem(paths, i), c"d", 8)?;
    let commands = Held::new(PyTuple_GetItem(paths, i + 1), c"b", 1)?;
    if !points.slice::<f64>().iter().all(|v| v.is_finite()) { return Err(Unsure); }
    Ok((points, commands))
}

unsafe fn as_bytes(v: &[f64]) -> P {
    PyBytes_FromStringAndSize(v.as_ptr() as *const c_char, v.len() as isize * 8)
}

/// Bytes of vertices past which the interpreter is given back meanwhile.
const LONG: isize = 32_000;

/// Fill the outlines of `paths`: (triangles as bytes of x, y doubles, the sum
/// `heights` grown by the height of each exterior, how many those are), or
/// False: Python's turn. NULL with an exception.
///
/// # Safety
/// Called with the GIL held (ctypes.PyDLL).
#[no_mangle]
pub unsafe extern "C" fn ingecad_fill_paths(paths: P, distance: f64, heights: f64) -> P {
    let work = |held: &[(Held, Held)]| -> Res<(Vec<f64>, f64, usize)> {
        let mut all = Vec::new();
        for (points, commands) in held {
            rings(points.slice(), commands.slice(), distance, &mut all)?;
        }
        let mut sum = heights;
        let groups = nest(all);
        let mut out = Vec::new();
        for group in &groups {
            let b = boxed(&group[0]);
            sum += b[3] - b[1];
        }
        for group in &groups { earcut(group, &mut out)?; }
        Ok((out, sum, groups.len()))
    };
    let run = || -> Res<(Vec<f64>, f64, usize)> {
        let held = (0..PyTuple_Size(paths)).step_by(2).map(|i| path(paths, i))
            .collect::<Res<Vec<_>>>()?;
        // a hatch of thousands of islands takes its time: the window goes on
        if held.iter().map(|(p, _)| p.0.len).sum::<isize>() < LONG { return work(&held); }
        let state = PyEval_SaveThread();
        let done = work(&held);
        PyEval_RestoreThread(state);
        done
    };
    let Ok((out, sum, count)) = run() else { return PyBool_FromLong(0) };
    let answer = PyTuple_New(3);
    if answer.is_null() { return answer; }
    let parts = [as_bytes(&out), PyFloat_FromDouble(sum), PyLong_FromLongLong(count as i64)];
    for (i, part) in parts.into_iter().enumerate() {
        if part.is_null() || PyTuple_SetItem(answer, i as isize, part) < 0 {
            Py_DecRef(answer);
            return std::ptr::null_mut();
        }
    }
    answer
}

/// The segments of one path (vertices, commands) as bytes of x0 y0 x1 y1
/// doubles, or False: Python's turn.
///
/// # Safety
/// Called with the GIL held (ctypes.PyDLL).
#[no_mangle]
pub unsafe extern "C" fn ingecad_path_segments(paths: P, distance: f64) -> P {
    let run = || -> Res<Vec<f64>> {
        let (points, commands) = path(paths, 0)?;
        let mut line = Vec::new();
        flatten(points.slice(), commands.slice(), distance, &mut line)?;
        let mut out = Vec::with_capacity(line.len() * 4);
        for pair in line.windows(2) {
            out.extend([pair[0][0], pair[0][1], pair[1][0], pair[1][1]]);
        }
        Ok(out)
    };
    match run() { Ok(out) => as_bytes(&out), Err(Unsure) => PyBool_FromLong(0) }
}

/// Cells of a grid of `div` by `div` over `extents`, and the order that puts
/// the primitives of `per` vertices each cell by cell: `render.batches`.
///
/// # Safety
/// `xy` holds `n * per` points; `cells` and `order` have room for `n`.
#[no_mangle]
pub unsafe extern "C" fn ingecad_grid_order(xy: *const f64, n: usize, per: usize,
                                            extents: *const f64, div: c_int,
                                            cells: *mut i32, order: *mut i64) -> c_int {
    let xy = std::slice::from_raw_parts(xy, n * per * 2);
    let e = std::slice::from_raw_parts(extents, 4);
    let (w, h) = ((e[2] - e[0]).max(1e-12), (e[3] - e[1]).max(1e-12));
    let div_f = div as f64;
    let cells_in: Vec<i32> = xy.chunks_exact(per * 2).map(|p| {
        let cell = |v: f64| -> i32 {
            if v.is_nan() || v.abs() >= 2147483648.0 { return i32::MIN; }
            (v as i32).clamp(0, div - 1)
        };
        let (x, y) = (cell((p[0] - e[0]) / w * div_f), cell((p[1] - e[1]) / h * div_f));
        if x < 0 || y < 0 { i32::MIN } else { y * div + x }
    }).collect();
    if cells_in.contains(&i32::MIN) { return 0; }
    // a counting sort keeps the order inside a cell
    let mut next = vec![0usize; (div * div) as usize + 1];
    for &c in &cells_in { next[c as usize + 1] += 1; }
    for c in 0..(div * div) as usize { next[c + 1] += next[c]; }
    let (cells, order) = (std::slice::from_raw_parts_mut(cells, n),
                          std::slice::from_raw_parts_mut(order, n));
    for (i, &c) in cells_in.iter().enumerate() {
        let at = next[c as usize];
        next[c as usize] += 1;
        cells[at] = c;
        order[at] = i as i64;
    }
    1
}

/// Runs of one owner in the list `owners` taken in `order`: a flat list of
/// owner, first, count; None owns nothing.
///
/// # Safety
/// Called with the GIL held; `order` holds `n` places of the list `owners`.
#[no_mangle]
pub unsafe extern "C" fn ingecad_owner_runs(owners: P, order: *const i64, n: usize,
                                            nobody: P) -> P {
    let order = std::slice::from_raw_parts(order, n);
    let out = PyList_New(0);
    if out.is_null() { return out; }
    let mut i = 0;
    while i < n {
        let owner = PyList_GetItem(owners, order[i] as isize);
        if owner.is_null() { Py_DecRef(out); return owner; }
        let mut j = i + 1;
        while j < n {
            let other = PyList_GetItem(owners, order[j] as isize);
            if other.is_null() { Py_DecRef(out); return other; }
            if other != owner {
                let same = PyObject_RichCompareBool(owner, other, 2);
                if same < 0 { Py_DecRef(out); return std::ptr::null_mut(); }
                if same == 0 { break; }
            }
            j += 1;
        }
        if owner != nobody {
            let (first, count) = (PyLong_FromLongLong(i as i64),
                                  PyLong_FromLongLong((j - i) as i64));
            let bad = PyList_Append(out, owner) < 0 || PyList_Append(out, first) < 0
                || PyList_Append(out, count) < 0;
            Py_DecRef(first);
            Py_DecRef(count);
            if bad { Py_DecRef(out); return std::ptr::null_mut(); }
        }
        i = j;
    }
    out
}
