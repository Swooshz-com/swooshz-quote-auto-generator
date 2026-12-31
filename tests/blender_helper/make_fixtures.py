"""Builds the Blender helper's synthetic test files inside the pinned Blender (no customer files).

Run by tests/test_blender_helper_container.py as
    blender -b -Y --factory-startup --offline-mode --python make_fixtures.py -- OUT HOSTDATA CANARY
With names of BY_NAME after CANARY only those files are made: scripts/build_internal_image.sh asks so on a server,
where the hostile files have no place. Without names,
OUT receives booth.blend, booth_cm.blend (centimetre scene, compressed), booth.fbx, booth.obj,
booth.3ds, booth.glb, empty.blend, hostile.blend, linked.blend, hungry.blend, visibility.blend,
big_facts.blend, copies.blend, copies_cm.blend, kept.blend, outlined.blend, instancers.blend,
nested_instancers.blend, undrawn.blend, two_on_corners.blend, in_order.blend, posed.blend, linked_shapes.blend, bent_texts.blend,
collection_placed_whole.blend, kept_twice.blend, edited.blend, hidden_from_camera.blend, only_a_shadow.blend,
only_a_shadow_eevee.blend, only_eevee_shows.blend, only_workbench_shows.blend, holes.blend, holes_workbench.blend,
hole_eevee.blend, hole_material.blend, hole_material_grouped.blend, hole_material_of_nodes.blend, one placed_<what>.blend for each of PLACED and one missing_<what>.blend for each of MISSING. HOSTDATA receives the files linked.blend points at by
absolute path. hostile.blend carries three scripts that would write into CANARY if they ever ran: a registered text block, a Python driver and a Freestyle style module,
plus a compositor File Output node aimed there. hungry.blend is a small file whose subdivided objects need
several times the helper's 4 GiB memory cap once Blender evaluates them. visibility.blend is the booth plus
the things a designer switches off or on: a collection excluded from the view layer (a 40 m alternate
floor), an object switched off for rendering (a 30 m reference plane), a part switched off only in the
viewport (it still renders, so it counts), a group with one visible part, a collection switched off for
rendering (20 m) and a nested excluded one (25 m), and two planters drawn as instances of a source collection
that is itself excluded (the instances count, the source does not). The planter source also holds things switched
off for rendering: a part (22 m), a collection (23 m), and a frame (24 m) with a shown leaf parented to it. There
is a placed copy of a switched-off collection, a stand with a child collection placed twice (one copy switched
off, 12 m away), parts of both whose parent is outside the collection, a box with a loose 18 m edge, a 17 m line without thickness and a line with thickness. Every
switched-off or excluded part glows magenta and the lamp glows green, so a picture shows which it holds. big_facts.blend is the booth plus 400 small parts with long
non-ASCII names and 16 long non-ASCII text properties each: its facts are several times the helper's 1 MiB cap.
copies.blend and copies_cm.blend are one scene drawn in metres and in centimetres: a chair placed twice, once turned
and once inside another placed collection, both collections with an offset of their own. kept.blend holds copies
made by Geometry Nodes and by particles, a metaball and a text. Each placed_<what>.blend holds one way to place things
that Blender's exporter, left to itself, writes twice, not at all or elsewhere than a render draws it, or that is hard
to write; two_on_corners.blend two things placed on the same corners; in_order.blend parts whose order and names count;
posed.blend a part whose shape and colour are not those of its mesh, with Holdout nodes that its material does not use; kept_twice.blend parts that look one way while
working in the file and another way when it renders; edited.blend two parts that were being edited when it was saved; hidden_from_camera.blend things that no camera sees.
only_a_shadow.blend holds things set to Shadow Catcher and collections set to Indirect Only, and only_a_shadow_eevee.blend
the same in a file that renders with EEVEE, which knows neither. only_eevee_shows.blend and only_workbench_shows.blend hold
something hidden from the camera that the engine they render with shows all the same, holes.blend what a render cuts out;
holes_workbench.blend and hole_eevee.blend what only the pictures cut out, which Cycles makes; hole_material.blend,
hole_material_grouped.blend and hole_material_of_nodes.blend what a Holdout in a material cuts out.
Each missing_<what>.blend holds something without faces, which a .glb cannot hold, more copies than the app reads, shapes
that Blender does not say what they belong to, a setting that a key frame changes back, or something that is another size
in a picture than while measuring. outlined.blend holds texts, curves and a surface placed as copies, and lines without thickness.
instancers.blend holds objects that place their child on their own corners or faces, nested_instancers.blend one whose
child does the same; undrawn.blend holds things that draw nothing.

booth_heavy.blend, made only when asked for by name, is the booth with a mesh nothing uses, just under the largest file
the app and the helper take.

The booth measures 6.0 m wide, 3.0 m deep and 2.55 m high in every format.
"""
import math
import os
import sys

import bpy

OUT, HOSTDATA, CANARY, *ASKED = sys.argv[sys.argv.index("--") + 1:]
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
HEAVY_BYTES = 128 * 1024 * 1024  # the largest file the app and the helper take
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


def save_fbx():
    bpy.ops.export_scene.fbx(filepath=os.path.join(OUT, "booth.fbx"), path_mode="COPY", embed_textures=True)


def save_obj():
    bpy.ops.wm.obj_export(filepath=os.path.join(OUT, "booth.obj"), export_materials=False)


def save_3ds():
    register_3ds()
    bpy.ops.export_scene.max3ds(filepath=os.path.join(OUT, "booth.3ds"), use_scene_unit=False, scale_factor=1.0)


def save_glb():
    bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, "booth.glb"), export_format="GLB", will_save_settings=False)


def save_heavy():
    """The booth in a file just under HEAVY_BYTES. The weight is a mesh that no object uses, so nothing draws it."""
    import numpy
    path = os.path.join(OUT, "booth_heavy.blend")
    bpy.context.preferences.filepaths.save_version = 0  # no booth_heavy.blend1 beside it from saving again

    def size_with(points):
        weight = bpy.data.meshes.new("weight")
        weight.use_fake_user = True
        weight.vertices.add(points)
        weight.vertices.foreach_set("co", numpy.random.default_rng(1).random(points * 3, dtype=numpy.float32))
        save("booth_heavy.blend")
        bpy.data.meshes.remove(weight)
        return os.path.getsize(path)

    few, more = 1_000, 101_000  # what a point weighs in a file is Blender's to say, so it is measured
    bare = size_with(few)
    each = (size_with(more) - bare) / (more - few)
    size = size_with(int((HEAVY_BYTES - 256 * 1024 - bare) / each))
    if not HEAVY_BYTES - 1024 * 1024 < size <= HEAVY_BYTES:
        raise RuntimeError(f"booth_heavy.blend has {size} bytes")


# The booth's files a caller may ask for by name, each written from the booth as it stands.
BY_NAME = {"booth.blend": lambda: save("booth.blend"), "booth.fbx": save_fbx, "booth.obj": save_obj, "booth.3ds": save_3ds,
           "booth.glb": save_glb, "booth_heavy.blend": save_heavy}


def asked_for(names):
    unknown = sorted(set(names) - set(BY_NAME))
    if unknown:
        raise ValueError(f"no such file by name: {unknown}")
    booth()
    for name in names:
        BY_NAME[name]()


def exports():
    booth()
    for name in ("booth.blend", "booth.fbx", "booth.obj", "booth.3ds", "booth.glb"):
        BY_NAME[name]()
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
    bpy.data.node_groups.new("HostGroup", "ShaderNodeTree").use_fake_user = True
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(HOSTDATA, "lib.blend"), copy=True)
    picture = bpy.data.images.new("host_picture", 8, 8)
    picture.filepath_raw = os.path.join(HOSTDATA, "picture.png")
    picture.file_format = "PNG"
    picture.save()
    with open(os.path.join(HOSTDATA, "notes.txt"), "w", encoding="ascii") as handle:
        handle.write("host-only text\n")

    scene = booth()
    with bpy.data.libraries.load(os.path.join(HOSTDATA, "lib.blend"), link=True, relative=False) as (source, target):
        target.objects, target.node_groups = ["HostOnly"], ["HostGroup"]
    for obj in target.objects:
        scene.collection.objects.link(obj)
    image = bpy.data.images.load(os.path.join(HOSTDATA, "picture.png"))
    mat = bpy.data.materials.new("host_picture_material")
    texture = mat.node_tree.nodes.new("ShaderNodeTexImage")
    texture.image = image
    mat.node_tree.links.new(texture.outputs["Color"], mat.node_tree.nodes.get("Principled BSDF").inputs["Base Color"])
    mat.node_tree.nodes.new("ShaderNodeGroup").node_tree = bpy.data.node_groups["HostGroup"]
    mat.displacement_method = "DISPLACEMENT"  # so the helper asks the group, which is not there, for its output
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


