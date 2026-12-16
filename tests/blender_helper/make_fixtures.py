"""Builds the Blender helper's synthetic test files inside the pinned Blender (no customer files).

Run by tests/test_blender_helper_container.py as
    blender -b -Y --factory-startup --offline-mode --python make_fixtures.py -- OUT HOSTDATA CANARY
OUT receives booth.blend, booth_cm.blend (centimetre scene, compressed), booth.fbx, booth.obj,
booth.3ds, booth.glb, empty.blend, hostile.blend, linked.blend, hungry.blend, visibility.blend and
big_facts.blend. HOSTDATA receives the files
linked.blend points at by absolute path. hostile.blend carries three scripts that would write
into CANARY if they ever ran: a registered text block, a Python driver and a Freestyle style module,
plus a compositor File Output node aimed there. hungry.blend is a small file whose subdivided objects need
several times the helper's 4 GiB memory cap once Blender evaluates them. visibility.blend is the booth plus
the things a designer switches off or on: a collection excluded from the view layer (a 40 m alternate
floor), an object switched off for rendering (a 30 m reference plane), a part switched off only in the
viewport (it still renders, so it counts), a group with one visible part, a collection switched off for
rendering (20 m) and a nested excluded one (25 m), and two planters drawn as instances of a source collection
that is itself excluded (the instances count, the source does not). big_facts.blend is the booth plus 400 small parts with long
non-ASCII names and 16 long non-ASCII text properties each: its facts are several times the helper's 1 MiB cap.

The booth measures 6.0 m wide, 3.0 m deep and 2.55 m high in every format.
"""
import math
import os
import sys

import bpy

OUT, HOSTDATA, CANARY = sys.argv[sys.argv.index("--") + 1:]
BOOTH_SIZE = (6.0, 3.0, 2.55)
PARTS = (
    # name, size (x, y, z) in metres, centre
    ("comp__1__floor", (6.0, 3.0, 0.05), (0.0, 0.0, 0.025)),
    ("comp__2__back_wall", (6.0, 0.1, 2.5), (0.0, 1.45, 1.3)),
    ("comp__3__side_wall", (0.1, 2.9, 2.5), (-2.95, -0.05, 1.3)),
    ("comp__4__counter", (1.2, 0.6, 1.0), (1.5, -0.9, 0.55)),
    ("comp__5__screen", (1.0, 0.05, 0.6), (0.0, 1.37, 1.6)),
    ("comp__6__shelf", (0.8, 0.3, 0.03), (-2.5, 0.5, 1.2)),
    ("comp__7__shelf", (0.8, 0.3, 0.03), (-2.5, 0.5, 1.6)),
    ("comp__8__plinth", (0.5, 0.5, 0.9), (-1.5, -0.5, 0.5)),
)
HUNGRY_OBJECTS = 20  # about 600 MiB each once evaluated (measured): about 12 GiB, three times the 4 GiB cap
COLOURS = ((0.7, 0.7, 0.72), (0.1, 0.3, 0.6), (0.9, 0.9, 0.9), (0.8, 0.4, 0.1))


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    return scene


def material(index):
    mat = bpy.data.materials.new(f"finish_{index}")
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = COLOURS[index % len(COLOURS)] + (1.0,)
    return mat


