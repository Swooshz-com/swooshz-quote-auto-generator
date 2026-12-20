"""Runs inside Blender (never in the web app): one 3D file to pictures, measurements and a .glb.

Started only by service.py as
    blender -b -Y --factory-startup --offline-mode --python-exit-code 3 --python convert.py -- KIND INPUT OUT THREADS FACTS_LIMIT
Every input is untrusted. Scripts in the file never run: -Y and use_scripts=False keep text blocks and
Python drivers off, and the file's own scenes are never rendered or exported. The file's objects are
moved into a new scene built here, so its render settings (Freestyle, compositor File Output nodes,
sequencer, OSL shaders, output paths) are left behind, and every scene's Freestyle is switched off
as well. Outside files the model names (linked .blend libraries, images, texts) are not followed
here; the container holds nothing else to find (docs/blender-helper.md).

Only what the file's own scene renders is measured, exported and pictured: collections the designer
excluded from its view layer stay excluded, and objects or collections switched off for rendering stay out,
even when they show in the viewport (and the other way round). The same holds inside placed copies of a
collection. Loose points, loose edges and lines without thickness are not drawn, so they are not measured.

Writes into OUT: facts.json (at most FACTS_LIMIT bytes, trimmed to fit), model.glb and view-<name>.jpg for
each view in VIEWS.
Exit codes: 0 done; 3 the file could not be read (any uncaught error); 4 nothing measurable to show.
"""
import json
import math
import os
import re
import sys

import bpy
from mathutils import Matrix, Vector