def glow(colour):
    """One flat colour whatever the light, so a picture can be searched for it."""
    mat = bpy.data.materials.new("glow")
    nodes = mat.node_tree.nodes
    nodes.clear()
    light, output = nodes.new("ShaderNodeEmission"), nodes.new("ShaderNodeOutputMaterial")
    light.inputs["Color"].default_value = colour + (1.0,)
    mat.node_tree.links.new(light.outputs["Emission"], output.inputs["Surface"])
    return mat


def glowing(obj, colour):
    obj.data.materials.append(glow(colour))
    return obj


def moving(mat, method):
    """The material moves the surface 0.3 m outwards when it renders (DISPLACEMENT), or only shades it as if (BUMP)."""
    nodes = mat.node_tree.nodes
    outwards = nodes.new("ShaderNodeDisplacement")
    for name, value in (("Height", 1.0), ("Midlevel", 0.0), ("Scale", 0.3)):
        outwards.inputs[name].default_value = value
    mat.node_tree.links.new(outwards.outputs[0], mat.node_tree.get_output_node("ALL").inputs["Displacement"])
    mat.displacement_method = method
    return mat


def cut_out(name, grouped=False):
    """A material that a render shows as a hole; its Holdout node can be in a node group."""
    mat = bpy.data.materials.new(name)
    nodes, tree = mat.node_tree.nodes, mat.node_tree
    nodes.clear()
    if grouped:
        inside = bpy.data.node_groups.new(name, "ShaderNodeTree")
        inside.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
        inside.links.new(inside.nodes.new("ShaderNodeHoldout").outputs[0], inside.nodes.new("NodeGroupOutput").inputs[0])
        hole = nodes.new("ShaderNodeGroup")
        hole.node_tree = inside
    else:
        hole = nodes.new("ShaderNodeHoldout")
    tree.links.new(hole.outputs[0], nodes.new("ShaderNodeOutputMaterial").inputs["Surface"])
    return mat


def in_one_group(mat):
    """The material with all its nodes in one node group, its output too, as when someone selects all and makes a group."""
    tree, inside, made = mat.node_tree, bpy.data.node_groups.new(mat.name, "ShaderNodeTree"), {}
    for node in tree.nodes:
        made[node.name] = inside.nodes.new(node.bl_idname)
        for own, copied in zip(node.inputs, made[node.name].inputs):
            if hasattr(own, "default_value"):
                copied.default_value = own.default_value
    for link in tree.links:
        inside.links.new(made[link.from_node.name].outputs[link.from_socket.name],
                         made[link.to_node.name].inputs[link.to_socket.name])
    tree.nodes.clear()
    tree.nodes.new("ShaderNodeGroup").node_tree = inside
    return mat


def with_unused_holdouts(mat):
    """The material with two Holdout nodes that change nothing: one stands loose, one is added to its shader and muted."""
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.new("ShaderNodeHoldout")
    muted, both = nodes.new("ShaderNodeHoldout"), nodes.new("ShaderNodeAddShader")
    muted.mute = True
    links.new(nodes.get("Principled BSDF").outputs[0], both.inputs[0])
    links.new(muted.outputs[0], both.inputs[1])
    links.new(both.outputs[0], mat.node_tree.get_output_node("ALL").inputs["Surface"])
    return mat


def hidden_plate(name, side):
    """A part the file does not render, larger than the booth: any leak changes the size and the pictures."""
    return glowing(box(name, (side, side, 0.01), (0.0, 0.0, 0.0), 1.0), (1.0, 0.0, 1.0))


def empty_placing(name, source, location):
    placed = bpy.data.objects.new(name, None)
    placed.instance_type = "COLLECTION"
    placed.instance_collection = source
    placed.location = location
    return placed


def place(scene, name, source, location):
    placed = empty_placing(name, source, location)
    scene.collection.objects.link(placed)
    return placed


def visibility():
    scene = booth()
    alternate = bpy.data.collections.new("alternate_layout")
    scene.collection.children.link(alternate)
    alternate.objects.link(hidden_plate("comp__20__alternate", 40.0))
    scene.view_layers[0].layer_collection.children["alternate_layout"].exclude = True
    reference = hidden_plate("comp__21__reference", 30.0)
    reference.hide_render = True
    scene.collection.objects.link(reference)
    lamp = glowing(box("comp__22__lamp", (0.3, 0.3, 0.3), (0.0, 0.0, 2.0), 1.0), (0.0, 1.0, 0.0))
    lamp.hide_viewport = True
    bpy.data.collections["booth"].objects.link(lamp)

    group = bpy.data.collections.new("options")
    scene.collection.children.link(group)
    group.objects.link(box("comp__23__stool", (0.4, 0.4, 0.45), (0.5, 0.5, 0.275), 1.0))
    render_off = bpy.data.collections.new("options_render_off")
    group.children.link(render_off)
    render_off.hide_render = True
    render_off.objects.link(hidden_plate("comp__24__render_off", 20.0))
    nested = bpy.data.collections.new("options_excluded")
    group.children.link(nested)
    nested.objects.link(hidden_plate("comp__25__nested_excluded", 25.0))
    scene.view_layers[0].layer_collection.children["options"].children["options_excluded"].exclude = True

    source = bpy.data.collections.new("planter_source")
    scene.collection.children.link(source)
    source.objects.link(box("comp__26__planter_source", (0.3, 0.2, 0.6), (0.0, 0.0, 0.35), 1.0))
    scene.view_layers[0].layer_collection.children["planter_source"].exclude = True
    place(scene, "comp__27__planter", source, (-1.0, -1.0, 0.0))
    place(scene, "comp__28__planter", source, (1.0, -1.0, 0.0))
    inside_copies(source)
    other_copies(scene)
    without_faces(scene)
    save("visibility.blend")


def inside_copies(source):
    """Things switched off for rendering inside the collection the planters place."""
    spare = hidden_plate("comp__30__planter_spare", 22.0)
    spare.hide_render = True
    source.objects.link(spare)
    off = bpy.data.collections.new("planter_options_off")
    source.children.link(off)
    off.hide_render = True
    off.objects.link(hidden_plate("comp__31__planter_option", 23.0))
    frame = hidden_plate("comp__32__planter_frame", 24.0)
    frame.hide_render = True
    source.objects.link(frame)
    leaf = box("comp__33__planter_leaf", (0.1, 0.1, 0.1), (0.0, 0.0, 0.3), 1.0)
    leaf.parent = frame  # the frame stays out, the leaf stays in
    source.objects.link(leaf)
    source.objects.link(held_outside(box("comp__43__planter_tag", (0.1, 0.1, 0.1), (0.0, 0.0, 0.4), 1.0)))


def held_outside(part):
    """The part where it was, with a parent that is not in the part's collection."""
    holder = bpy.data.objects.new("holder", None)
    holder.location = (2.5, 1.0, 0.0)
    bpy.context.scene.collection.objects.link(holder)
    part.parent = holder
    part.location -= holder.location
    return part


def other_copies(scene):
    retired = bpy.data.collections.new("retired")
    scene.collection.children.link(retired)
    retired.hide_render = True
    retired.objects.link(box("comp__34__retired_part", (0.4, 0.4, 0.4), (0.0, 0.0, 0.3), 1.0))
    place(scene, "comp__35__retired_copy", retired, (2.0, 1.0, 0.0))

    stand = bpy.data.collections.new("stand")
    scene.collection.children.link(stand)
    stand.objects.link(box("comp__36__stand", (0.3, 0.3, 0.3), (2.0, 0.5, 0.2), 1.0))
    top = bpy.data.collections.new("stand_top")
    stand.children.link(top)
    top.objects.link(box("comp__37__stand_top", (0.3, 0.3, 0.1), (2.0, 0.5, 0.4), 1.0))
    stand.objects.link(held_outside(box("comp__44__stand_sign", (0.1, 0.1, 0.2), (2.0, 0.5, 0.6), 1.0)))
    top.objects.link(held_outside(box("comp__45__stand_flag", (0.1, 0.1, 0.2), (2.0, 0.5, 0.8), 1.0)))
    place(scene, "comp__38__stand_copy", stand, (12.0, 0.0, 0.0)).hide_render = True
    place(scene, "comp__39__stand_second", stand, (-4.0, -1.0, 0.0))


def line(name, length, thickness, height=0.0):
    """A straight line along x; without thickness it has no faces, so no picture shows it."""
    data = bpy.data.curves.new(name, "CURVE")
    data.dimensions, data.bevel_depth = "3D", thickness
    points = data.splines.new("POLY").points
    points.add(1)
    points[0].co, points[1].co = (0.0, 0.0, height, 1.0), (length, 0.0, height, 1.0)
    return bpy.data.objects.new(name, data)


def text(name, body):
    obj = bpy.data.objects.new(name, bpy.data.curves.new(name, "FONT"))
    obj.data.body, obj.data.extrude = body, 0.02
    return obj


