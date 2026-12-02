"""Positive control for the hostile .blend: proves its scripts are real by letting them run.

Run only by tests/test_blender_helper_container.py, in a throwaway container, never by the helper:
    blender -b -y hostile.blend --python unsafe_render.py
-y turns automatic script running on (the registered text block and the Python driver run on load), and the
file's own scene is rendered with its own Freestyle style module and compositor File Output node. The picture
is made tiny so the control is quick; every script stays as the file set it.
"""
import bpy

scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.samples = 1
scene.cycles.use_denoising = False
scene.render.resolution_x, scene.render.resolution_y = 64, 48
scene.render.filepath = "/tmp/unsafe_render.png"
bpy.context.view_layer.update()
bpy.ops.render.render(write_still=True)