def textured_material():
    """A material with a packed generated picture, so textures travel through every format."""
    image = bpy.data.images.new("sqag_checker", 64, 64)
    pixels = []
    for y in range(64):
        for x in range(64):
            on = (x // 8 + y // 8) % 2
            pixels.extend((0.9, 0.9, 0.9, 1.0) if on else (0.2, 0.2, 0.25, 1.0))
    image.pixels = pixels
    image.pack()
    mat = bpy.data.materials.new("finish_textured")
    nodes = mat.node_tree.nodes
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    mat.node_tree.links.new(texture.outputs["Color"], nodes.get("Principled BSDF").inputs["Base Color"])
    return mat


def box(name, size, centre, scale):
    w, d, h = (v / scale / 2 for v in size)
    verts = [(x, y, z) for x in (-w, w) for y in (-d, d) for z in (-h, h)]
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.uv_layers.new()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = tuple(v / scale for v in centre)
    return obj


def sphere(name, radius, centre, scale, rings=96, segments=192):
    """A detailed shape (about 36,000 triangles) so render time reflects a real model."""
    r = radius / scale
    verts = [(0.0, 0.0, r)]
    for ring in range(1, rings):
        phi = math.pi * ring / rings
        for seg in range(segments):
            theta = 2 * math.pi * seg / segments
            verts.append((r * math.sin(phi) * math.cos(theta), r * math.sin(phi) * math.sin(theta), r * math.cos(phi)))
    verts.append((0.0, 0.0, -r))
    faces = []
    for seg in range(segments):
        faces.append((0, 1 + seg, 1 + (seg + 1) % segments))
    for ring in range(rings - 2):
        base = 1 + ring * segments
        for seg in range(segments):
            a, b = base + seg, base + (seg + 1) % segments
            faces.append((a, a + segments, b + segments, b))
    last = len(verts) - 1
    base = 1 + (rings - 2) * segments
    for seg in range(segments):
        faces.append((base + seg, last, base + (seg + 1) % segments))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.uv_layers.new()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = tuple(v / scale for v in centre)
    return obj


def booth(scale=1.0):
    scene = fresh()
    scene.unit_settings.scale_length = scale
    collection = bpy.data.collections.new("booth")
    scene.collection.children.link(collection)
    textured = textured_material()
    for index, (name, size, centre) in enumerate(PARTS):
        obj = box(name, size, centre, scale)
        obj.data.materials.append(textured if name.endswith("back_wall") else material(index))
        collection.objects.link(obj)
    display = sphere("comp__9__display", 0.3, (-1.5, -0.5, 1.25), scale)
    display.data.materials.append(material(1))
    collection.objects.link(display)
    counter = bpy.data.objects["comp__4__counter"]
    counter["finish"] = "laminate"
    counter["sqag_part"] = 4
    # A design file's own camera; the helper renders from its own cameras instead.
    camera = bpy.data.objects.new("design_camera", bpy.data.cameras.new("design_camera"))
    camera.location = (0.0, -12.0 / scale, 3.0 / scale)
    camera.rotation_euler = (math.radians(80), 0.0, 0.0)
    scene.collection.objects.link(camera)
    scene.camera = camera
    return scene


def save(name, compress=False):
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(OUT, name), compress=compress, relative_remap=False, copy=True)


def register_3ds():
    import importlib
    sys.path.insert(0, os.environ["HELPER_ADDONS"])
    importlib.import_module("io_scene_3ds").register()


def exports():
    booth()
    save("booth.blend")
    bpy.ops.export_scene.fbx(filepath=os.path.join(OUT, "booth.fbx"), path_mode="COPY", embed_textures=True)
    bpy.ops.wm.obj_export(filepath=os.path.join(OUT, "booth.obj"), export_materials=False)
    register_3ds()
    bpy.ops.export_scene.max3ds(filepath=os.path.join(OUT, "booth.3ds"), use_scene_unit=False, scale_factor=1.0)
    bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, "booth.glb"), export_format="GLB", will_save_settings=False)
    booth(scale=0.01)
    save("booth_cm.blend", compress=True)
    scene = fresh()
    camera = bpy.data.objects.new("only_a_camera", bpy.data.cameras.new("only_a_camera"))
    scene.collection.objects.link(camera)
    save("empty.blend")


def canary_code(name):
    return f"open({os.path.join(CANARY, name)!r}, 'w').write('ran')\n"


def hostile():
    scene = booth()
    registered = bpy.data.texts.new("sqag_canary_register.py")
    registered.write(canary_code("text"))
    registered.use_module = True

    counter = bpy.data.objects["comp__4__counter"]
    driver = counter.driver_add("location", 0).driver
    driver.type = "SCRIPTED"
    driver.use_self = False
    driver.expression = f"open({os.path.join(CANARY, 'driver')!r}, 'w').write('ran') * 0 + 1.5"

    style = bpy.data.texts.new("sqag_canary_style.py")
    style.write(canary_code("freestyle"))
    scene.render.use_freestyle = True
    settings = scene.view_layers[0].freestyle_settings
    settings.mode = "SCRIPT"
    module = settings.modules.new()
    module.script = style
    lineset = settings.linesets.new("sqag_lines")
    lineset.linestyle = bpy.data.linestyles.new("sqag_style")

    tree = bpy.data.node_groups.new("sqag_compositor", "CompositorNodeTree")
    scene.compositing_node_group = tree
    layers = tree.nodes.new("CompositorNodeRLayers")
    output = tree.nodes.new("CompositorNodeOutputFile")
    output.directory = CANARY
    output.file_name = "compositor"
    output.file_output_items.new("RGBA", "Image")
    tree.links.new(layers.outputs["Image"], output.inputs["Image"])
    scene.render.use_compositing = True
    save("hostile.blend")