def without_faces(scene):
    """Edges and lines that no picture shows, reaching far out of the booth, and a line that has thickness."""
    guide = bpy.data.meshes.new("comp__40__guide")
    solid = box("solid", (0.2, 0.2, 0.2), (0.0, 0.0, 0.0), 1.0).data
    corners = [tuple(vertex.co) for vertex in solid.vertices]
    guide.from_pydata(corners + [(0.0, 0.0, 0.0), (18.0, 0.0, 0.0)], [(8, 9)],
                      [tuple(face.vertices) for face in solid.polygons])
    placed = bpy.data.objects.new("comp__40__guide", guide)
    placed.location = (1.0, 1.0, 1.0)
    scene.collection.objects.link(placed)
    scene.collection.objects.link(line("path_guide", 17.0, 0.0, height=1.0))
    scene.collection.objects.link(line("comp__42__sign", 1.0, 0.05, height=1.0))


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


def copies(name, scale):
    """Overall 9.0 x 3.6 x 1.0 m; a chair is 0.4 x 0.6 x 0.6 m. Its back glows green."""
    scene = fresh()
    scene.unit_settings.scale_length = scale
    scene.collection.objects.link(box("comp__50__floor", (6.0, 3.0, 0.05), (0.0, 0.0, 0.025), scale))
    chair = bpy.data.collections.new("chair")
    scene.collection.children.link(chair)
    chair.instance_offset = (1.0 / scale, 0.5 / scale, 0.0)
    seat = box("comp__51__seat", (0.4, 0.6, 0.1), (1.0, 0.5, 0.45), scale)
    back = glowing(box("comp__52__back", (0.4, 0.1, 0.5), (0.0, 0.25, 0.3), scale), (0.0, 1.0, 0.0))
    back.parent = seat
    chair.objects.link(seat)
    chair.objects.link(back)
    turned = place(scene, "comp__53__turned", chair, (5.0 / scale, 0.0, 0.0))
    turned.rotation_euler = (0.0, 0.0, math.radians(90))
    tag = box("comp__56__tag", (0.2, 0.2, 0.2), (0.0, 0.0, 0.0), scale)  # the copy's own child, at (5, 2, 0.1)
    tag.parent = turned
    tag.location = (2.0 / scale, 0.0, 0.1 / scale)
    scene.collection.objects.link(tag)
    group = bpy.data.collections.new("group")
    group.instance_offset = (0.5 / scale, 0.0, 0.0)
    group.objects.link(empty_placing("comp__54__inner", chair, (1.0 / scale, 0.0, 0.0)))
    place(scene, "comp__55__nested", group, (-4.0 / scale, 0.0, 0.0))
    save(name)


def floor_and_wall():
    scene = fresh()
    scene.collection.objects.link(box("comp__60__floor", (6.0, 3.0, 0.05), (0.0, 0.0, 0.025), 1.0))
    scene.collection.objects.link(box("comp__66__wall", (6.0, 0.1, 2.5), (0.0, 1.45, 1.3), 1.0))
    return scene


def node_tree(build):
    """A Geometry Nodes tree; build(add, link) returns the socket that goes out."""
    tree = bpy.data.node_groups.new("sqag_nodes", "GeometryNodeTree")
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    made = build(tree.nodes.new, tree.links.new)
    tree.links.new(made, tree.nodes.new("NodeGroupOutput").inputs[0])
    return tree


def in_a_row(add, link, shape, count=3, apart=0.5):
    """The shape placed count times along x, as copies that Blender never turns into geometry."""
    row, placed = add("GeometryNodeMeshLine"), add("GeometryNodeInstanceOnPoints")
    row.inputs["Count"].default_value = count
    row.inputs["Offset"].default_value = (apart, 0.0, 0.0)
    link(row.outputs[0], placed.inputs["Points"])
    link(shape, placed.inputs["Instance"])
    return placed.outputs[0]


def with_nodes(obj, tree):
    obj.modifiers.new("nodes", "NODES").node_group = tree
    return obj


def cube(add, side):
    made = add("GeometryNodeMeshCube")
    made.inputs["Size"].default_value = (side, side, side)
    return made.outputs[0]


def knobs(add, link):
    """The object's own shape and three 0.1 m cubes."""
    join = add("GeometryNodeJoinGeometry")
    link(add("NodeGroupInput").outputs[0], join.inputs[0])
    link(in_a_row(add, link, cube(add, 0.1)), join.inputs[0])
    return join.outputs[0]


def only_knobs(add, link):
    return in_a_row(add, link, cube(add, 0.1))


def row_of(obj, count=3, apart=0.5):
    """Copies of a whole object, as Geometry Nodes places it."""
    def build(add, link):
        picked = add("GeometryNodeObjectInfo")
        picked.inputs["Object"].default_value = obj
        picked.inputs["As Instance"].default_value = True
        return in_a_row(add, link, picked.outputs["Geometry"], count, apart)
    return node_tree(build)


def spare_part(scene, obj):
    """The object in a collection the scene leaves out: only its copies show."""
    spare = bpy.data.collections.new("spare")
    scene.collection.children.link(spare)
    spare.objects.link(obj)
    bpy.context.view_layer.layer_collection.children["spare"].exclude = True
    return obj


def three_on(plant, leaf):
    """Particles that place three leaves on the plant."""
    plant.modifiers.new("leaves", "PARTICLE_SYSTEM")
    settings = plant.particle_systems[0].settings
    settings.type, settings.count, settings.render_type, settings.instance_object = "HAIR", 3, "OBJECT", leaf


def kept():
    """A rail with three knobs, a row of three bollards that has no shape of its own, a ball, a label and a
    plant that sprouts three leaves."""
    scene = floor_and_wall()
    scene.collection.objects.link(with_nodes(box("comp__61__rail", (0.2, 0.2, 0.2), (-2.0, 0.0, 0.5), 1.0), node_tree(knobs)))
    bollard = spare_part(scene, box("bollard", (0.2, 0.3, 0.8), (0.0, 0.0, 0.0), 1.0))
    row = bpy.data.objects.new("comp__62__row", bpy.data.meshes.new("row"))
    row.location = (1.0, -1.0, 0.45)
    scene.collection.objects.link(with_nodes(row, row_of(bollard)))
    ball = bpy.data.objects.new("comp__63__ball", bpy.data.metaballs.new("ball"))
    ball.data.elements.new().radius = 1.0
    ball.location = (4.0, 0.0, 1.0)  # past the floor: leaving it out would change the overall size
    scene.collection.objects.link(ball)
    label = text("comp__67__label", "SQAG")
    label.location = (-2.5, 1.0, 1.5)
    scene.collection.objects.link(label)
    plant = box("comp__68__plant", (0.3, 0.3, 0.3), (2.0, 0.5, 0.2), 1.0)
    scene.collection.objects.link(plant)
    leaf = box("comp__69__leaf", (0.05, 0.05, 0.05), (2.0, 0.5, 0.6), 1.0)
    scene.collection.objects.link(leaf)
    three_on(plant, leaf)
    save("kept.blend")


def outlined():
    """A placed board that holds a panel, a text, a pole, a surface and a line without thickness that reaches far out of
    it; a row of three texts; a line without thickness that places three cubes."""
    scene = floor_and_wall()
    board = bpy.data.collections.new("board")
    bpy.ops.surface.primitive_nurbs_surface_sphere_add(radius=0.1, location=(0.3, -0.2, 0.9))
    knob = bpy.context.object
    for collection in list(knob.users_collection):
        collection.objects.unlink(knob)
    for part in (box("panel", (1.0, 0.1, 0.6), (0.0, 0.0, 0.0), 1.0), text("logo", "SQAG"), line("pole", 1.5, 0.05), knob,
                 line("board_guide", 19.0, 0.0)):
        board.objects.link(part)
    place(scene, "comp__70__board", board, (-2.0, 0.0, 1.0))
    names = bpy.data.objects.new("comp__71__names", bpy.data.meshes.new("names"))
    names.location = (0.5, 0.0, 1.0)
    scene.collection.objects.link(with_nodes(names, row_of(spare_part(scene, text("name", "A")))))
    rope = line("comp__72__rope", 18.0, 0.0)
    rope.location = (0.5, -1.0, 1.0)
    scene.collection.objects.link(with_nodes(rope, node_tree(only_knobs)))
    save("outlined.blend")


def placing_child(collection, name, shape, child, how):
    """The object places its child on each of its own corners (VERTS) or faces (FACES)."""
    shape.name, shape.instance_type = name, how
    child.parent = shape
    collection.objects.link(shape)
    collection.objects.link(child)
    return shape


def sheet(size, centre):
    """One flat face."""
    x, y = size[0] / 2, size[1] / 2
    mesh = bpy.data.meshes.new("sheet")
    mesh.from_pydata([(-x, -y, 0.0), (x, -y, 0.0), (x, y, 0.0), (-x, y, 0.0)], [], [(0, 1, 2, 3)])
    obj = bpy.data.objects.new("sheet", mesh)
    obj.location = centre
    return obj