FACTS_SCHEMA = "sqag.helper-facts/1"
VIEWS = (
    # name, camera direction from the model's centre (Blender: +Z up, front looks along +Y)
    ("front", (0.0, -1.0, 0.2)),
    ("left", (-1.0, -1.0, 0.7)),
    ("right", (1.0, -1.0, 0.7)),
    ("top", (0.0, 0.0, 1.0)),
)
LONG_EDGE = 1600
SHORT_EDGE = 1067
# Low samples with denoising: 8 samples and the fast denoiser looked clean on the test booth and took
# about a third of the time of 16 samples with the default denoiser (docs/blender-helper.md, measurements).
SAMPLES = 8
FRAME_MARGIN = 1.08
JPEG_QUALITY = 85
MAX_OBJECTS = 500
MAX_PROPERTIES = 16
TEXT_LIMIT = 120
# Shapes whose faces Blender works out from their outline; the rest of GEOMETRY is measured by its stated bounds.
OUTLINED = {"CURVE", "SURFACE", "FONT"}
GEOMETRY = {"MESH", "CURVE", "SURFACE", "META", "FONT", "CURVES", "POINTCLOUD", "VOLUME"}
UNIT_SYSTEMS = {"METRIC", "IMPERIAL"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
EXIT_EMPTY = 4


def plain(value):
    return _CONTROL.sub(" ", str(value))[:TEXT_LIMIT]


def finite(value):
    number = float(value)
    return round(number, 6) if math.isfinite(number) else None


def switch_off_scripted_rendering():
    """Freestyle runs its style modules even with auto-run off (Blender manual, Scripting & Security)."""
    for scene in bpy.data.scenes:
        scene.render.use_freestyle = False
        scene.render.use_compositing = False
        scene.render.use_sequencer = False
        if hasattr(scene, "cycles"):
            scene.cycles.shading_system = False


def load(kind, path):
    """Load or import the file. Returns (source scene, its view layer, unit scale to metres or None, notes)."""
    notes = set()
    if kind == "blend":
        bpy.ops.wm.open_mainfile(filepath=path, load_ui=False, use_scripts=False)
        switch_off_scripted_rendering()
        scene = bpy.context.scene
        units = scene.unit_settings
        scale = float(units.scale_length)
        known = units.system in UNIT_SYSTEMS and math.isfinite(scale) and 1e-4 <= scale <= 1e4
        missing_outside_files(notes)
        return scene, bpy.context.view_layer, (scale if known else None), notes
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if kind == "fbx":
        # Blender's C++ FBX importer applies the file's own unit scale, so sizes arrive in metres.
        bpy.ops.wm.fbx_import(filepath=path, global_scale=1.0, use_custom_props=True, use_anim=False)
        scale = 1.0
    elif kind == "obj":
        bpy.ops.wm.obj_import(filepath=path, global_scale=1.0, clamp_size=0.0)
        scale = None  # .obj states no unit
    elif kind == "3ds":
        import importlib
        sys.path.insert(0, os.environ["HELPER_ADDONS"])
        addon = importlib.import_module("io_scene_3ds")
        addon.register()
        bpy.ops.import_scene.max3ds(
            filepath=path, constrain_size=0.0, use_scene_unit=False, use_image_search=False,
            use_apply_transform=True, use_keyframes=False, use_cursor=False)
        scale = None  # .3ds states no unit
    elif kind == "glb":
        bpy.ops.import_scene.gltf(filepath=path, import_pack_images=True)
        scale = 1.0  # glTF is in metres by definition
    else:
        raise ValueError("unknown kind")
    switch_off_scripted_rendering()
    missing_outside_files(notes)
    return bpy.context.scene, bpy.context.view_layer, scale, notes


def missing_outside_files(notes):
    """Note outside files the model names but that are not here; paths are never echoed."""
    for library in bpy.data.libraries:
        if getattr(library, "is_missing", False) or not os.path.isfile(bpy.path.abspath(library.filepath)):
            notes.add("linked_file_missing")
    for image in bpy.data.images:
        if image.source in {"FILE", "SEQUENCE", "MOVIE"} and image.packed_file is None:
            if not os.path.isfile(bpy.path.abspath(image.filepath)):
                notes.add("image_file_missing")
    for text in bpy.data.texts:
        if not text.is_in_memory and text.filepath and not os.path.isfile(bpy.path.abspath(text.filepath)):
            notes.add("text_file_missing")


def clean_scene(source, view_layer):
    """A new scene holding the source scene's collections and objects, showing what the source view layer
    renders; every other scene is removed."""
    scene = bpy.data.scenes.new("sqag_helper")
    for child in source.collection.children:
        scene.collection.children.link(child)
    for obj in source.collection.objects:
        scene.collection.objects.link(obj)
    bpy.context.window.scene = scene
    copy_exclusions(view_layer.layer_collection, bpy.context.view_layer.layer_collection)
    show_only_what_renders()
    for other in list(bpy.data.scenes):
        if other != scene:
            bpy.data.scenes.remove(other)
    switch_off_scripted_rendering()
    return scene


def copy_exclusions(source, target):
    """The new view layer excludes the same collections as the source one (a new view layer includes all)."""
    matching = {child.collection.name_full: child for child in target.children}
    for child in source.children:
        match = matching.get(child.collection.name_full)
        if match is None:
            continue
        match.exclude = child.exclude  # set before the children: Blender copies a parent's value down to them
        copy_exclusions(child, match)


def show_only_what_renders():
    """Viewport visibility made equal to render visibility, so measuring (which reads the viewport) counts
    exactly what the pictures and the .glb show. Linked data cannot be changed and is left as it is."""
    for item in list(bpy.data.collections) + list(bpy.data.objects):
        if item.library is None and item.hide_viewport != item.hide_render:
            item.hide_viewport = item.hide_render


def to_metres(scene, scale):
    if scale is None or scale == 1.0:
        return
    grow = Matrix.Scale(scale, 4)
    for obj in scene.objects:
        if obj.parent is None:
            obj.matrix_world = grow @ obj.matrix_world
    bpy.context.view_layer.update()


def measure(scene):
    """World bounds of everything drawn, per-object sizes, counts. Blender axes: x width, y depth, z up."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    total = None
    per_object = {}
    local = {}  # each shape's corners in its own space, worked out once however often it is placed
    triangles = 0
    for instance in depsgraph.object_instances:
        obj = instance.object
        if obj.type not in GEOMETRY:
            continue
        shape = (obj.data if obj.type == "MESH" else obj.original).as_pointer()
        if shape not in local:
            local[shape] = drawn_corners(obj, depsgraph)
        if not local[shape]:
            continue
        corners = [instance.matrix_world @ corner for corner in local[shape]]
        box = (tuple(min(c[i] for c in corners) for i in range(3)), tuple(max(c[i] for c in corners) for i in range(3)))
        if not all(math.isfinite(v) for v in box[0] + box[1]):
            continue
        total = union(total, box)
        owner = (instance.parent if instance.is_instance and instance.parent else obj).original
        per_object[owner.name] = union(per_object.get(owner.name), box)
        if obj.type == "MESH":
            triangles += len(obj.data.loop_triangles)
    objects = []
    for obj in sorted(scene.objects, key=lambda item: item.name):
        if obj.name not in per_object:
            continue
        low, high = per_object[obj.name]
        objects.append({
            "name": plain(obj.name),
            "type": obj.type,
            "size": [finite(high[i] - low[i]) for i in range(3)],
            "properties": properties(obj),
        })
    return total, objects, triangles


def drawn_corners(obj, depsgraph):
    """Corners, in its own space, of the box around what an evaluated object draws; none when it has no faces."""
    if obj.type == "MESH":
        return face_corners(obj.data)
    if obj.type in OUTLINED:
        outlined = obj.original.evaluated_get(depsgraph)
        mesh = outlined.to_mesh()
        corners = face_corners(mesh) if mesh else []
        outlined.to_mesh_clear()
        return corners
    return [Vector(corner) for corner in obj.bound_box]


def face_corners(mesh):
    if not len(mesh.polygons):
        return []
    import numpy  # Blender's own copy; the tests that load this file outside Blender have none
    corners = numpy.empty(len(mesh.loops), dtype=numpy.int32)
    mesh.loops.foreach_get("vertex_index", corners)
    used = numpy.zeros(len(mesh.vertices), dtype=bool)
    used[corners] = True
    points = numpy.empty(3 * len(mesh.vertices), dtype=numpy.float32)
    mesh.vertices.foreach_get("co", points)
    points = points.reshape(-1, 3)[used]
    low, high = points.min(axis=0).tolist(), points.max(axis=0).tolist()
    return [Vector((x, y, z)) for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]


def union(box, other):
    if box is None:
        return other
    return (tuple(min(box[0][i], other[0][i]) for i in range(3)), tuple(max(box[1][i], other[1][i]) for i in range(3)))


def properties(obj):
    found = {}
    for key in sorted(obj.keys()):
        if len(found) >= MAX_PROPERTIES:
            break
        if not isinstance(key, str) or key.startswith("_"):
            continue
        value = obj[key]
        if isinstance(value, bool) or isinstance(value, int):
            found[plain(key)] = value if abs(int(value)) < 2 ** 53 else None
        elif isinstance(value, float):
            found[plain(key)] = finite(value)
        elif isinstance(value, str):
            found[plain(key)] = plain(value)
    return found


class PlacedCopiesAsRendered:
    """Keeps out of the .glb what Blender leaves out of a placed copy of a collection.

    The exporter checks the render switches of the scene's own objects, but takes everything inside a placed
    collection along. This is its own extension point (glTF2ExportUserExtension): the hook runs once every node
    is marked to be kept or left out, before the left-out ones are removed; a kept part whose parent goes moves
    up to the next kept one."""
    is_critical = True  # an error in here stops the export; the exporter only logs it otherwise
    ran = False

    def __init__(self):
        self._drawn = {}

    def gather_tree_filter_tag_hook(self, tree, export_settings):
        for root in tree.roots:
            self._mark(tree, root, None)
        PlacedCopiesAsRendered.ran = True

    def _mark(self, tree, key, drawn):
        """drawn: what the placed collection around this node draws; None for the scene's own objects, which the
        exporter has marked itself."""
        node = tree.nodes[key]
        if drawn is not None:
            thing = node.blender_object if node.blender_object is not None else node.original_object
            node.keep_tag = node.keep_tag and thing in drawn
        inside = None
        if node.blender_type == node.INST_COLLECTION and node.blender_object.instance_collection:
            inside = self._drawn_in(node.blender_object.instance_collection) if node.keep_tag else frozenset()
            node.keep_tag = bool(inside)
        for child in node.children:
            around = drawn
            if inside is not None and tree.nodes[child].blender_type == node.COLLECTION:
                around = frozenset()  # a child collection, listed again after its objects: a second copy of them
            elif inside is not None and node.children_type[child] == node.CHILDREN_IS_IN_COLLECTION:
                around = inside
            self._mark(tree, child, around)

    def _drawn_in(self, collection):
        key = collection.as_pointer()
        if key not in self._drawn:
            found = set()
            if not collection.hide_render:
                found.update(obj for obj in collection.objects if not obj.hide_render)
                for child in collection.children:
                    found |= self._drawn_in(child)
            self._drawn[key] = found
        return self._drawn[key]


def export_glb(out):
    # use_visible drops objects in collections the view layer excludes; the exporter walks every object in
    # the scene, and use_renderable alone checks only the objects' and collections' own render switches.
    # The exporter looks for extensions on each enabled add-on's module; its own is always one of them.
    sys.modules["io_scene_gltf2"].glTF2ExportUserExtension = PlacedCopiesAsRendered
    bpy.ops.export_scene.gltf(
        filepath=os.path.join(out, "model.glb"), export_format="GLB", use_active_scene=True,
        use_renderable=True, use_visible=True, export_cameras=False, export_lights=False, export_extras=False,
        export_yup=True, export_apply=True, export_animations=False, will_save_settings=False)
    if not PlacedCopiesAsRendered.ran:
        raise RuntimeError("the exporter did not check the placed copies")


def render_views(scene, box, out, threads):
    centre = Vector(tuple((box[0][i] + box[1][i]) / 2 for i in range(3)))
    radius = max((Vector(box[1]) - Vector(box[0])).length / 2, 0.01)
    corners = [Vector((x, y, z)) - centre for x in (box[0][0], box[1][0]) for y in (box[0][1], box[1][1])
               for z in (box[0][2], box[1][2])]
    rig = bpy.data.collections.new("sqag_helper_rig")
    scene.collection.children.link(rig)

    world = bpy.data.worlds.new("sqag_helper_world")
    background = world.node_tree.nodes.get("Background")
    background.inputs[0].default_value = (0.8, 0.8, 0.8, 1.0)
    background.inputs[1].default_value = 1.0
    scene.world = world

    sun = bpy.data.objects.new("sqag_helper_sun", bpy.data.lights.new("sqag_helper_sun", "SUN"))
    sun.data.energy = 3.0
    sun.rotation_euler = (math.radians(50), 0.0, math.radians(30))
    rig.objects.link(sun)

    camera = bpy.data.objects.new("sqag_helper_camera", bpy.data.cameras.new("sqag_helper_camera"))
    rig.objects.link(camera)
    scene.camera = camera
    across = math.tan(camera.data.angle / 2)
    upward = across * SHORT_EDGE / LONG_EDGE

    render = scene.render
    render.engine = "CYCLES"
    render.resolution_x, render.resolution_y, render.resolution_percentage = LONG_EDGE, SHORT_EDGE, 100
    render.threads_mode, render.threads = "FIXED", threads
    render.use_persistent_data = True
    render.film_transparent = False
    render.image_settings.file_format = "JPEG"
    render.image_settings.color_mode = "RGB"
    render.image_settings.quality = JPEG_QUALITY
    cycles = scene.cycles
    cycles.device = "CPU"
    cycles.samples = SAMPLES
    cycles.use_adaptive_sampling = True
    cycles.use_denoising = True
    cycles.denoiser = "OPENIMAGEDENOISE"
    cycles.denoising_prefilter = "FAST"
    cycles.denoising_quality = "BALANCED"
    cycles.max_bounces = 4
    cycles.diffuse_bounces = 2
    cycles.glossy_bounces = 2
    cycles.texture_limit_render = "2048"

    for name, direction in VIEWS:
        towards = Vector(direction).normalized()
        turn = (-towards).to_track_quat("-Z", "Y")
        right, up = turn @ Vector((1, 0, 0)), turn @ Vector((0, 1, 0))
        # Closest distance that keeps every corner of the bounds inside the picture.
        distance = max(c.dot(towards) + max(abs(c.dot(right)) / across, abs(c.dot(up)) / upward) for c in corners)
        distance = max(distance * FRAME_MARGIN, radius * 0.5)
        camera.location = centre + towards * distance
        camera.rotation_euler = turn.to_euler()
        camera.data.clip_start = max(distance - radius * 1.5, distance / 1000)
        camera.data.clip_end = distance + radius * 1.5
        render.filepath = os.path.join(out, f"view-{name}.jpg")
        bpy.ops.render.render(write_still=True)


def fit_facts(facts, limit):
    """The facts as JSON text of at most limit bytes. When they do not fit, custom properties are dropped
    first (last object first), then objects from the end, and the note objects_truncated is added: a large
    file still converts instead of being refused for its facts alone."""
    text = facts_json(facts)
    if len(text) <= limit:
        return text
    objects = [dict(item) for item in facts["objects"]]
    facts = dict(facts, objects=objects, notes=sorted(set(facts["notes"]) | {"objects_truncated"}))
    excess = len(facts_json(facts)) - limit
    for item in reversed(objects):
        if excess <= 0:
            break
        if item["properties"]:
            excess -= len(facts_json(item["properties"])) - len("{}")
            item["properties"] = {}
    while excess > 0 and objects:
        excess -= len(facts_json(objects.pop())) + (len(", ") if objects else 0)
    text = facts_json(facts)
    while len(text) > limit and objects:  # the sums above are exact; this only guards a mistake in them
        objects.pop()
        text = facts_json(facts)
    return text


def facts_json(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False)


def main():
    kind, path, out, threads, facts_limit = sys.argv[sys.argv.index("--") + 1:]
    source, view_layer, scale, notes = load(kind, path)
    scene = clean_scene(source, view_layer)
    to_metres(scene, scale)
    box, objects, triangles = measure(scene)
    if box is None:
        sys.exit(EXIT_EMPTY)
    if scale is None:
        notes.add("units_unknown")
    if len(objects) > MAX_OBJECTS:
        notes.add("objects_truncated")
    facts = {
        "schema": FACTS_SCHEMA,
        "blender": bpy.app.version_string,
        "kind": kind,
        "units": {"known": scale is not None, "scale_to_metres": None if scale is None else finite(scale)},
        "size": [finite(box[1][i] - box[0][i]) for i in range(3)],
        "counts": {"objects": len(objects), "triangles": triangles},
        "objects": objects[:MAX_OBJECTS],
        "views": [name for name, _ in VIEWS],
        "notes": sorted(notes),
    }
    export_glb(out)
    render_views(scene, box, out, int(threads))
    with open(os.path.join(out, "facts.json"), "w", encoding="ascii") as handle:
        handle.write(fit_facts(facts, int(facts_limit)))


if __name__ == "__main__":
    main()
