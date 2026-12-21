"""Undoing a big paste or COPY, and a big ERASE, take the objects out of the
space in one pass. ezdxf's own unlink scans the whole space per object
(``list.remove``): on a 10 000-object plan the undo of an 8000-object paste
froze 1.3 s, half of it there."""
from __future__ import annotations

import ezdxf
import pytest
from ezdxf.entitydb import EntitySpace

from core import actions
from core.commands import History
from core.document import Document


@pytest.fixture
def counted(monkeypatch):
    calls = {"n": 0}
    real = EntitySpace.remove

    def remove(self, entity):
        calls["n"] += 1
        return real(self, entity)

    monkeypatch.setattr(EntitySpace, "remove", remove)
    return calls


def _plan(n=300):
    document = Document(ezdxf.new("R2018"))
    msp = document.modelspace()
    for i in range(n):
        msp.add_line((i, 0), (i, 1))
        msp.add_circle((i, 5), 0.5)
    return document, History(document), msp


def _fingerprint(msp):
    return [(e.dxf.handle, e.dxftype(), e.dxf.owner) for e in msp]


def test_undo_of_a_big_copy_and_paste_puts_the_plan_back_in_one_pass(counted):
    document, history, msp = _plan()
    before = _fingerprint(msp)
    everything = list(msp)

    history.execute(actions.copy_entities(everything, 100.0, 0.0))
    copies = [e for e in msp if e.dxf.handle not in {h for h, *_ in before}]
    assert len(copies) == len(everything)
    counted["n"] = 0
    history.undo()
    assert counted["n"] < 16
    assert _fingerprint(msp) == before
    assert all(not c.is_alive for c in copies)

    history.execute(actions.PasteCommand(everything, 0.0, 50.0))
    counted["n"] = 0
    history.undo()
    assert counted["n"] < 16
    assert _fingerprint(msp) == before

    history.redo()
    assert len(msp) == 2 * len(everything)


def test_a_big_erase_unlinks_in_one_pass_and_undo_keeps_the_handles(counted):
    document, history, msp = _plan()
    before = _fingerprint(msp)
    some = list(msp)[100:500]
    history.execute(actions.EraseCommand(some))
    assert counted["n"] < 16
    assert len(msp) == len(before) - len(some)
    assert all(e.is_alive and e.dxf.owner is None for e in some)
    left = [h for h, *_ in before]
    gone = {e.dxf.handle for e in some}
    assert [e.dxf.handle for e in msp] == [h for h in left if h not in gone]
    history.undo()
    assert sorted(_fingerprint(msp)) == sorted(before)


def test_unlink_many_refuses_an_entity_of_another_space():
    document, history, msp = _plan(20)
    stranger = document.doc.blocks.new("B").add_line((0, 0), (1, 1))
    with pytest.raises(ValueError):
        actions.unlink_many(msp, list(msp) + [stranger])