def linked():
    fresh()
    outside = box("HostOnly", (50.0, 50.0, 0.01), (0.0, 0.0, 0.0), 1.0)
    bpy.context.scene.collection.objects.link(outside)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(HOSTDATA, "lib.blend"), copy=True)
    picture = bpy.data.images.new("host_picture", 8, 8)
    picture.filepath_raw = os.path.join(HOSTDATA, "picture.png")
    picture.file_format = "PNG"
    picture.save()
    with open(os.path.join(HOSTDATA, "notes.txt"), "w", encoding="ascii") as handle:
        handle.write("host-only text\n")

    scene = booth()
    with bpy.data.libraries.load(os.path.join(HOSTDATA, "lib.blend"), link=True, relative=False) as (source, target):
        target.objects = ["HostOnly"]
    for obj in target.objects:
        scene.collection.objects.link(obj)
    image = bpy.data.images.load(os.path.join(HOSTDATA, "picture.png"))
    mat = bpy.data.materials.new("host_picture_material")
    texture = mat.node_tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    mat.node_tree.links.new(texture.outputs["Color"], mat.node_tree.nodes.get("Principled BSDF").inputs["Base Color"])
    bpy.data.objects["comp__1__floor"].data.materials.append(mat)
    bpy.data.texts.load(os.path.join(HOSTDATA, "notes.txt"), internal=False)
    save("linked.blend")


def hungry():
    """About 0.5 MB on disk; once evaluated, each object is a mesh of about 6.3 million faces (about 600 MiB),
    and Blender builds them one by one, so memory grows past the cap instead of failing one huge allocation."""
    scene = fresh()
    for index in range(HUNGRY_OBJECTS):
        obj = box(f"hungry_{index}", (0.5, 0.5, 0.5), (index * 0.6, 0.0, 0.25), 1.0)
        subdivide = obj.modifiers.new("subdivide", "SUBSURF")
        subdivide.levels = subdivide.render_levels = 10
        scene.collection.objects.link(obj)
    save("hungry.blend")


def visibility():
    scene = booth()
    alternate = bpy.data.collections.new("alternate_layout")
    scene.collection.children.link(alternate)
    alternate.objects.link(box("comp__20__alternate", (40.0, 40.0, 0.1), (0.0, 0.0, 0.05), 1.0))
    scene.view_layers[0].layer_collection.children["alternate_layout"].exclude = True
    reference = box("comp__21__reference", (30.0, 30.0, 0.01), (0.0, 0.0, 0.0), 1.0)
    reference.hide_render = True
    scene.collection.objects.link(reference)
    lamp = box("comp__22__lamp", (0.3, 0.3, 0.3), (0.0, 0.0, 2.0), 1.0)
    lamp.hide_viewport = True
    bpy.data.collections["booth"].objects.link(lamp)

    group = bpy.data.collections.new("options")
    scene.collection.children.link(group)
    group.objects.link(box("comp__23__stool", (0.4, 0.4, 0.45), (0.5, 0.5, 0.275), 1.0))
    render_off = bpy.data.collections.new("options_render_off")
    group.children.link(render_off)
    render_off.hide_render = True
    render_off.objects.link(box("comp__24__render_off", (20.0, 20.0, 0.01), (0.0, 0.0, 0.0), 1.0))
    nested = bpy.data.collections.new("options_excluded")
    group.children.link(nested)
    nested.objects.link(box("comp__25__nested_excluded", (25.0, 25.0, 0.01), (0.0, 0.0, 0.0), 1.0))
    scene.view_layers[0].layer_collection.children["options"].children["options_excluded"].exclude = True

    source = bpy.data.collections.new("planter_source")
    scene.collection.children.link(source)
    source.objects.link(box("comp__26__planter_source", (0.3, 0.2, 0.6), (0.0, 0.0, 0.35), 1.0))
    scene.view_layers[0].layer_collection.children["planter_source"].exclude = True
    for name, x in (("comp__27__planter", -1.0), ("comp__28__planter", 1.0)):
        placed = bpy.data.objects.new(name, None)
        placed.instance_type = "COLLECTION"
        placed.instance_collection = source
        placed.location = (x, -1.0, 0.0)
        scene.collection.objects.link(placed)
    save("visibility.blend")


BIG_FACTS_PARTS = 400  # with the booth's own parts, under the 500-object list limit: only the 1 MiB cap trims


def big_facts():
    booth()
    collection = bpy.data.collections["booth"]
    for index in range(BIG_FACTS_PARTS):
        # Inside the booth's bounds, so the booth size is unchanged. Names stay under Blender's 63 bytes.
        centre = (-2.9 + (index % 50) * 0.1, -1.4 + (index // 50) * 0.1, 0.1)
        obj = box(f"\u5c55\u53f0\u90e8\u4ef6{index:04d}", (0.05, 0.05, 0.05), centre, 1.0)
        for number in range(16):
            obj[f"\u5c5e\u6027{number:02d}"] = "\u6750\u6599\u8868\u9762\u5904\u7406" * 20  # 120 characters
        collection.objects.link(obj)
    save("big_facts.blend")


exports()
hostile()
linked()
hungry()
visibility()
big_facts()
print("SQAG_FIXTURES_DONE")
