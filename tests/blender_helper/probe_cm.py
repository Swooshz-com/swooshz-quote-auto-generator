"""Temporary probe, removed before review: a placed copy in a centimetre file."""
import json
import sys
sys.path.insert(0, "/opt/sqag-helper")
import bpy
import convert
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.unit_settings.system, scene.unit_settings.scale_length = "METRIC", 0.01
mesh = bpy.data.meshes.new("cube")
h = 50.0
mesh.from_pydata([(x, y, z) for x in (-h, h) for y in (-h, h) for z in (-h, h)], [],
                 [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
source = bpy.data.collections.new("source")
scene.collection.children.link(source)
source.objects.link(bpy.data.objects.new("placed_part", mesh))
bpy.context.view_layer.layer_collection.children["source"].exclude = True
scene.collection.objects.link(bpy.data.objects.new("plain_part", mesh))
copy = bpy.data.objects.new("copy", None)
copy.instance_type, copy.instance_collection, copy.location = "COLLECTION", source, (300, 0, 0)
scene.collection.objects.link(copy)
bpy.ops.wm.save_as_mainfile(filepath="/tmp/p.blend")
convert.SAMPLES, convert.LONG_EDGE, convert.SHORT_EDGE = 1, 120, 80
sys.argv = ["blender", "--", "blend", "/tmp/p.blend", "/tmp", "2", "1048576"]
convert.main()
facts = json.load(open("/tmp/facts.json"))
print("PROBE_CM expected parts of 1 m and size 4 x 1 x 1:", facts["size"], [(o["name"], o["size"]) for o in facts["objects"]])
