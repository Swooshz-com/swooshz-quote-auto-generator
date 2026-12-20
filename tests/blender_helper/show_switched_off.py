"""Positive control for the pictures: convert.py with one fault, switched-off parts shown in the pictures only.

Run only by tests/test_blender_helper_container.py, as a helper's HELPER_CONVERT script. The measurements and the
.glb are taken before the fault, so only a check of the pictures can notice it. Small one-sample pictures.
"""
import sys

sys.path.insert(0, "/opt/sqag-helper")

import bpy  # noqa: E402
import convert  # noqa: E402

convert.SAMPLES, convert.LONG_EDGE, convert.SHORT_EDGE = 1, 240, 160
render_views = convert.render_views


def with_switched_off_parts(*args):
    for item in list(bpy.data.collections) + list(bpy.data.objects):
        item.hide_render = item.hide_viewport = False
    render_views(*args)


convert.render_views = with_switched_off_parts
convert.main()
