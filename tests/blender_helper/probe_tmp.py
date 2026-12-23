"""Temporary G1 probe for PR 680; never merged. Made-up shapes only."""
import json
import os
import struct
import sys
import time
from collections import Counter

sys.path.insert(0, "/opt/sqag-helper")
sys.path.insert(0, "/repo")
import bpy  # noqa: E402
import convert  # noqa: E402

SEEN = {}

_drawn_init = convert.Drawn.__init__


def _record_drawn(self):
    _drawn_init(self)
    SEEN["drawn"] = self


convert.Drawn.__init__ = _record_drawn
_left = convert.ExportAsDrawn.left_something_out


def _record_left(self):
    SEEN["export"] = self
    return _left(self)


convert.ExportAsDrawn.left_something_out = _record_left
convert.render_views = lambda *a: None


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return bpy.context.scene


def box(name, size=1.0, at=(0, 0, 0)):
    h = size / 2
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(x, y, z) for x in (-h, h) for y in (-h, h) for z in (-h, h)], [],
                     [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    obj = bpy.data.objects.new(name, mesh)
    obj.location = at
    return obj


def placing(name, source, at=(0, 0, 0)):
    e = bpy.data.objects.new(name, None)
    e.instance_type, e.instance_collection, e.location = "COLLECTION", source, at
    return e


def text(name):
    t = bpy.data.objects.new(name, bpy.data.curves.new(name, "FONT"))
    t.data.body, t.data.extrude = "AB", 0.05
    return t


def bevelled(name):
    line = bpy.data.curves.new(name, "CURVE")
    line.dimensions, line.bevel_depth = "3D", 0.05
    points = line.splines.new("POLY").points
    points.add(1)
    points[0].co, points[1].co = (0.0, 0.0, 0.0, 1.0), (2.0, 0.0, 0.0, 1.0)
    return bpy.data.objects.new(name, line)


def in_copy(s, part, shown=False):
    c = bpy.data.collections.new("c")
    c.objects.link(part)
    c.objects.link(box("floor", 0.5, (0, 0, -1)))
    if shown:
        s.collection.children.link(c)
    s.collection.objects.link(placing("E", c, (10, 0, 0)))


def text_in_copy(s):
    in_copy(s, text("sign"))


def text_in_copy_shown(s):
    in_copy(s, text("sign"), shown=True)


def curve_in_copy(s):
    in_copy(s, bevelled("rail"))


def text_scene(s):  # control
    s.collection.objects.link(text("sign"))


def mesh_in_copy(s):  # control
    in_copy(s, box("part"))


def copied_plant(shown):
    def build(s):
        c = bpy.data.collections.new("plants")
        plant, leaf = box("plant", 0.5), box("leaf", 0.1, (0, 0, 3))
        c.objects.link(plant)
        s.collection.objects.link(leaf)
        if shown:
            s.collection.children.link(c)
        s.collection.objects.link(placing("E", c, (10, 0, 0)))
        plant.modifiers.new("leaves", "PARTICLE_SYSTEM")
        settings = plant.particle_systems[0].settings
        settings.type, settings.count, settings.render_type, settings.instance_object = "HAIR", 3, "OBJECT", leaf
    build.__name__ = f"plant_in_copy_shown_{shown}"
    return build


def copied_verts(shown):
    def build(s):
        c = bpy.data.collections.new("hosts")
        host, kid = box("host", 1.0), box("kid", 0.1)
        host.instance_type, kid.parent = "VERTS", host
        c.objects.link(host)
        c.objects.link(kid)
        if shown:
            s.collection.children.link(c)
        s.collection.objects.link(placing("E", c, (10, 0, 0)))
    build.__name__ = f"verts_in_copy_shown_{shown}"
    return build


def text_on_verts(s):
    host, kid = box("host", 1.0), text("sign")
    host.instance_type, kid.parent = "VERTS", host
    s.collection.objects.link(host)
    s.collection.objects.link(kid)


def empty_hair(s):
    s.collection.objects.link(bpy.data.objects.new("nohair", bpy.data.hair_curves.new("nohair")))
    s.collection.objects.link(box("floor", 0.5, (5, 5, 5)))


def empty_points(s):
    s.collection.objects.link(bpy.data.objects.new("nopoints", bpy.data.pointclouds.new("nopoints")))
    s.collection.objects.link(box("floor", 0.5, (5, 5, 5)))


def cube_nodes(s, obj):
    tree = bpy.data.node_groups.new("n", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    add, link = tree.nodes.new, tree.links.new
    row, placed, cube = add("GeometryNodeMeshLine"), add("GeometryNodeInstanceOnPoints"), add("GeometryNodeMeshCube")
    row.inputs["Count"].default_value = 3
    cube.inputs["Size"].default_value = (0.2, 0.2, 0.2)
    link(row.outputs[0], placed.inputs["Points"])
    link(cube.outputs[0], placed.inputs["Instance"])
    link(placed.outputs[0], add("NodeGroupOutput").inputs[0])
    obj.modifiers.new("n", "NODES").node_group = tree
    s.collection.objects.link(obj)


def text_only_copies(s):
    cube_nodes(s, text("sign"))


def curve_only_copies(s):
    cube_nodes(s, bevelled("rail"))


def run(build, scale):
    s = fresh()
    s.unit_settings.system, s.unit_settings.scale_length = "METRIC", scale
    build(s)
    bpy.ops.wm.save_as_mainfile(filepath="/tmp/p.blend")
    sys.argv = ["b", "--", "blend", "/tmp/p.blend", "/tmp/o", "2", "1048576"]
    SEEN.clear()
    try:
        convert.main()
    except BaseException as error:
        print("PROBE", build.__name__, scale, "FAILED", type(error).__name__, str(error)[:300])
        return
    f = json.load(open("/tmp/o/facts.json"))
    raw = open("/tmp/o/model.glb", "rb").read()
    doc = json.loads(raw[20:20 + struct.unpack("<I", raw[12:16])[0]])
    from webapp.model_intake import read_glb
    b = read_glb(raw)[0]
    size = [round(b[1][i] - b[0][i], 3) for i in (0, 2, 1)] if b else None
    shapes = {f"{o.name}/{d.name}": n for (o, d), n in SEEN["drawn"].shapes.items()}
    exported = {f"{o.name}/{d.name}": n for (o, d), n in SEEN["export"]._exported.items()}
    added = {o.name: len(v) for o, v in SEEN["drawn"].added.items()}
    print("PROBE", build.__name__, scale, "notes", f["notes"], "facts", f["size"], "glb", size,
          "glb_meshes", dict(Counter(n.get("name") for n in doc["nodes"] if "mesh" in n)))
    print("PROBE   drawn.shapes", shapes, "exported", exported, "added", added)
    dg = bpy.context.evaluated_depsgraph_get()
    print("PROBE   raw", [(i.object.type, i.object.original.name, i.is_instance, tuple(i.persistent_id[:3]))
                         for i in dg.object_instances][:14])


os.makedirs("/tmp/o", exist_ok=True)
for build in (text_in_copy, text_in_copy_shown, curve_in_copy, copied_plant(False), copied_plant(True), copied_verts(False),
              copied_verts(True), text_on_verts, empty_hair, empty_points, text_only_copies, curve_only_copies):
    run(build, 1.0)
run(text_in_copy_shown, 0.01)