def instancers():
    """A cube with a ball on each corner; a sheet switched off for rendering with a lamp on its one face; a sheet switched
    off only in the viewport with a cup on its one face."""
    scene = floor_and_wall()
    origin = (0.0, 0.0, 0.0)
    placing_child(scene.collection, "comp__80__cube", box("cube", (1.0, 1.0, 1.0), (-2.0, 0.0, 1.0), 1.0),
                  box("comp__81__ball", (0.1, 0.1, 0.1), origin, 1.0), "VERTS")
    rail = placing_child(scene.collection, "comp__82__lamps", sheet((2.0, 1.0), (0.5, 0.0, 1.0)),
                         box("comp__83__lamp", (0.2, 0.2, 0.2), origin, 1.0), "FACES")
    rail.show_instancer_for_render, rail.show_instancer_for_viewport = False, True
    tray = placing_child(scene.collection, "comp__84__tray", sheet((1.0, 0.8), (2.3, 0.0, 1.0)),
                         box("comp__85__cup", (0.2, 0.2, 0.2), origin, 1.0), "FACES")
    tray.show_instancer_for_render, tray.show_instancer_for_viewport = True, False
    save("instancers.blend")


def nested_instancers():
    """A cube with a tray on each corner, and a cup on each corner of every tray."""
    scene = floor_and_wall()
    origin = (0.0, 0.0, 0.0)
    tray = sheet((0.4, 0.4), origin)
    placing_child(scene.collection, "comp__86__stand", box("stand", (1.0, 1.0, 1.0), (-2.0, 0.0, 1.0), 1.0), tray, "VERTS")
    cup = box("cup", (0.1, 0.1, 0.1), origin, 1.0)
    cup.parent, tray.instance_type = tray, "VERTS"
    scene.collection.objects.link(cup)
    save("nested_instancers.blend")


def undrawn():
    """A brush with its hair switched off for rendering, and far out of the booth a hair object without a strand and a
    point cloud without a point. And, by part names, a mesh without a face and a line without thickness."""
    scene = floor_and_wall()
    strands(scene)
    scene.collection.objects.link(bpy.data.objects.new("comp__162__gone", bpy.data.meshes.new("gone")))
    scene.collection.objects.link(line("comp__163__thread", 1.0, 0.0, height=1.0))
    brush = bpy.data.objects["brush"]
    brush.name = "comp__73__brush"
    brush.modifiers["strands"].show_viewport = brush.modifiers["strands"].show_render = False
    for name, data in (("no_hair", bpy.data.hair_curves.new("no_hair")), ("no_points", bpy.data.pointclouds.new("no_points"))):
        obj = bpy.data.objects.new(name, data)
        obj.location = (16.0, 0.0, 0.0)
        scene.collection.objects.link(obj)
    save("undrawn.blend")


def hair(scene):
    data = bpy.data.hair_curves.new("hair")
    data.add_curves([2])
    data.points[0].position, data.points[1].position = (0.0, 0.0, 0.1), (0.0, 0.0, 0.4)
    scene.collection.objects.link(bpy.data.objects.new("hair", data))


def points(scene):
    """Reaches 2 m past the floor, so the .glb is smaller than what was measured."""
    data = bpy.data.pointclouds.new("points")
    data.resize(2)
    data.points[0].co, data.points[1].co = (0.0, 0.0, 0.5), (5.0, 0.0, 0.5)
    scene.collection.objects.link(bpy.data.objects.new("points", data))


def smoke(scene):
    def fog(add, link):
        return add("GeometryNodeVolumeCube").outputs[0]
    obj = with_nodes(box("smoke", (0.1, 0.1, 0.1), (0.0, 0.0, 0.0), 1.0), node_tree(fog))
    obj.scale = (0.3, 0.3, 0.3)
    obj.location = (0.0, 0.0, 0.5)
    scene.collection.objects.link(obj)


def strands(scene):
    obj = box("brush", (0.2, 0.2, 0.2), (0.0, 0.0, 0.5), 1.0)
    scene.collection.objects.link(obj)
    obj.modifiers.new("strands", "PARTICLE_SYSTEM")
    settings = obj.particle_systems[0].settings
    settings.type, settings.count, settings.hair_length = "HAIR", 10, 0.1


def in_a_copy(scene, part):
    source = bpy.data.collections.new("source")
    source.objects.link(part)
    place(scene, "comp__89__copy", source, (0.0, 0.0, 0.5))


def nodes_in_a_copy(scene):
    in_a_copy(scene, with_nodes(box("comp__64__rail", (0.2, 0.2, 0.2), (0.0, 0.0, 0.0), 1.0), node_tree(knobs)))


def one_cube(add, link):
    placed = add("GeometryNodeGeometryToInstance")
    link(cube(add, 0.2), placed.inputs[0])
    return placed.outputs[0]


def only_nodes_in_a_copy(scene):
    """One copy and no shape of its own."""
    in_a_copy(scene, with_nodes(bpy.data.objects.new("comp__65__post", bpy.data.meshes.new("post")), node_tree(one_cube)))


def line_nodes_in_a_copy(scene):
    """The same on a line without thickness, which has no faces of its own either."""
    in_a_copy(scene, with_nodes(line("comp__74__post", 1.0, 0.0), node_tree(one_cube)))


def corners_in_a_copy(scene):
    """A cube with a ball on each corner, in a collection that is both shown and placed."""
    source = bpy.data.collections.new("source")
    scene.collection.children.link(source)
    placing_child(source, "comp__76__cube", box("cube", (0.5, 0.5, 0.5), (-2.0, 0.0, 1.0), 1.0),
                  box("comp__77__ball", (0.1, 0.1, 0.1), (0.0, 0.0, 0.0), 1.0), "VERTS")
    place(scene, "comp__78__copy", source, (3.0, 0.0, 0.0))


def ball_on_corners(scene):
    """A cube that places a metaball on its corners: Blender draws one ball, where the ball itself stands."""
    ball = bpy.data.objects.new("comp__88__ball", bpy.data.metaballs.new("ball"))
    ball.data.elements.new().radius = 0.4
    placing_child(scene.collection, "comp__87__cube", box("cube", (0.5, 0.5, 0.5), (-2.0, 0.0, 1.0), 1.0), ball, "VERTS")


def grass(scene, count, apart, turned=False):
    """So many 0.1 m cubes along x, placed by Geometry Nodes."""
    def build(add, link):
        row = in_a_row(add, link, cube(add, 0.1), count, apart)
        if turned:
            placed = row.node
            placed.inputs["Rotation"].default_value = (0.1, 0.2, 0.3)
            placed.inputs["Scale"].default_value = (0.9, 1.1, 1.3)
        return row
    lawn = with_nodes(bpy.data.objects.new("comp__75__grass", bpy.data.meshes.new("grass")), node_tree(build))
    lawn.location = (-2.5, 0.0, 0.5)
    scene.collection.objects.link(lawn)
    return lawn


def counter(scene):
    """A placed counter of two pieces, 1 m past the floor: without it the booth is smaller."""
    source = bpy.data.collections.new("counter")
    for part in (box("top", (1.0, 0.5, 0.1), (0.0, 0.0, 1.0), 1.0), box("base", (0.8, 0.4, 0.9), (0.0, 0.0, 0.5), 1.0)):
        source.objects.link(part)
    place(scene, "comp__113__counter", source, (3.5, 0.0, 0.0))


def knobs_beside_a_chair(scene):
    """A chair on the one face of a sheet, and three knobs of a rail that does not show itself: Blender lists the knobs
    right after the chair, with the numbers that parts of the chair would have."""
    chair = bpy.data.collections.new("chair")
    chair.objects.link(box("piece", (0.2, 0.2, 0.3), (0.0, 0.0, 0.0), 1.0))
    face = placing_child(scene.collection, "face", sheet((0.5, 0.5), (0.0, 0.0, 1.0)),
                         empty_placing("comp__91__chair", chair, (0.0, 0.0, 0.0)), "FACES")
    rail = rail_with_knobs("comp__92__rail", (0.0, 0.0, 0.0))
    rail.parent, rail.show_instancer_for_render = face, False
    scene.collection.objects.link(rail)


def corners_in_a_collection_placed_whole(scene):
    """A sheet with a tray on each of its 4 corners and a cup on each tray, in a collection that is shown (else Blender puts
    nothing on the corners) and that Geometry Nodes places twice as a whole: the numbers of those trays do not say that
    they come from the sheet."""
    source = bpy.data.collections.new("source")
    scene.collection.children.link(source)
    tray = box("comp__117__tray", (0.2, 0.2, 0.05), (0.0, 0.0, 0.0), 1.0)
    placing_child(source, "comp__116__table", sheet((1.0, 0.8), (0.0, 0.0, 0.5)), tray, "VERTS")
    cup = box("comp__118__cup", (0.1, 0.1, 0.1), (0.0, 0.0, 0.1), 1.0)
    cup.parent = tray
    source.objects.link(cup)
    placed_whole(scene, source, 2)


