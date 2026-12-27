# SPDX-License-Identifier: GPL-3.0-or-later
"""The faster DXF writer writes what ezdxf writes, to the byte."""
import ezdxf
import pytest

from core import document  # noqa: F401 - it installs the writer
from core import dxf_write, encoding, forked


def test_the_writer_is_installed():
    for owner, name, original in dxf_write.ORIGINALS:
        assert getattr(owner, name) is not original


def _drawing(version="R2010", count=60):
    doc = ezdxf.new(version, setup=True)
    msp = doc.modelspace()
    doc.layers.add("CAÑERÍAS", color=3)
    for i in range(count):
        msp.add_line((i, 0.1), (i, 5, 2), dxfattribs={"layer": "CAÑERÍAS"})
        msp.add_circle((i, 3), 0.5, dxfattribs={"color": 256, "lineweight": 50})
        msp.add_lwpolyline([(i, 0), (i + 1, 1, 0.1, 0.2, 0.5), (i, 9)])
        msp.add_text(f"ambiente {i} — ñandú Ω", height=0.25,
                     rotation=30).set_placement((i, 4))
    msp.add_mtext("dos\nlíneas", dxfattribs={"insert": (1, 2)})
    msp.add_hatch(color=2).paths.add_polyline_path([(0, 0), (4, 0), (4, 4)])
    msp.add_spline([(0, 0), (1, 2), (3, 1), (5, 5)])
    msp.add_ellipse((3, 3), major_axis=(2, 0), ratio=0.4)
    msp.add_linear_dim(base=(0, -5), p1=(0, 0), p2=(20, 0)).render()
    block = doc.blocks.new("PUERTA")
    block.add_arc((0, 0), 1, 0, 90)
    block.add_attdef("ID", (0, 0), "x")
    insert = msp.add_blockref("PUERTA", (2, 2), dxfattribs={"xscale": 2})
    insert.add_attrib("ID", "P-1", (2, 2))
    line = msp.add_line((0, 0), (1, 1))
    doc.appids.add("MIO")
    line.set_xdata("MIO", [(1000, "dato"), (1040, 1.5), (1010, (1.0, 2.0, 3.0))])
    line.new_extension_dict().add_xrecord("X").reset([(90, 5), (310, b"\x01\xff")])
    doc.layout("Layout1").add_viewport((5, 5), (8, 8), (0, 0), 10)
    msp.delete_entity(msp[3])
    return doc


def _bytes(doc, path, write):
    from unittest import mock

    # what a save makes up on the spot: the date, a random GUID and the
    # handle of an APPID it registers for the occasion
    if not hasattr(doc, "_next_handle"):
        write(doc, path)                         # adds what the format misses
        doc._next_handle = str(doc.entitydb.handles)
    doc.entitydb.handles.reset(doc._next_handle)
    with mock.patch("ezdxf.document.juliandate", lambda *_: 2460000.5), \
            mock.patch("ezdxf.document.guid", lambda: "{GUID}"), \
            mock.patch("ezdxf.document.Drawing._update_metadata", lambda *_: None):
        write(doc, path)
    return path.read_bytes()


def _as_ezdxf(monkeypatch):
    for owner, name, original in dxf_write.ORIGINALS:
        monkeypatch.setattr(owner, name, original)


WAYS = {
    "dxf": lambda doc, path: doc.saveas(path),
    "for dwg": lambda doc, path: encoding.write_dwg_intermediate(doc, path),
}


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("version", ["R12", "R2000", "R2010", "R2018"])
def test_the_bytes_are_ezdxfs(tmp_path, monkeypatch, version, way):
    doc = _drawing(version if version != "R12" else "R2000")
    if version == "R12":
        doc.dxfversion = "R12"
    fast = _bytes(doc, tmp_path / "fast.dxf", WAYS[way])
    with monkeypatch.context() as slow:
        _as_ezdxf(slow)
        assert fast == _bytes(doc, tmp_path / "slow.dxf", WAYS[way])
    assert len(fast) > 20_000


@pytest.mark.skipif(not forked.available(), reason="needs fork")
@pytest.mark.parametrize("way", WAYS)
def test_several_cores_write_the_same(tmp_path, monkeypatch, way):
    doc = _drawing(count=300)
    alone = _bytes(doc, tmp_path / "alone.dxf", WAYS[way])
    monkeypatch.setattr(dxf_write, "MIN_WEIGHT", 0)
    monkeypatch.setattr(forked, "workers", lambda: 3)
    shared = []
    real = forked.run
    monkeypatch.setattr(forked, "run", lambda work, weights, **k: shared.append(
        (len(weights), real(work, weights, **k))) or shared[-1][1])
    assert _bytes(doc, tmp_path / "forks.dxf", WAYS[way]) == alone
    assert shared[0][0] > 1 and shared[0][1] is not None


@pytest.mark.skipif(not forked.available(), reason="needs fork")
def test_a_worker_that_dies_costs_time_not_the_file(tmp_path, monkeypatch):
    import os

    doc = _drawing(count=300)
    alone = _bytes(doc, tmp_path / "alone.dxf", WAYS["dxf"])
    monkeypatch.setattr(dxf_write, "MIN_WEIGHT", 0)
    monkeypatch.setattr(forked, "workers", lambda: 3)
    me = os.getpid()
    weight = type(doc.modelspace()[0]).export_dxf

    def dies(self, tagwriter):
        if os.getpid() != me:
            os._exit(1)
        weight(self, tagwriter)

    monkeypatch.setattr(type(doc.modelspace()[0]), "export_dxf", dies)
    assert _bytes(doc, tmp_path / "died.dxf", WAYS["dxf"]) == alone


def test_a_line_break_in_a_value_is_still_refused(tmp_path):
    doc = _drawing()
    doc.modelspace()[0].dxf.__dict__["layer"] = "a\nb"
    with pytest.raises(AssertionError):
        doc.saveas(tmp_path / "bad.dxf")


@pytest.mark.skipif(not forked.available(), reason="needs fork")
def test_two_jobs_at_once_do_not_mix(tmp_path):
    """A regen and an automatic save, each on its thread."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(2) as threads:
        one = threads.submit(forked.run, lambda n: ("a", n), [1] * 6, 2)
        two = threads.submit(forked.run, lambda n: ("b", n), [1] * 6, 2)
        assert one.result() == [("a", n) for n in range(6)]
        assert two.result() == [("b", n) for n in range(6)]


def test_a_dimstyle_naming_what_is_not_there_does_not_stop_the_save(tmp_path):
    doc = _drawing()
    style = doc.dimstyles.get("EZDXF")
    style.dxf.__dict__.update(dimblk="2E1E", dimltex1="GONE", dimtxsty="LOST")
    doc.saveas(tmp_path / "s.dxf")
    assert style.dxf.dimblk == "2E1E"               # the drawing is not touched
    back = ezdxf.readfile(tmp_path / "s.dxf").dimstyles.get("EZDXF")
    assert back.dxf.get("dimblk") in (None, "") and len(back.doc.modelspace()) > 200
