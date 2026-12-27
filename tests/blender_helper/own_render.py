"""What the file's own scene renders with Cycles: the reference for what the helper may measure and picture.

Run only by tests/test_blender_helper_container.py, in a throwaway container with a made-up file open:
    blender -b -Y FILE --python own_render.py -- OUT
Writes the helper's four views, small, into OUT/as_set. The file's scene, view layer and objects stay as they are; only the
light, the camera and the picture settings are the helper's. OUT/not_set is the control: the same without Shadow Catcher
and Indirect Only.
"""
import os
import sys

sys.path.insert(0, "/opt/sqag-helper")

import bpy  # noqa: E402
import convert  # noqa: E402

convert.SAMPLES, convert.LONG_EDGE, convert.SHORT_EDGE = 4, 240, 160
out = sys.argv[sys.argv.index("--") + 1]
scene = bpy.context.scene


def render(name):
    folder = os.path.join(out, name)
    os.mkdir(folder)
    os.chmod(folder, 0o777)
    convert.render_views(scene, ((-3.0, -1.5, 0.0), (3.0, 1.5, 2.55)), folder, 2)


render("as_set")
for obj in bpy.data.objects:
    obj.is_shadow_catcher = False
for layer in bpy.context.view_layer.layer_collection.children:
    layer.indirect_only = False
render("not_set")