def keyed_switch(scene):
    """A cube that Subdivision makes smaller while working and not when it renders. A key frame switches it on for working,
    so Blender does it again after the helper has switched it off."""
    cube = smooth("comp__159__cube", 0.0, (True, 2), (False, 2))
    cube.modifiers["smooth"].keyframe_insert("show_viewport", frame=1)
    scene.collection.objects.link(cube)


GREEN, MAGENTA = (0.0, 1.0, 0.0), (1.0, 0.0, 1.0)


def moved_surface(scene, change=lambda mat: mat):
    """Two cubes of 0.4 m, as far to the left as to the right. The material of the green one moves its surface."""
    for name, x, colour, method in (("comp__170__pillar", -1.0, GREEN, "DISPLACEMENT"), ("comp__171__post", 1.0, MAGENTA, "BUMP")):
        cube = box(name, (0.4, 0.4, 0.4), (x, -0.7, 1.0), 1.0)
        cube.data.materials.append(change(moving(glow(colour), method)))
        scene.collection.objects.link(cube)


def moved_surface_grouped(scene):
    """The same, with all nodes of each material in one group."""
    moved_surface(scene, in_one_group)


def with_material(add, link, shape, mat):
    given = add("GeometryNodeSetMaterial")
    given.inputs["Material"].default_value = mat
    link(shape, given.inputs["Geometry"])
    return given.outputs[0]


def moved_surface_of_nodes(scene):
    """Three cubes that Geometry Nodes places and gives such a material: the object itself has none."""
    def build(add, link):
        return in_a_row(add, link, with_material(add, link, cube(add, 0.1), moving(glow(GREEN), "BOTH")))
    row = with_nodes(bpy.data.objects.new("comp__172__row", bpy.data.meshes.new("row")), node_tree(build))
    row.location = (0.0, 0.0, 1.0)
    scene.collection.objects.link(row)


def some_particles(scene):
    """Two objects that each stand on 40 still particles of a sheet, the same on both. The green one's sheet shows a quarter
    of them while working, and all when it renders."""
    for name, x, colour, shown in (("comp__173__some", -1.5, GREEN, 25), ("comp__174__all", 1.5, MAGENTA, 100)):
        sower = sheet((1.0, 1.0), (x, 0.0, 1.0))
        scene.collection.objects.link(sower)
        sower.show_instancer_for_render = False
        sower.modifiers.new("sown", "PARTICLE_SYSTEM")
        system = sower.particle_systems[0]
        system.seed, settings = 1, system.settings
        settings.type, settings.physics_type, settings.render_type = "EMITTER", "NO", "NONE"
        settings.count, settings.frame_start, settings.frame_end, settings.lifetime = 40, 1, 1, 1000
        settings.display_percentage = shown
        part = glowing(box(name, (0.1, 0.1, 0.1), (x, 0.0, 1.0), 1.0), colour)
        part.modifiers.new("stands", "PARTICLE_INSTANCE").object = sower
        scene.collection.objects.link(part)


