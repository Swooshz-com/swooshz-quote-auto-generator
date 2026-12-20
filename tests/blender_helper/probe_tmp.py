"""Temporary probe, removed before review."""
import json, sys, struct, os
sys.path.insert(0, "/opt/sqag-helper")
import bpy, convert
from collections import Counter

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

def ball(name, radius, at=(0, 0, 0), resolution=None):
    obj = bpy.data.objects.new(name, bpy.data.metaballs.new(name))
    obj.data.elements.new().radius = radius
    if resolution: obj.data.resolution = resolution
    obj.location = at
    return obj

def placing(name, source, at=(0, 0, 0)):
    e = bpy.data.objects.new(name, None)
    e.instance_type, e.instance_collection, e.location = "COLLECTION", source, at
    return e

def balls(s):
    for i, (r, q) in enumerate(((0.5, None), (0.5, 0.05), (1.0, None), (2.0, None))):
        s.collection.objects.link(ball("ball" + "ABCD"[i], r, (i * 5, 0, 0), q))

def ball_family(s):
    s.collection.objects.link(ball("blob", 2.0)); s.collection.objects.link(ball("blob.001", 2.0, (1, 0, 0)))

def ball_in_copy(s):
    c = bpy.data.collections.new("c"); c.objects.link(ball("inner", 2.0)); c.objects.link(box("part", 1, (0, 0, 2)))
    s.collection.objects.link(placing("E", c, (10, 0, 0)))

def ball_shown_and_copied(s):
    ball_in_copy(s); s.collection.children.link(bpy.data.collections["c"])

def faces(s, kind="FACES"):
    host = box("host", 2.0); host.instance_type = kind; kid = box("kid", 0.2); kid.parent = host
    s.collection.objects.link(host); s.collection.objects.link(kid)

def verts(s): faces(s, "VERTS")

def faces_in_copy(s):
    host = box("host", 2.0); host.instance_type = "FACES"; kid = box("kid", 0.2); kid.parent = host
    c = bpy.data.collections.new("c"); c.objects.link(host); c.objects.link(kid)
    s.collection.objects.link(placing("E", c, (10, 0, 0)))

def child_of_offset_copy(s):
    c = bpy.data.collections.new("c"); c.instance_offset = (3, 0, 0); c.objects.link(box("part"))
    e = placing("E", c, (10, 0, 0)); kid = box("kid"); kid.parent = e; kid.location = (2, 0, 0)
    s.collection.objects.link(e); s.collection.objects.link(kid)

def self_parented(s):
    c = bpy.data.collections.new("c"); s.collection.children.link(c)
    e = placing("E", c, (10, 0, 0)); p = box("part"); p.parent = e; c.objects.link(p); s.collection.objects.link(e)

def particles(s):
    host, kid = box("host", 2.0), box("kid", 0.2, (0, 0, 5))
    s.collection.objects.link(host); s.collection.objects.link(kid)
    host.modifiers.new("p", "PARTICLE_SYSTEM"); st = host.particle_systems[0].settings
    st.type, st.count, st.render_type, st.instance_object = "HAIR", 7, "OBJECT", kid

def curve_text(s):
    t = bpy.data.objects.new("text", bpy.data.curves.new("text", "FONT")); t.data.body = "AB"; s.collection.objects.link(t)

def mirror_about(s):
    a, b = box("a", 1, (2, 0, 0)), bpy.data.objects.new("centre", None)
    m = a.modifiers.new("m", "MIRROR"); m.mirror_object = b
    s.collection.objects.link(a); s.collection.objects.link(b)

convert.render_views = lambda *a: None
os.makedirs("/tmp/o", exist_ok=True)
for scale in (1.0, 0.01):
    for build in (balls, ball_family, ball_in_copy, ball_shown_and_copied, faces, verts, faces_in_copy,
                  child_of_offset_copy, self_parented, particles, curve_text, mirror_about):
        s = fresh(); s.unit_settings.system = "METRIC"; s.unit_settings.scale_length = scale
        build(s)
        bpy.ops.wm.save_as_mainfile(filepath="/tmp/p.blend")
        sys.argv = ["b", "--", "blend", "/tmp/p.blend", "/tmp/o", "2", "1048576"]
        try:
            convert.main()
        except BaseException as error:
            print("PROBE", build.__name__, scale, "FAILED", type(error).__name__, str(error)[:300]); continue
        f = json.load(open("/tmp/o/facts.json"))
        raw = open("/tmp/o/model.glb", "rb").read()
        doc = json.loads(raw[20:20 + struct.unpack("<I", raw[12:16])[0]])
        sys.path.insert(0, "/repo")
        from webapp.model_intake import read_glb
        b = read_glb(raw)[0]
        size = [round(b[1][i] - b[0][i], 3) for i in (0, 2, 1)] if b else None
        print("PROBE", build.__name__, scale, "facts", f["size"], "glb", size, f["notes"],
              {o["name"]: o["size"] for o in f["objects"]}, dict(Counter(n["name"] for n in doc["nodes"] if "mesh" in n)))
        dg = bpy.context.evaluated_depsgraph_get()
        if "ball" in build.__name__ and scale == 1.0:
            print("PROBE raw", [(i.object.type, i.object.original.name, i.is_instance, [round(v, 2) for v in i.object.bound_box[0]]) for i in dg.object_instances])
