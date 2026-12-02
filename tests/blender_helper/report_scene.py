"""Positive control for linked.blend: what a plain Blender loads when the linked host files do exist.

Run only by tests/test_blender_helper_container.py, in a throwaway container with the host files mounted:
    blender -b -Y linked.blend --python report_scene.py
Prints one line, SQAG_REPORT followed by JSON: each object's vertex count and largest size, whether each
picture has pixels, and each text block's length.
"""
import json

import bpy

report = {"objects": {}, "images": {}, "texts": {}}
for obj in bpy.context.scene.objects:
    vertices = len(obj.data.vertices) if obj.type == "MESH" and obj.data is not None else 0
    report["objects"][obj.name] = {"vertices": vertices, "largest": max(obj.dimensions)}
for image in bpy.data.images:
    report["images"][image.name] = bool(image.has_data or (image.size[0] and image.size[1]))
for text in bpy.data.texts:
    report["texts"][text.name] = len(text.as_string())
print("SQAG_REPORT " + json.dumps(report, sort_keys=True))