def nodes_ask_for_camera(scene):
    """Two cubes made by Geometry Nodes: the green one shows where the scene's camera stands in front of the booth, the
    magenta one where a picture is so narrow that the design's own camera has a sensor more than 22 mm high."""
    camera = bpy.data.objects.new("design_camera", bpy.data.cameras.new("design_camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera

    def shown_if(add, link, vector, operation, limit, colour):
        split, compare, pick = add("ShaderNodeSeparateXYZ"), add("FunctionNodeCompare"), add("GeometryNodeSwitch")
        compare.data_type, compare.operation, pick.input_type = "FLOAT", operation, "GEOMETRY"
        compare.inputs[1].default_value = limit
        link(vector, split.inputs[0])
        link(split.outputs["Y"], compare.inputs[0])
        link(compare.outputs[0], pick.inputs[0])
        link(with_material(add, link, cube(add, 0.4), glow(colour)), pick.inputs[2])
        return pick.outputs[0]

    def in_front(add, link):
        info = add("GeometryNodeObjectInfo")
        link(add("GeometryNodeInputActiveCamera").outputs[0], info.inputs["Object"])
        return shown_if(add, link, info.outputs["Location"], "LESS_THAN", -3.0, GREEN)

    def narrow(add, link):
        info = add("GeometryNodeCameraInfo")
        info.inputs["Camera"].default_value = camera
        return shown_if(add, link, info.outputs["Sensor"], "GREATER_THAN", 22.0, MAGENTA)

    for name, x, build in (("comp__175__near", -1.0, in_front), ("comp__176__narrow", 1.0, narrow)):
        part = with_nodes(bpy.data.objects.new(name, bpy.data.meshes.new(name)), node_tree(build))
        part.location = (x, 0.0, 1.0)
        scene.collection.objects.link(part)


def crowd(scene):
    """More copies than the app reads nodes, 0.1 mm apart, so the ones left out do not change the
    booth's size, then a placed counter."""
    grass(scene, 25_000, 0.0001)
    counter(scene)


def crowd_on_hidden_copies(scene):
    """The same, each cube on a copy of its own that no camera sees: the cubes are the crowd all the same."""
    stalk = bpy.data.collections.new("stalk")
    stalk.objects.link(box("flower", (0.1, 0.1, 0.1), (0.0, 0.0, 0.0), 1.0))
    holder = spare_part(scene, empty_placing("holder", stalk, (0.0, 0.0, 0.0)))
    holder.visible_camera = False
    lawn = with_nodes(bpy.data.objects.new("comp__75__grass", bpy.data.meshes.new("grass")), row_of(holder, 25_000, 0.0001))
    lawn.location = (-2.5, 0.0, 0.5)
    scene.collection.objects.link(lawn)
    counter(scene)


def turned_crowd(scene):
    """The same with turned and stretched copies: fewer of them fit in the scene description the app reads."""
    grass(scene, 25_000, 0.0001, turned=True)
    counter(scene)


def on_corners(scene, child, how="VERTS"):
    """A 0.5 m cube that places the child on each of its 8 corners, or 6 faces."""
    return placing_child(scene.collection, "comp__90__cube", box("cube", (0.5, 0.5, 0.5), (-2.0, 0.0, 1.0), 1.0), child, how)


def rail_with_knobs(name, centre):
    """A 0.2 m box and three 0.1 m cubes that Geometry Nodes places along x."""
    return with_nodes(box(name, (0.2, 0.2, 0.2), centre, 1.0), node_tree(knobs))


def texts_on_corners(scene):
    on_corners(scene, text("comp__91__sign", "A"))


def nodes_on_corners(scene):
    on_corners(scene, rail_with_knobs("comp__91__rail", (0.0, 0.0, 0.0)))


def copies_on_faces(scene):
    """A collection that is shown too, placed on each face; its rail has copies made by Geometry Nodes."""
    stand = bpy.data.collections.new("stand")
    scene.collection.children.link(stand)
    stand.objects.link(rail_with_knobs("comp__92__rail", (1.0, 0.0, 0.3)))
    on_corners(scene, empty_placing("comp__91__copy", stand, (0.0, 0.0, 0.0)), "FACES")


def grandchild_of_corners(scene):
    """A tray on each corner, and a cup that hangs from the tray: Blender puts a cup on each corner too, and draws the cup
    itself where it stands."""
    tray = box("comp__91__tray", (0.2, 0.2, 0.05), (0.0, 0.0, 0.0), 1.0)
    on_corners(scene, tray)
    cup = box("comp__92__cup", (0.1, 0.1, 0.1), (0.0, 0.5, 0.1), 1.0)
    cup.parent = tray
    scene.collection.objects.link(cup)


def leaves_on_a_hidden_pot(scene):
    """A pot that does not show itself (Show Emitter is off) with three leaves on it, and the leaf itself."""
    pot = box("comp__93__pot", (0.4, 0.4, 0.4), (0.0, 0.0, 0.5), 1.0)
    leaf = box("comp__94__leaf", (0.05, 0.05, 0.05), (0.0, 1.0, 0.5), 1.0)
    for part in (pot, leaf):
        scene.collection.objects.link(part)
    three_on(pot, leaf)
    pot.show_instancer_for_render = False


def tags_on_copies_that_place_nothing(scene):
    """A tag on a copy of an empty collection, and one on a switched-off copy of a chair. Both collections have an offset
    of 10 m, so a tag that is moved by it leaves the booth."""
    for number, parts in ((95, ()), (96, (box("chair", (0.4, 0.4, 0.8), (0.0, 0.0, 0.0), 1.0),))):
        source = bpy.data.collections.new("source")
        source.instance_offset = (10.0, 0.0, 0.0)
        for part in parts:
            source.objects.link(part)
        copy = place(scene, f"comp__{number + 10}__copy", source, (1.0, 0.0, 0.0))
        copy.hide_render = bool(parts)
        tag = box(f"comp__{number}__tag", (0.2, 0.2, 0.2), (0.0, number - 95.5, 0.5), 1.0)
        tag.parent = copy
        scene.collection.objects.link(tag)


def things_that_do_not_render(scene):
    """The ball of a switched-off cube, a ball placed with a base while its cube is elsewhere, and a rail that does not
    show itself. That second cube, the base and the rail's three knobs do render."""
    origin = (0.0, 0.0, 0.0)
    off = placing_child(scene.collection, "comp__97__cube", box("off", (0.5, 0.5, 0.5), (-2.0, 0.0, 1.0), 1.0),
                        box("comp__98__ball", (0.1, 0.1, 0.1), origin, 1.0), "VERTS")
    off.hide_render = True
    cube = box("comp__99__cube", (0.5, 0.5, 0.5), (0.0, 0.0, 1.0), 1.0)
    cube.instance_type = "VERTS"
    scene.collection.objects.link(cube)
    ball = box("comp__100__ball", (0.1, 0.1, 0.1), origin, 1.0)
    ball.parent = cube
    source = bpy.data.collections.new("source")
    for part in (ball, box("base", (0.3, 0.3, 0.3), origin, 1.0)):
        source.objects.link(part)
    place(scene, "comp__101__copy", source, (1.5, 0.0, 0.5))
    rail = rail_with_knobs("comp__102__rail", (0.0, -1.0, 0.5))
    rail.show_instancer_for_render = False
    scene.collection.objects.link(rail)


def copy_on_its_own_part(scene):
    """A copy of a collection that hangs from the chair in that same collection: Blender draws two chairs."""
    chairs = bpy.data.collections.new("chairs")
    scene.collection.children.link(chairs)
    chair = box("comp__103__chair", (0.4, 0.4, 0.8), (0.0, 0.0, 0.5), 1.0)
    chairs.objects.link(chair)
    place(scene, "comp__104__copy", chairs, (2.0, 0.0, 0.0)).parent = chair


def leaning_parts(scene):
    """A leg and a flat sign, each turned in its collection, which an empty stretched 2 to 1 places inside another placed
    collection: they lean, which no single place in a .glb can."""
    leg = box("comp__92__leg", (2.0, 0.1, 0.1), (0.0, 0.0, 0.0), 1.0)
    leg.rotation_euler = (0.0, 0.0, math.radians(30))
    sign = sheet((1.0, 0.6), (0.0, 0.0, 0.0))
    sign.rotation_euler = (math.radians(20), math.radians(40), math.radians(30))
    for name, part, at in (("comp__91__stand", leg, (0.0, 0.0, 1.0)), ("comp__114__board", sign, (0.0, 0.0, 2.0))):
        held, outer = bpy.data.collections.new("held"), bpy.data.collections.new("outer")
        held.objects.link(part)
        inner = empty_placing("inner", held, (0.0, 0.0, 0.0))
        inner.scale = (2.0, 1.0, 1.0)
        outer.objects.link(inner)
        place(scene, name, outer, at)


def many_chairs(scene):
    """200 placed chairs of 45 pieces: far more copies than most booths, and none too many."""
    chairs = bpy.data.collections.new("chairs")
    for index in range(45):
        chairs.objects.link(box(f"piece_{index}", (0.1, 0.1, 0.01), (0.0, 0.0, 0.02 * index), 1.0))
    for index in range(200):
        place(scene, f"comp__{200 + index}__chair", chairs, (-2.8 + 0.28 * (index % 20), -1.4 + 0.28 * (index // 20), 0.1))


PLACED = (nodes_in_a_copy, only_nodes_in_a_copy, line_nodes_in_a_copy, corners_in_a_copy, ball_on_corners, texts_on_corners,
          nodes_on_corners, copies_on_faces, grandchild_of_corners, leaves_on_a_hidden_pot, tags_on_copies_that_place_nothing,
          things_that_do_not_render, copy_on_its_own_part, leaning_parts, many_chairs)
MISSING = (hair, points, smoke, strands, crowd, crowd_on_hidden_copies, turned_crowd, knobs_beside_a_chair,
           corners_in_a_collection_placed_whole, keyed_switch, moved_surface, moved_surface_grouped, moved_surface_of_nodes,
           some_particles, nodes_ask_for_camera)


def one_each(what, builds):
    for build in builds:
        build(floor_and_wall())
        save(f"{what}_{build.__name__}.blend")


def two_on_corners():
    """A stand without a part name, with a chair and a table on each corner and a copy of an empty collection beside them.
    Blender numbers a corner's copies by the corner alone, so all three have the same numbers. And a sheet with a stool and
    a lamp on its one face; the lamp's own empty does not show itself (Show Instancer is off), what it places does."""
    scene = floor_and_wall()
    stand = box("stand", (1.0, 1.0, 1.0), (-1.5, 0.0, 1.0), 1.0)
    stand.instance_type = "VERTS"
    scene.collection.objects.link(stand)
    face = sheet((0.5, 0.5), (1.5, 0.0, 1.0))
    face.instance_type = "FACES"
    scene.collection.objects.link(face)
    for name, size, below in (
            ("comp__110__chair", (0.2, 0.2, 0.3), stand), ("comp__111__nothing", None, stand),
            ("comp__112__table", (0.4, 0.3, 0.2), stand), ("comp__115__stool", (0.3, 0.3, 0.4), face),
            ("comp__119__lamp", (0.1, 0.1, 0.6), face)):
        source = bpy.data.collections.new("source")
        if size:
            source.objects.link(box("piece", size, (0.0, 0.0, 0.0), 1.0))
        copy = place(scene, name, source, (0.0, 0.0, 0.0))
        copy.parent, copy.show_instancer_for_render = below, not name.endswith("lamp")
    save("two_on_corners.blend")


def in_order():
    """Parts linked out of order, and a light and a camera with part names; a shade hangs from the light."""
    scene = floor_and_wall()
    for number in (11, 2, 10, 1, 3):
        scene.collection.objects.link(box(f"comp__{number}__part", (0.1, 0.1, 0.1), (0.2 * number, 0.0, 0.5), 1.0))
    light = bpy.data.objects.new("comp__5__spotlight", bpy.data.lights.new("spotlight", "SPOT"))
    camera = bpy.data.objects.new("comp__6__camera", bpy.data.cameras.new("camera"))
    shade = box("comp__4__shade", (0.3, 0.3, 0.3), (0.0, 0.0, 0.0), 1.0)
    shade.parent, light.location = light, (-1.0, 0.0, 2.0)
    for thing in (light, camera, shade):
        scene.collection.objects.link(thing)
    save("in_order.blend")


def posed():
    """A sail that a shape key makes twice as wide as its mesh, in a colour set on the object and not on the mesh. The colour
    has Holdout nodes that it does not use."""
    scene = floor_and_wall()
    sail = box("comp__107__sail", (0.4, 0.4, 0.4), (0.0, 0.0, 0.5), 1.0)
    scene.collection.objects.link(sail)
    sail.shape_key_add(name="Basis")
    wide = sail.shape_key_add(name="Wide")
    for point in wide.data:
        point.co.x *= 2
    wide.value = 1.0
    sail.data.materials.append(None)
    slot = sail.material_slots[0]
    slot.link, slot.material = "OBJECT", with_unused_holdouts(moving(bpy.data.materials.new("sail_colour"), "BUMP"))
    save("posed.blend")


def linked_shapes():
    """Three texts that share one text, the last made thicker by a modifier of its own, and two cables that share one curve."""
    scene = floor_and_wall()
    logo, cable = text("comp__130__logo", "SQAG"), line("comp__133__cable", 1.0, 0.05)
    things = [logo, bpy.data.objects.new("comp__131__logo", logo.data), bpy.data.objects.new("comp__132__thick", logo.data),
              cable, bpy.data.objects.new("comp__134__cable", cable.data)]
    for index, thing in enumerate(things):
        thing.location = (0.0, 0.0, 0.3 + 0.4 * index)
        scene.collection.objects.link(thing)
    things[2].modifiers.new("thick", "SOLIDIFY").thickness = 0.2
    save("linked_shapes.blend")


def bent_texts():
    """Two pairs of texts, each pair sharing one text. The first two are spread along the same 4 m line, one of them at half
    size: Blender works out where the letters stand from the size of the object. The others hang from the same lattice,
    which bends only the second and makes it twice as wide."""
    scene = floor_and_wall()
    guide = line("guide", 4.0, 0.0)
    half = text("comp__155__half", "SQAG")
    half.data.follow_curve, half.data.align_x, half.scale = guide, "FLUSH", (0.5, 0.5, 0.5)
    whole = bpy.data.objects.new("comp__156__whole", half.data)
    cage = bpy.data.objects.new("cage", bpy.data.lattices.new("cage"))
    cage.data.interpolation_type_u = "KEY_LINEAR"
    for point in cage.data.points:
        point.co_deform.x *= 2
    straight = text("comp__157__straight", "SQAG")
    bent = bpy.data.objects.new("comp__158__bent", straight.data)
    for index, thing in enumerate((guide, half, whole, cage)):
        thing.location = (-2.0, 0.0, 0.3 + 0.4 * index)
        scene.collection.objects.link(thing)
    for thing, how in ((straight, "OBJECT"), (bent, "LATTICE")):
        thing.location, thing.scale = (-0.4, 0.0, 0.0), (0.25, 0.25, 0.25)
        thing.parent = cage
        thing.parent_type = how
        scene.collection.objects.link(thing)
    save("bent_texts.blend")


def smooth(name, x, working, rendering):
    """A 1 m cube that Subdivision makes rounder and so smaller; each pair is whether it is on, and its number."""
    cube = box(name, (1.0, 1.0, 1.0), (x, 0.7, 0.6), 1.0)
    modifier = cube.modifiers.new("smooth", "SUBSURF")
    (modifier.show_viewport, modifier.levels), (modifier.show_render, modifier.render_levels) = working, rendering
    return cube


def turned(name, x):
    """An upright edge turned round into a post: 3 steps while working, 16 when it renders."""
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(0.3, 0.0, 0.0), (0.3, 0.0, 0.5)], [(0, 1)], [])
    post = bpy.data.objects.new(name, mesh)
    post.location = (x, -0.7, 0.1)
    modifier = post.modifiers.new("turn", "SCREW")
    modifier.steps, modifier.render_steps = 3, 16
    return post


def arch(name, x):
    """A tube 0.65 m high that is straight, and so 0.1 m high, while working."""
    data = bpy.data.curves.new(name, "CURVE")
    data.dimensions, data.bevel_depth = "3D", 0.05
    points = data.splines.new("BEZIER").bezier_points
    points.add(1)
    for point, side in zip(points, (-0.4, 0.4)):
        point.co, point.handle_left, point.handle_right = (side, 0.0, 0.0), (side, 0.0, 0.8), (side, 0.0, 0.8)
    data.resolution_u, data.render_resolution_u = 1, 12
    obj = bpy.data.objects.new(name, data)
    obj.location = (x, -0.7, 0.1)
    return obj


def larger_while_working(add, link):
    """A 0.4 m cube; 0.8 m for whoever works in the file (the node Is Viewport)."""
    pick = add("GeometryNodeSwitch")
    pick.input_type = "GEOMETRY"
    link(add("GeometryNodeIsViewport").outputs[0], pick.inputs[0])
    link(cube(add, 0.4), pick.inputs[1])
    link(cube(add, 0.8), pick.inputs[2])
    return pick.outputs[0]


def nothing(add, link):
    return add("GeometryNodeJoinGeometry").outputs[0]


def kept_twice():
    """Parts for which the file keeps one setting for working in it and one for rendering. The lamp glows green and is gone
    while working; the crate glows magenta and is gone when it renders. The crumb glows magenta inside a corner of a cube
    without subdivision steps: only Adaptive Subdivision, which is for pictures alone, would round that corner off."""
    scene = floor_and_wall()
    on, off = (True, 2), (False, 2)
    lamp = with_nodes(glowing(box("comp__149__lamp", (0.3, 0.3, 0.3), (0.0, 0.0, 2.2), 1.0), (0.0, 1.0, 0.0)), node_tree(nothing))
    crate = with_nodes(glowing(box("comp__150__crate", (0.6, 0.6, 0.6), (0.0, 0.0, 1.5), 1.0), (1.0, 0.0, 1.0)), node_tree(nothing))
    for part, renders in ((lamp, False), (crate, True)):
        part.modifiers["nodes"].show_render, part.modifiers["nodes"].show_viewport = renders, not renders
    ball = bpy.data.objects.new("comp__148__ball", bpy.data.metaballs.new("ball"))
    ball.data.elements.new().radius = 0.5
    ball.data.update_method, ball.location = "NEVER", (2.5, -0.7, 1.2)
    bpy.ops.surface.primitive_nurbs_surface_sphere_add(radius=0.1, location=(2.4, 0.7, 1.6))
    shade = bpy.context.object
    shade.name, shade.data.splines[0].hide = "comp__152__shade", True
    adaptive = smooth("comp__153__adaptive", 2.4, (True, 0), (True, 0))
    adaptive.modifiers["smooth"].use_adaptive_subdivision = True
    crumb = glowing(box("comp__154__crumb", (0.14, 0.14, 0.14), (2.4 - 0.41, 0.7 - 0.41, 0.6 + 0.41), 1.0), (1.0, 0.0, 1.0))
    plant, leaf = (box(name, (side, side, side), at, 1.0) for name, side, at in (
        ("comp__146__plant", 0.3, (1.7, -0.7, 0.3)), ("comp__147__leaf", 0.05, (1.7, -0.2, 0.3))))
    for part in (smooth("comp__140__smooth_when_rendered", -2.3, off, on), smooth("comp__141__smooth_while_working", -1.1, on, off),
                 smooth("comp__142__smoother_when_rendered", 0.1, (True, 0), on), smooth("comp__143__always_smooth", 1.3, on, on),
                 turned("comp__144__post", -2.3), arch("comp__145__arch", -1.2),
                 with_nodes(box("comp__151__block", (0.1, 0.1, 0.1), (0.3, -0.7, 0.6), 1.0), node_tree(larger_while_working)),
                 plant, leaf, ball, lamp, crate, adaptive, crumb):
        scene.collection.objects.link(part)
    three_on(plant, leaf)
    settings = plant.particle_systems[0].settings
    settings.count, settings.display_percentage = 10, 10
    save("kept_twice.blend")


def edited():
    """Two cubes, both being edited when the file was saved. Opening it puts them back into that."""
    scene = floor_and_wall()
    for name, x in (("comp__160__crate", -1.0), ("comp__161__stool", 1.0)):
        cube = box(name, (0.5, 0.5, 0.5), (x, 0.0, 0.3), 1.0)
        scene.collection.objects.link(cube)
        cube.select_set(True)
        bpy.context.view_layer.objects.active = cube
    bpy.ops.object.mode_set(mode="EDIT")
    save("edited.blend")


def no_glow_on_others(obj):
    """The floor and the wall do not see it: they would turn magenta in the light."""
    obj.visible_diffuse = obj.visible_glossy = False
    return obj


def hidden_from_camera():
    """Things that a camera does not see when Cycles renders, though they still cast a shadow: a card that reaches past the
    floor, with a tag that it does see; a frame in a placed chair; a placed copy of a lamp; a rail that places knobs and
    does not show itself, with a flag that a camera does see; and more blades than Blender may list before copies are cut.
    The card, the frame and the lamp glow magenta, the tag and the flag green."""
    def hidden(obj):
        obj.visible_camera = False
        return no_glow_on_others(obj)
    scene = floor_and_wall()
    card = hidden(glowing(box("comp__177__card", (8.0, 0.1, 1.0), (0.0, 0.0, 1.5), 1.0), MAGENTA))
    tag = glowing(box("comp__178__tag", (0.3, 0.3, 0.3), (0.0, -1.0, 0.0), 1.0), GREEN)
    tag.parent = card
    chair, lamp = bpy.data.collections.new("chair"), bpy.data.collections.new("lamp")
    chair.objects.link(box("seat", (0.4, 0.4, 0.5), (0.0, 0.0, 0.3), 1.0))
    chair.objects.link(hidden(glowing(box("frame", (0.6, 0.6, 0.6), (0.0, 0.0, 0.35), 1.0), MAGENTA)))
    lamp.objects.link(glowing(box("bulb", (0.3, 0.3, 0.3), (0.0, 0.0, 0.3), 1.0), MAGENTA))
    for thing in (card, tag):
        scene.collection.objects.link(thing)
    place(scene, "comp__179__chair", chair, (-2.0, -1.0, 0.0))
    hidden(place(scene, "comp__180__lamp", lamp, (2.0, -1.0, 0.0)))
    rail = hidden(rail_with_knobs("comp__181__rail", (1.0, -1.0, 1.0)))
    rail.show_instancer_for_render = False
    flag = glowing(box("comp__182__flag", (0.2, 0.2, 0.2), (0.0, 0.0, 0.5), 1.0), GREEN)
    flag.parent = rail
    for thing in (rail, flag):
        scene.collection.objects.link(thing)
    hidden(grass(scene, 81_000, 0.00006))
    scene.render.engine = "CYCLES"  # a new file has EEVEE, which would show the lamp and the knobs
    save("hidden_from_camera.blend")


def only_a_shadow():
    """Things of which the file's own render shows no more than a shadow. Shadow Catcher: a ground that reaches past the floor,
    a mat in a placed chair and a placed copy of a lamp. Indirect Only: a collection with a light card, which holds a tag in
    another collection, and one with a stool, 10 m away, that a copy elsewhere places: the copy shows. What must not show is
    magenta, the stool green."""
    def catcher(obj):
        obj.is_shadow_catcher = True
        return no_glow_on_others(obj)

    def indirect_only(name, obj):
        made = bpy.data.collections.new(name)
        scene.collection.children.link(made)
        made.objects.link(obj)
        bpy.context.view_layer.layer_collection.children[name].indirect_only = True
        return made
    scene = floor_and_wall()
    ground = catcher(box("comp__190__ground", (9.0, 9.0, 0.02), (0.0, 0.0, -0.05), 1.0))
    plain = bpy.data.materials.new("plain")
    plain.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = MAGENTA + (1.0,)
    ground.data.materials.append(plain)
    chair, lamp = bpy.data.collections.new("chair"), bpy.data.collections.new("lamp")
    chair.objects.link(box("seat", (0.4, 0.4, 0.5), (0.0, 0.0, 0.4), 1.0))
    chair.objects.link(catcher(glowing(box("mat", (0.8, 0.8, 0.02), (0.0, 0.0, 0.1), 1.0), MAGENTA)))
    lamp.objects.link(no_glow_on_others(glowing(box("bulb", (0.3, 0.3, 0.3), (0.0, 0.0, 0.3), 1.0), MAGENTA)))
    scene.collection.objects.link(ground)
    place(scene, "comp__191__chair", chair, (-2.0, -0.8, 0.0))
    catcher(place(scene, "comp__192__lamp", lamp, (2.0, -0.8, 0.0)))
    card = no_glow_on_others(glowing(box("comp__193__card", (8.0, 0.1, 1.0), (0.0, 0.0, 1.5), 1.0), MAGENTA))
    tag = box("comp__194__tag", (0.3, 0.3, 0.3), (0.0, -1.0, 0.0), 1.0)
    tag.parent = card
    indirect_only("light_cards", card)
    scene.collection.objects.link(tag)
    stool = glowing(box("comp__195__stool", (0.3, 0.3, 0.6), (10.0, 0.0, 0.4), 1.0), GREEN)
    place(scene, "comp__196__stool", indirect_only("stools", stool), (-9.0, -0.8, 0.0))
    for name, engine in (("only_a_shadow.blend", "CYCLES"), ("only_a_shadow_eevee.blend", "BLENDER_EEVEE")):
        scene.render.engine = engine
        save(name)


def shown_by_another_engine():
    """What is hidden from the camera and shows all the same. EEVEE does not ask what places a copy: a banner is placed by an
    empty that is hidden. Workbench asks nothing: a hidden pillar. Both stand off the floor, so they would change the size."""
    scene = floor_and_wall()
    banner = bpy.data.collections.new("banner")
    banner.objects.link(box("cloth", (1.0, 0.1, 1.5), (0.0, 0.0, 0.8), 1.0))
    place(scene, "comp__200__banner", banner, (5.0, 0.0, 0.0)).visible_camera = False
    scene.render.engine = "BLENDER_EEVEE"
    save("only_eevee_shows.blend")
    scene = floor_and_wall()
    pillar = box("comp__201__pillar", (0.4, 0.4, 3.0), (-4.0, 0.0, 1.5), 1.0)
    pillar.visible_camera = False
    scene.collection.objects.link(pillar)
    scene.render.engine = "BLENDER_WORKBENCH"
    save("only_workbench_shows.blend")


def holes():
    """A panel in a collection set to Holdout and a card in one set to Indirect Only as well: the file's own render, with
    Cycles, shows a hole for each. Both glow magenta, which no picture may show, and a tag in plain view green. Workbench,
    which knows no Holdout, shows the same scene without a hole; and so does EEVEE a banner that an empty set to Holdout
    places. Of those only the pictures, which Cycles makes, have a hole."""
    scene = floor_and_wall()
    for name, obj, indirect in (("cut_out", box("comp__202__panel", (1.0, 0.1, 1.0), (-1.5, -0.8, 1.0), 1.0), False),
                                ("cut_out_light", box("comp__203__card", (0.8, 0.1, 0.6), (1.5, -0.8, 1.0), 1.0), True)):
        made = bpy.data.collections.new(name)
        scene.collection.children.link(made)
        made.objects.link(no_glow_on_others(glowing(obj, MAGENTA)))
        layer = bpy.context.view_layer.layer_collection.children[name]
        layer.holdout, layer.indirect_only = True, indirect
    scene.collection.objects.link(glowing(box("comp__204__tag", (0.3, 0.3, 0.3), (0.0, -1.0, 0.5), 1.0), GREEN))
    for name, engine in (("holes.blend", "CYCLES"), ("holes_workbench.blend", "BLENDER_WORKBENCH")):
        scene.render.engine = engine
        save(name)
    scene = floor_and_wall()
    banner = bpy.data.collections.new("banner")
    banner.objects.link(no_glow_on_others(glowing(box("cloth", (1.0, 0.1, 1.5), (0.0, 0.0, 0.8), 1.0), MAGENTA)))
    place(scene, "comp__205__banner", banner, (0.0, -0.8, 0.0)).is_holdout = True
    scene.collection.objects.link(glowing(box("comp__204__tag", (0.3, 0.3, 0.3), (2.0, -1.0, 0.5), 1.0), GREEN))
    scene.render.engine = "BLENDER_EEVEE"
    save("hole_eevee.blend")


def hole_materials():
    """A panel with a Holdout material, in a file that renders with Cycles, and the same with all nodes of the material in one
    group, its output too; and, in one that renders with EEVEE, a crate that Geometry Nodes makes and gives such a material,
    with the Holdout in a node group: the object itself has none. A tag in plain view is green."""
    def panel(mat):
        made = box("comp__206__panel", (1.0, 0.1, 1.0), (0.0, -0.8, 1.0), 1.0)
        made.data.materials.append(mat)
        return made

    def crate():
        made = with_nodes(bpy.data.objects.new("comp__207__crate", bpy.data.meshes.new("crate")), node_tree(
            lambda add, link: with_material(add, link, cube(add, 0.6), cut_out("cut_out_by_a_group", grouped=True))))
        made.location = (0.0, -0.8, 1.0)
        return made
    for name, build, engine in (("hole_material", lambda: panel(cut_out("cut_out")), "CYCLES"),
                                ("hole_material_grouped", lambda: panel(in_one_group(cut_out("cut_out"))), "CYCLES"),
                                ("hole_material_of_nodes", crate, "BLENDER_EEVEE")):
        scene = floor_and_wall()
        scene.collection.objects.link(build())
        scene.collection.objects.link(glowing(box("comp__204__tag", (0.3, 0.3, 0.3), (2.0, -1.0, 0.5), 1.0), GREEN))
        scene.render.engine = engine
        save(f"{name}.blend")


def placed_whole(scene, source, count):
    """The collection placed so many times as a whole by Geometry Nodes, 1 m apart."""
    def build(add, link):
        picked = add("GeometryNodeCollectionInfo")
        picked.inputs["Collection"].default_value = source
        return in_a_row(add, link, picked.outputs[0], count, apart=1.0)
    scene.collection.objects.link(with_nodes(box("scatter", (0.1, 0.1, 0.1), (0.0, 0.0, 0.0), 1.0), node_tree(build)))


def collection_placed_whole():
    """A collection with a chair, a text and a curve, placed three times as a whole by Geometry Nodes."""
    scene = floor_and_wall()
    source = bpy.data.collections.new("source")
    for thing in (box("comp__120__chair", (0.2, 0.2, 0.3), (0.0, 0.0, 0.5), 1.0), text("comp__121__sign", "A"),
                  line("comp__122__rail", 0.3, 0.02, height=1.0)):
        source.objects.link(thing)
    placed_whole(scene, source, 3)
    save("collection_placed_whole.blend")


def every_file():
    exports()
    hostile()
    linked()
    hungry()
    visibility()
    big_facts()
    copies("copies.blend", 1.0)
    copies("copies_cm.blend", 0.01)
    kept()
    outlined()
    instancers()
    nested_instancers()
    undrawn()
    two_on_corners()
    in_order()
    posed()
    linked_shapes()
    bent_texts()
    collection_placed_whole()
    kept_twice()
    edited()
    hidden_from_camera()
    only_a_shadow()
    shown_by_another_engine()
    holes()
    hole_materials()
    one_each("placed", PLACED)
    one_each("missing", MISSING)


if ASKED:
    asked_for(ASKED)
else:
    every_file()
print("SQAG_FIXTURES_DONE")
