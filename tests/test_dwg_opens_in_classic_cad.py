# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""What made the classic CAD refuse, or complain about, a DWG we had saved.

Judged in the classic CAD itself on real drawings (2026-12-28): a building
plan with parametric constraints did not open at all, and every numbered
block, associative hatch and true-colour layer was an error of its AUDIT."""
import ezdxf
import pytest
from ezdxf.entities import DXFClass
from ezdxf.lldxf.tags import Tags
from ezdxf.lldxf.types import dxftag

from core.document import Document
from core.encoding import write_dwg_intermediate
from formats.dwg_bridge import find_dwg2dxf, find_dxf2dwg, load_dwg

needs_libredwg = pytest.mark.skipif(
    find_dxf2dwg() is None or find_dwg2dxf() is None,
    reason="LibreDWG not available")


def _records(path):
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    out = []
    for i in range(0, len(lines) - 1, 2):
        pair = (int(lines[i]), lines[i + 1].strip())
        if pair[0] == 0:
            out.append([])
        out[-1].append(pair) if out else None
    return out


def _raw_object(doc, kind, owner, *tags):
    """An object of a class ezdxf only carries, as it comes from a file."""
    from ezdxf.entities import factory
    from ezdxf.lldxf.extendedtags import ExtendedTags

    handle = doc.entitydb.next_handle()
    entity = factory.load(ExtendedTags(Tags(
        [dxftag(0, kind), dxftag(5, handle), dxftag(330, owner)]
        + [dxftag(*t) for t in tags])), doc)
    doc.entitydb.add(entity)
    doc.objects.add_object(entity)
    return entity


def _with_constraints():
    doc = Document.new().doc
    line = doc.modelspace().add_line((0, 0), (10, 0))
    outer = doc.objects.add_dictionary(owner=doc.rootdict.dxf.handle)
    doc.rootdict["ACAD_ASSOCNETWORK"] = outer
    network = _raw_object(doc, "ACDBASSOCNETWORK", outer.dxf.handle,
                          (100, "AcDbAssocAction"), (90, 2))
    outer["ACAD_ASSOCNETWORK"] = network
    dependency = _raw_object(doc, "ACDBASSOCGEOMDEPENDENCY",
                             network.dxf.handle,
                             (100, "AcDbAssocDependency"), (90, 2))
    line.append_reactor_handle(dependency.dxf.handle)
    line.append_reactor_handle(doc.rootdict.dxf.handle)
    return doc, line, outer, network, dependency


def test_constraints_stay_out_of_the_file_and_in_the_drawing(tmp_path):
    doc, line, outer, network, dependency = _with_constraints()
    objects = [o.dxf.handle for o in doc.objects]
    reactors = line.get_reactors()

    out = tmp_path / "s.dxf"
    write_dwg_intermediate(doc, out)

    records = _records(out)
    assert not [r for r in records if r[0][1].startswith("ACDBASSOC")]
    # nothing in the file names them either, nor the dictionary they emptied
    gone = {o.dxf.handle for o in (outer, network, dependency)}
    assert not [(r[0], p) for r in records for p in r if p[1] in gone]
    written = next(r for r in records if r[0][1] == "LINE")
    assert (330, doc.rootdict.dxf.handle) in written      # its other reactor
    # the caller's drawing did not notice
    assert [o.dxf.handle for o in doc.objects] == objects
    assert doc.rootdict["ACAD_ASSOCNETWORK"] is outer
    assert outer["ACAD_ASSOCNETWORK"] is network
    assert line.get_reactors() == reactors


@pytest.mark.parametrize("colour, sign", [(256, 1), (-256, -1)])
def test_a_true_colour_layer_gets_a_colour_of_the_palette(
        tmp_path, colour, sign):
    doc = Document.new().doc
    doc.layers.add("HATCH", color=177).rgb = (255, 0, 0)
    # as LibreDWG hands it over: only a file can say it, ezdxf corrects it
    # when assigned
    given = tmp_path / "given.dxf"
    doc.saveas(given)
    text = given.read_text(encoding="utf-8")
    assert text.count("\n 62\n177\n") == 1
    given.write_text(text.replace("\n 62\n177\n", f"\n 62\n{colour}\n"),
                     encoding="utf-8")
    doc = ezdxf.readfile(given)
    layer = doc.layers.get("HATCH")
    assert layer.dxf.color == colour

    out = tmp_path / "s.dxf"
    write_dwg_intermediate(doc, out)

    written = next(r for r in _records(out)
                   if r[0][1] == "LAYER" and (2, "HATCH") in r)
    assert (62, str(sign)) in written                     # 1: red
    assert layer.dxf.color == colour and layer.rgb == (255, 0, 0)


@needs_libredwg
def test_a_numbered_block_is_flagged_anonymous(tmp_path):
    document = Document.new()
    doc = document.doc
    block = doc.blocks.new("*D12")
    block.add_line((0, 0), (1, 0))
    doc.blocks.new("DOOR").add_line((0, 0), (1, 0))
    doc.modelspace().add_blockref("*D12", (0, 0))
    doc.modelspace().add_blockref("DOOR", (5, 0))
    path = tmp_path / "s.dwg"
    document.save_as(path)

    loaded = load_dwg(path)
    back = getattr(loaded, "doc", loaded)
    assert back.blocks.get("*D12").block.dxf.flags & 1
    assert not back.blocks.get("DOOR").block.dxf.flags & 1
    assert [i.dxf.name for i in back.modelspace().query("INSERT")] == [
        "*D12", "DOOR"]
    assert len(back.blocks.get("*D12")) == 1


@needs_libredwg
def test_a_dynamic_block_grip_keeps_its_place(tmp_path):
    document = Document.new()
    doc = document.doc
    doc.classes.register(DXFClass.new(doc=doc, dxfattribs={
        "name": "BLOCKVISIBILITYGRIP",
        "cpp_class_name": "AcDbBlockVisibilityGrip",
        "app_name": "ObjectDBX Classes",
        "flags": 1153, "was_a_proxy": 0, "is_an_entity": 0}))
    _raw_object(
        doc, "BLOCKVISIBILITYGRIP", doc.rootdict.dxf.handle,
        (100, "AcDbEvalExpr"), (90, 2), (98, 33), (99, 197),
        (100, "AcDbBlockElement"), (300, "Grip"), (98, 33), (99, 197),
        (1071, 0),
        (100, "AcDbBlockGrip"), (91, 3), (92, 4),
        (1010, (1.5, -2.5, 0.0)), (280, 0), (93, -1),
        (100, "AcDbBlockVisibilityGrip"))
    path = tmp_path / "s.dwg"
    document.save_as(path)

    loaded = load_dwg(path)
    back = getattr(loaded, "doc", loaded)
    grips = [o for o in back.objects if o.dxftype() == "BLOCKVISIBILITYGRIP"]
    assert len(grips) == 1
    tags = [(t.code, t.value) for sub in grips[0].xtags.subclasses for t in sub]
    place = [v for c, v in tags if c in (1010, 1020, 1030)]
    flat = [n for v in place for n in (v if hasattr(v, "__iter__") else (v,))]
    assert flat[:2] == [1.5, -2.5]
    assert grips[0].xdata is None or not grips[0].xdata.data


def _with_a_leader():
    from ezdxf.math import Vec2

    doc = ezdxf.new("R2018", setup=True)
    builder = doc.modelspace().add_multileader_mtext("Standard")
    builder.set_content("VALVE")
    builder.add_leader_line(ezdxf.render.mleader.ConnectionSide.left,
                            [Vec2(-20, -10)])
    builder.build(insert=Vec2(0, 0))
    leader = doc.modelspace().query("MULTILEADER").first
    leader.context.mtext.rotation = 3.5                    # radians
    leader.dxf.scale = 2.0
    leader.dxf.text_attachment_point = 3
    return doc, leader


def test_a_leader_states_its_version_and_keeps_its_last_fields(tmp_path):
    """Without the version the classic CAD never finished opening the file."""
    doc, leader = _with_a_leader()
    out = tmp_path / "inter.dxf"
    write_dwg_intermediate(doc, out)

    (tags,) = [r for r in _records(out) if r[0] == (0, "MULTILEADER")]
    assert (1001, "ACAD_MLEADERVER") in tags and (1070, "2") in tags
    assert (45, "2.0") in tags and (179, "3") in tags
    assert not leader.has_xdata("ACAD_MLEADERVER")         # the drawing's own


@needs_libredwg
def test_a_leader_comes_back_from_the_dwg_as_it_was(tmp_path):
    doc, leader = _with_a_leader()
    drawing = Document(doc)
    path = tmp_path / "leader.dwg"
    drawing.save_as(path)

    back = load_dwg(path).doc.modelspace().query("MULTILEADER").first
    assert back.context.mtext.rotation == pytest.approx(3.5)
    assert back.dxf.scale == pytest.approx(2.0)
    assert back.dxf.text_attachment_point == 3


def _saved_and_back(doc, path):
    doc.modelspace().add_line((0, 0), (10, 0))     # (nobody opens an empty one)
    Document(doc).save_as(path)
    return load_dwg(path).doc


@needs_libredwg
def test_a_linetype_keeps_the_shape_file_it_draws_with(tmp_path):
    """A shape file is a text style with no name; without it the linetype
    points at nothing and the classic CAD refuses the drawing."""
    doc = ezdxf.new("R2018", setup=True)
    shapes = doc.styles.add_shx("ltypeshp.shx")
    fence = doc.linetypes.add(
        "FENCE", 'A,.25,-.1,[132,ltypeshp.shx,x=-.1,s=.1],-.1,1', length=1.45)
    assert (340, shapes.dxf.handle) in fence.pattern_tags.tags

    back = _saved_and_back(doc, tmp_path / "fence.dwg")
    style = back.styles.find_shx("ltypeshp.shx")
    assert style is not None and style.dxf.flags & 1
    used = [t.value for t in back.linetypes.get("FENCE").pattern_tags.tags
            if t.code == 340]
    assert used == [style.dxf.handle]


@needs_libredwg
def test_a_vertical_text_style_stays_vertical(tmp_path):
    doc = ezdxf.new("R2018")
    doc.styles.add("DOWN", font="txt.shx", dxfattribs={"flags": 4})
    back = _saved_and_back(doc, tmp_path / "vertical.dwg")
    assert back.styles.get("DOWN").dxf.flags & 5 == 4


@needs_libredwg
def test_a_field_keeps_its_value(tmp_path):
    """The layout a DWG of 2007 or later comes in: the children first."""
    doc = ezdxf.new("R2018")
    end = [(94, 0), (300, ""), (302, ""), (304, "ACVALUE_END")]
    _raw_object(
        doc, "FIELD", doc.rootdict.dxf.handle, (100, "AcDbField"),
        (1, "AcVar"), (2, "\\AcVar ctab"), (90, 0), (97, 0), (91, 63),
        (92, 0), (94, 59), (95, 2), (96, 0), (300, ""),
        (93, 2), (6, "Variable"), (93, 2), (90, 4), (1, "ctab"), *end,
        (6, "Number"), (93, 2), (90, 1), (91, 7), *end,
        (7, "ACFD_FIELD_VALUE"), (93, 4), (90, 4), (1, "PC-03"), *end,
        (301, "PC-03"), (98, 5))
    cls = DXFClass.new(doc=doc)
    cls.update_dxf_attribs({
        "name": "FIELD", "cpp_class_name": "AcDbField",
        "app_name": "ObjectDBX Classes", "flags": 1152,
        "was_a_proxy": 0, "is_an_entity": 0})
    doc.classes.register(cls)

    back = _saved_and_back(doc, tmp_path / "field.dwg")
    (field,) = [o for o in back.objects if o.dxftype() == "FIELD"]
    tags = [(t.code, t.value) for t in field.xtags.subclasses[-1]]
    assert tags.count((1, "PC-03")) == 1 and (1, "ctab") in tags
    assert (91, 7) in tags and (301, "PC-03") in tags


@needs_libredwg
def test_a_record_keeps_all_its_data(tmp_path):
    """Only the first 280 of an XRECORD is its own flag. The classic CAD
    keeps the schemas of its data store in records full of them, and refuses
    the drawing when they come back short."""
    doc = ezdxf.new("R2018")
    line = doc.modelspace().add_line((0, 0), (1, 1))
    handle = line.dxf.handle
    record = doc.rootdict.add_xrecord("SCHEMA")
    data = [(1, "AcDbDs::Schema"), (102, "{ATTRRECORD"), (2, "AcDbDs::ID"),
            (280, 10), (91, 8), (331, handle), (330, handle), (280, 0),
            (102, "ATTRRECORD}"), (300, "x" * 255), (1070, 3)]
    record.reset(data)

    back = _saved_and_back(doc, tmp_path / "record.dwg")
    tags = [(t.code, t.value) for t in back.rootdict["SCHEMA"].tags]
    assert tags == data


def _dwg_log(path) -> str:
    """What the DWG has inside, which its DXF does not always show."""
    import subprocess

    dwgread = find_dxf2dwg().with_name(
        find_dxf2dwg().name.replace("dxf2dwg", "dwgread"))
    if not dwgread.exists():
        pytest.skip("dwgread is not bundled")
    return subprocess.run([str(dwgread), "-v4", str(path)],
                          capture_output=True).stderr.decode("latin-1")


def _object_class(doc, name, cpp_class_name):
    doc.classes.register(DXFClass.new(doc=doc, dxfattribs={
        "name": name, "cpp_class_name": cpp_class_name,
        "app_name": "ObjectDBX Classes",
        "flags": 1153, "was_a_proxy": 0, "is_an_entity": 0}))


@needs_libredwg
def test_a_dynamic_block_keeps_its_parameters(tmp_path):
    """The converter withheld the parameters while the graph, the grips and
    the actions went on naming them: the classic CAD refused the drawing."""
    doc = ezdxf.new("R2018")
    doc.modelspace().add_line((0, 0), (1, 1))
    _object_class(doc, "BLOCKVISIBILITYPARAMETER",
                  "AcDbBlockVisibilityParameter")
    _object_class(doc, "BLOCKGRIPLOCATIONCOMPONENT", "AcDbBlockGripExpr")
    root = doc.rootdict.dxf.handle
    element = [(98, 33), (99, 155), (100, "AcDbBlockElement"),
               (300, "Visibility"), (98, 33), (99, 155), (1071, 0)]
    _raw_object(
        doc, "BLOCKVISIBILITYPARAMETER", root,
        (100, "AcDbEvalExpr"), (90, 1), *element,
        (100, "AcDbBlockParameter"), (280, 1), (281, 0),
        (100, "AcDbBlock1PtParameter"), (1010, (0.25, 0.0, 0.0)),
        (93, 2), (170, 0), (171, 0),
        (100, "AcDbBlockVisibilityParameter"), (281, 1),
        (301, "SIZE"), (302, ""), (91, 0), (93, 0), (92, 1),
        (303, "small"), (94, 0), (95, 0))
    extremes = [1.7976931348623157e308, 2.2250738585072014e-308]
    for node, value in enumerate(extremes, 3):
        _raw_object(
            doc, "BLOCKGRIPLOCATIONCOMPONENT", root,
            (100, "AcDbEvalExpr"), (90, node), (98, 33), (99, 155),
            (1, ""), (70, 40), (40, value),
            (100, "AcDbBlockGripExpr"), (91, 1), (300, "UpdatedX"))

    # twice: what the first saving wrote is what the second one reads
    back = _saved_and_back(doc, tmp_path / "once.dwg")
    back = _saved_and_back(back, tmp_path / "twice.dwg")

    def tags_of(kind):
        return [[(t.code, t.value) for sub in o.xtags.subclasses for t in sub]
                for o in back.objects if o.dxftype() == kind]

    (parameter,) = tags_of("BLOCKVISIBILITYPARAMETER")
    assert [v for c, v in parameter if c == 281] == [0, 1]
    assert (301, "SIZE") in parameter and (303, "small") in parameter
    values = [v for tags in tags_of("BLOCKGRIPLOCATIONCOMPONENT")
              for c, v in tags if c == 40]
    assert values == extremes


def test_the_history_of_a_lost_solid_goes_with_it(tmp_path):
    """A solid of 2013 or later comes without its shape and is not written:
    its history, owned by nothing, made the whole drawing be refused."""
    doc = ezdxf.new("R2018")
    solids = [doc.modelspace().add_3dsolid() for _ in range(2)]
    solids[1].sat = ["700 0 1 0"]
    kept = []
    for solid in solids:
        history = _raw_object(doc, "ACSH_HISTORY_CLASS", solid.dxf.handle,
                              (100, "AcDbShHistory"), (90, 33))
        graph = _raw_object(doc, "ACAD_EVALUATION_GRAPH", history.dxf.handle,
                            (100, "AcDbEvalGraph"), (96, 1))
        step = _raw_object(doc, "ACSH_SPHERE_CLASS", graph.dxf.handle,
                           (100, "AcDbEvalExpr"), (90, 1))
        kept.append({o.dxf.handle for o in (history, graph, step)})

    path = tmp_path / "solid.dxf"
    write_dwg_intermediate(doc, path)
    handles = {v for record in _records(path) for c, v in record if c == 5}
    assert not kept[0] & handles
    assert kept[1] <= handles
    # and the drawing on the screen still has them
    assert kept[0] <= {o.dxf.handle for o in doc.objects}


@needs_libredwg
def test_a_style_names_the_application_of_its_data(tmp_path):
    """The name of a style's TrueType font is data of the application ACAD,
    listed after the styles: it was given a fixed handle, a linetype's in
    some drawings, and the name was lost."""
    doc = ezdxf.new("R2018")
    doc.modelspace().add_line((0, 0), (1, 1))
    style = doc.styles.add("NOTES", font="GOTHIC.TTF")
    style.set_xdata("ACAD", [(1000, "Century Gothic"), (1071, 34)])
    path = tmp_path / "style.dwg"
    back = _saved_and_back(doc, path)
    log = _dwg_log(path)
    owner = doc.appids.get("ACAD").dxf.handle
    assert f"EED[0] handle: 5.1.{owner}" in log
    xdata = back.styles.get("NOTES").get_xdata("ACAD")
    assert (1000, "Century Gothic") in [(t.code, t.value) for t in xdata]


@needs_libredwg
def test_a_scale_action_ends_with_its_unknown_byte(tmp_path):
    """Without that byte the classic CAD refuses the whole drawing. No DXF
    shows it: the records are compared in the DWG itself, by their size."""
    doc = ezdxf.new("R2018")
    doc.modelspace().add_line((0, 0), (1, 1))
    _object_class(doc, "BLOCKSCALEACTION", "AcDbBlockScaleAction")
    _raw_object(
        doc, "BLOCKSCALEACTION", doc.rootdict.dxf.handle,
        (100, "AcDbEvalExpr"), (90, 1), (98, 33), (99, 155),
        (100, "AcDbBlockElement"), (300, "S"), (98, 33), (99, 155), (1071, 0),
        (100, "AcDbBlockAction"), (70, 0), (71, 0), (1010, (0.0, 0.0, 0.0)),
        (100, "AcDbBlockActionWithBasePt"), (92, 1), (93, 1),
        (301, "X"), (302, "Y"), (1011, (0.0, 0.0, 0.0)), (280, 0),
        (1012, (0.0, 0.0, 0.0)),
        (100, "AcDbBlockScaleAction"), (94, 1), (95, 1), (96, 1),
        (303, "Scale"), (304, "XScale"), (305, "YScale"))
    path = tmp_path / "scale.dwg"
    _saved_and_back(doc, path)
    log = _dwg_log(path)
    record = log[log.index("Decode object BLOCKSCALEACTION"):]
    assert "unknown_rc" in record[:record.index("Object number")]
