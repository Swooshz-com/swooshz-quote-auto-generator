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
collection, and for modifiers and other settings that a file keeps twice, once for working in it and once for
rendering: those for rendering count. Loose points, loose edges and lines without thickness are not drawn, so they
are not measured; nor is what is hidden from the camera, a Shadow Catcher or in a collection set to Indirect Only.
Drawn is the one list of all this, taken from what Blender itself lists when it draws; the .glb is written from
that list and nothing else, and the note parts_missing says when something drawn is not in it, may have another
size, or is measured though the pictures or the file's own render show a hole there (Holdout, set on a thing or a
collection or used in a material).

The file's own scene is never resized: sizes and the .glb are turned into metres on the way out.

Writes into OUT: facts.json (at most FACTS_LIMIT bytes, trimmed to fit), model.glb and view-<name>.jpg for
each view in VIEWS.
Exit codes: 0 done; 3 the file could not be read (any uncaught error); 4 nothing measurable to show.
"""
import heapq
import itertools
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
# What Blender draws where it lists it. A curve, surface, text or metaball is drawn as a mesh it lists apart.
DRAWN_AS_LISTED = {"MESH", "CURVES", "POINTCLOUD", "VOLUME"}
SHAPES = DRAWN_AS_LISTED | {"CURVE", "FONT", "SURFACE"}  # not a metaball: one shows as part of another
NO_NUMBER = 2**31 - 1  # fills up a copy's number (object_dupli.cc)
# What the app reads of a .glb: its nodes and the bytes of its scene description (webapp/model_intake.py, LIMITS). A
# crowd of copies (grass over a floor) is cut to fit; the scene's own objects never are.
MAX_NODES = 20_000
MAX_DESCRIPTION = 4 * 1024 * 1024
# The settings show_only_what_renders changes, and those it takes the values from. Blender works out a key frame or
# driver on one of them again after that, so sizes and pictures may still differ: noted (moves_what_is_kept_twice).
KEPT_TWICE = frozenset((
    "hide_viewport", "hide_render", "show_instancer_for_viewport", "show_instancer_for_render", "show_viewport",
    "show_render", "levels", "render_levels", "steps", "render_steps", "viewport_resolution", "resolution",
    "render_resolution", "update_method", "use_adaptive_subdivision", "child_percent", "rendered_child_count",
    "display_method", "display_percentage", "resolution_u", "render_resolution_u", "resolution_v",
    "render_resolution_v", "hide", "mute"))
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
        active = bpy.context.view_layer.objects.active
        if active and active.mode not in {"OBJECT", "POSE"}:
            # Saved while someone was editing it: until that mode is left, Blender lists the parts being edited without
            # a face, though a picture shows them. The new scene (clean_scene) has no active object to leave it by. A pose
            # shows in both, and Blender does not let a hidden rig leave it: the file would be refused.
            bpy.ops.object.mode_set(mode="OBJECT")
        if any(obj.mode not in {"OBJECT", "POSE"} for obj in bpy.data.objects):
            notes.add("parts_missing")  # one that does not leave with the active one: Blender still lists it as worked on
        switch_off_scripted_rendering()
        scene = bpy.context.scene
        units = scene.unit_settings
        scale = float(units.scale_length)
        known = units.system in UNIT_SYSTEMS and math.isfinite(scale) and 1e-4 <= scale <= 1e4
        missing_outside_files(notes)
        if moves_what_is_kept_twice() or asks_for_a_camera():
            notes.add("parts_missing")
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


def moves_what_is_kept_twice():
    """Whether a key frame or driver anywhere in the file sets one of KEPT_TWICE."""
    curves = [curve for action in bpy.data.actions for layer in action.layers for strip in layer.strips
              for bag in strip.channelbags for curve in bag.fcurves]
    for things in (bpy.data.objects, bpy.data.particles, bpy.data.curves, bpy.data.metaballs, bpy.data.node_groups):
        for thing in things:
            if thing.animation_data:
                curves.extend(thing.animation_data.drivers)
    return any(curve.data_path.rpartition(".")[2] in KEPT_TWICE for curve in curves)


def asks_for_a_camera():
    """Whether Geometry Nodes ask for the scene's camera, which is not there while measuring and another one in each
    picture, or for the view of a camera, which goes by the shape of the picture."""
    return any(node.bl_idname in {"GeometryNodeInputActiveCamera", "GeometryNodeCameraInfo"} and is_in_use(node)
               for tree in bpy.data.node_groups if tree.bl_idname == "GeometryNodeTree" for node in tree.nodes)


def is_in_use(node):
    """Whether a node is on and something takes what it gives."""
    return not node.mute and any(socket.is_linked for socket in node.outputs)


def clean_scene(source, view_layer):
    """A new scene holding the source scene's collections and objects, showing what the source view layer
    renders; every other scene is removed."""
    scene = bpy.data.scenes.new("sqag_helper")
    for child in source.collection.children:
        scene.collection.children.link(child)
    for obj in source.collection.objects:
        scene.collection.objects.link(obj)
    bpy.context.window.scene = scene
    copy_layer_settings(view_layer.layer_collection, bpy.context.view_layer.layer_collection)
    show_only_what_renders()
    for other in list(bpy.data.scenes):
        if other != scene:
            bpy.data.scenes.remove(other)
    switch_off_scripted_rendering()
    return scene


def copy_layer_settings(source, target):
    """The new view layer excludes the same collections as the source one, hides the same from the camera and cuts out the
    same as holes (a new view layer includes and shows all)."""
    matching = {child.collection.name_full: child for child in target.children}
    for child in source.children:
        match = matching.get(child.collection.name_full)
        if match is None:
            continue
        match.exclude = child.exclude  # set before the children: Blender copies a parent's value down to them
        match.indirect_only = child.indirect_only
        match.holdout = child.holdout
        copy_layer_settings(child, match)


def show_only_what_renders():
    """What a file keeps twice, for working in it and for rendering, made equal to what it renders with, so measuring
    and the .glb (which read the first) hold exactly what the pictures (which read the second) show. Settings in a linked
    file are left as they are; when that file is not here, as is usual, the note is linked_file_missing."""
    collections, objects, particles, curves, balls, trees = (
        [thing for thing in things if thing.library is None]
        for things in (bpy.data.collections, bpy.data.objects, bpy.data.particles, bpy.data.curves,
                       bpy.data.metaballs, bpy.data.node_groups))
    as_rendered(collections + objects, hide_viewport="hide_render")
    as_rendered(objects, show_instancer_for_viewport="show_instancer_for_render")
    for obj in objects:
        if draws_nothing(obj):  # listed all the same, it keeps its name and what it places (Drawn)
            obj.show_instancer_for_viewport = True
    modifiers = [modifier for obj in objects for modifier in obj.modifiers]
    as_rendered(modifiers, show_viewport="show_render",
                levels="render_levels",  # Subdivision and Multiresolution: 0 is the same as off
                steps="render_steps", viewport_resolution="resolution")  # Screw; Ocean
    for modifier in modifiers:
        if getattr(modifier, "use_adaptive_subdivision", False):  # it smooths the pictures alone, whatever the number
            modifier.use_adaptive_subdivision = False
    as_rendered(balls, resolution="render_resolution")
    for ball in balls:
        if ball.update_method == "NEVER":
            ball.update_method = "UPDATE_ALWAYS"
    as_rendered(particles, child_percent="rendered_child_count")
    for settings in particles:
        if settings.display_method != "RENDER":
            settings.display_method = "RENDER"
        if settings.type == "HAIR" and settings.display_percentage < 100:
            settings.display_percentage = 100  # moving ones would start again from nothing: noted (draws_unlisted)
    for curve in curves:  # 0 is "as while working"; a new number goes to each of its splines, which can have their own
        if curve.render_resolution_u:
            curve.resolution_u = curve.render_resolution_u
        if curve.render_resolution_v:
            curve.resolution_v = curve.render_resolution_v
        for spline in curve.splines:
            if spline.hide:  # a patch of a surface hidden while editing it: a render draws it all the same
                spline.hide = False
    for tree in trees:
        asking = [node for node in tree.nodes if node.bl_idname == "GeometryNodeIsViewport"]
        for node in asking:
            node.mute = True  # it then answers no, as it does in a render
        if asking:  # Blender takes a muted node without inputs for no change, and would keep the shapes it has
            tree.update_tag()


def as_rendered(things, **names):
    """Sets each setting for working in the file to the one for rendering, where a thing has the two."""
    for thing in things:
        for working, rendering in names.items():
            value = getattr(thing, rendering, None)
            if value is not None and getattr(thing, working, value) != value:
                setattr(thing, working, value)


class Node:
    """One thing Blender lists when it draws the scene: one of the scene's own objects, or one copy of an object."""

    def __init__(self, thing, owner, number, placer, seen, groups=(None,)):
        self.thing, self.owner = thing, owner  # the object, and the scene's own object that places it (or is it)
        self.number = number  # Blender's number for a copy; () for the scene's own object
        self.placer = placer  # the node of what places this copy; None for the scene's own object
        self.groups = groups  # the same for all that stand together, closest first: only there is a parent looked for
        self.placed = []  # the copies this one places, in Blender's order; one that is out only while it places others
        self.mesh, self.places = None, ()  # what it draws, as a mesh of our own, and where (standing)
        self.shaped = False  # whether Blender has listed its mesh, which a copy too many does not keep
        self.above, self.below = None, []  # what it hangs from in the .glb, and what hangs from it
        self.holds = False  # whether Blender lists copies that it places
        self.drawn = False  # whether a picture shows a shape of its own
        self.out = not seen or thing.type in {"CAMERA", "LIGHT"}  # not in the .glb, not by name either
        self.cut = placer is not None and placer.cut  # out as well: a copy too many, or part of one

    def is_inside(self, owner, number):
        """Whether a copy with this number comes from this one. Blender's number for a copy ends with that of what places
        it, and it lists what a thing places right after that thing; the number alone does not tell two apart that
        stand on the same corner."""
        own = len(self.number)
        return self.owner == owner and own < len(number) and number[len(number) - own:] == self.number

    def may_place(self, owner, number):
        """Whether a copy whose number does not say so may come from this one all the same: in a collection that
        Geometry Nodes places whole, Blender has counted on by one between a thing and what that thing places."""
        own = len(self.number)
        return (self.placer is not None and len(self.placer.number) + 1 < own < len(number) and self.owner == owner
                and number[len(number) - own:] == (self.number[0] + 1, *self.number[1:])
                and (self.thing.instance_type != "NONE"
                     or any(modifier.type in {"NODES", "PARTICLE_SYSTEM"} for modifier in self.thing.modifiers)))

    def is_drawn_as(self, thing, owner, number):
        """Whether the thing listed right after this one is its own mesh, as Blender lists a text, curve or metaball.
        Its number is this one's with one more before it; in a collection that Geometry Nodes places whole, Blender has
        by then counted on by one, too."""
        return (self.thing == thing and self.owner == owner and not self.shaped
                and len(number) == len(self.number) + 1 and number[2:] == self.number[1:])

    def closest_parent(self, beside):
        """The node of the closest parent listed beside this one; not one of which there are several, as no one can tell
        whose this one is then. A damaged file can hold a loop of parents."""
        parent, asked = self.thing.parent, {self.thing}
        while parent is not None and parent not in asked:
            for group in self.groups:
                if beside.get((group, parent)):
                    return beside[group, parent]
            asked.add(parent)
            parent = parent.parent
        return None

    def hang_from(self, above):
        """Hangs it there, unless that one already hangs from this one (the same loop)."""
        up = above
        while up is not None and up is not self:
            up = up.above
        if up is None and above is not None:
            self.above = above
            above.below.append(self)

    def order(self):
        """Where it comes among those that hang from the same thing. The app numbers the parts in this order: a placed
        collection's by name, then the thing's own children by name, then copies on corners, by particles and by
        Geometry Nodes as Blender lists them, then those whose own parent is not in the .glb, by their parents' names."""
        above = self.above and self.above.thing
        parent = self.thing.parent
        if self.placer is not None and self.placer.thing.instance_type != "COLLECTION":
            return 2, []
        if parent is None or parent == above and self.placer is not self.above:
            return int(parent is not None), [by_name(self.thing)]
        names, asked = [by_name(self.thing)], {self.thing}
        while parent is not None and parent != above and parent not in asked:
            names.insert(0, by_name(parent))
            asked.add(parent)
            parent = parent.parent
        return 3, names


class Drawn:
    """Everything the scene draws, in the file's own units. Blender axes: x width, y depth, z up."""

    def __init__(self, engine):
        self._engine = engine  # what the file itself renders with
        # The scene's own objects of which, and of whose copies, the pictures show a hole (Holdout), as Cycles makes them:
        # those set so, or in a collection that is. A material can do the same (cuts_a_hole).
        self._holes = {obj for obj in bpy.data.objects if obj.holdout_get()}
        # Those in a collection set to Indirect Only; Cycles shows the hole of a holdout all the same.
        self._indirect = {obj for obj in bpy.data.objects if obj.indirect_only_get()} - self._holes
        self.box = None
        self.triangles = 0
        self.boxes = {}  # object name: the box of what it draws, the copies it places included
        self.nodes = []  # what the .glb holds, in Blender's order
        # Something drawn has no faces to export (hair, points, smoke), was a copy too many, may not be counted with the
        # part it belongs to, is another size in the pictures or a hole in them.
        self.missing = any(may_stand_unlisted(obj) or stands_on_some_particles(obj) for obj in bpy.data.objects)
        noted = {material for material in bpy.data.materials if moves_the_surface(material) or cuts_a_hole(material)}
        self._path = []  # what is being listed: one of the scene's own objects, then what in it places the next ones
        self._most = 4 * MAX_NODES  # so many nodes are kept while Blender lists: export_glb cuts them to the limit
        depsgraph = bpy.context.evaluated_depsgraph_get()
        corners = {}  # each shape's corners in its own space, worked out once however often it is placed
        meshes = {}
        for instance in depsgraph.object_instances:
            obj = instance.object
            drawn = obj.original
            source = instance.parent if instance.is_instance and instance.parent else obj
            owner = source.original
            if owner.type != "META" and owner.parent and owner.parent.instance_type in {"VERTS", "FACES"}:
                continue  # it and what it places render only as its parent's copies; the viewport alone shows them here
            number = tuple(n for n in instance.persistent_id if n != NO_NUMBER) if instance.is_instance else ()
            node = self._listed(instance, source, number)
            if node.out:
                continue
            if instance.show_particles and draws_unlisted(drawn):
                self.missing = node.drawn = True
            if not instance.show_self or obj.type not in DRAWN_AS_LISTED:
                continue
            shape = shape_key(obj)
            if shape not in corners:
                corners[shape] = drawn_corners(obj)
            if not corners[shape]:
                continue
            node.drawn = True
            node.shaped = obj.type == "MESH"
            if noted and any(slot.material and slot.material.original in noted for slot in obj.material_slots):
                self.missing = True
            self.missing = self.missing or self._is_a_hole(obj, source)
            place = instance.matrix_world.copy()
            placed = [place @ corner for corner in corners[shape]]
            box = (tuple(min(c[i] for c in placed) for i in range(3)),
                   tuple(max(c[i] for c in placed) for i in range(3)))
            if not all(math.isfinite(v) for v in box[0] + box[1]):
                continue
            self.box = union(self.box, box)
            self.boxes[owner.name] = union(self.boxes.get(owner.name), box)
            if obj.type == "MESH":
                self.triangles += len(obj.data.loop_triangles)
            if obj.type != "MESH" or node.cut:
                self.missing = True
                continue
            if shape not in meshes:
                meshes[shape] = bpy.data.meshes.new_from_object(obj)  # a copy of our own, kept while exporting
            node.mesh, node.places = meshes[shape], standing(place)
        for node in self.nodes:  # a copy of a collection that is empty or switched off, or what has no shape at all
            if not node.mesh and not node.holds:
                node.out = node.thing.instance_type == "COLLECTION" or (
                    node.placer is not None and node.thing == node.placer.thing)
        self._hang()

    def _listed(self, instance, source, number):
        """The node of what Blender lists next."""
        thing, owner = instance.object.original, source.original
        seen = self._is_seen(instance.object, source)
        last = self._path[-1] if self._path else None
        if last and last.is_drawn_as(thing, owner, number):
            return last
        while self._path and not self._path[-1].is_inside(owner, number):
            listed = self._path.pop()
            self.missing = listed.may_place(owner, number) or self.missing  # it then stands beside that one
            if listed.out and listed.placer and not listed.placed and not listed.cut:
                listed.placer.placed.pop()  # nothing comes from it: a file can list millions that no camera sees
        if number and not self._path:
            self._keep(Node(owner, owner, (), None, self._is_seen(source, source)))  # what it places has its name
        placer = self._path[-1] if self._path else None
        if placer is None:
            return self._keep(Node(thing, owner, number, None, seen))
        placer.holds = True
        # Those on one corner or particle have the same number, a collection's parts the same but for the first.
        groups = [(placer, number)]
        if (placer.thing.instance_type == "COLLECTION"
                or len(number) > len(placer.number) + 1 and not instance.particle_system):
            groups.append((placer, number[1:]))
        return self._keep(Node(thing, owner, number, placer, seen, groups))

    def _is_seen(self, obj, source):
        """Whether a camera sees it in a render, as Cycles asks (object.cpp): of a copy, the thing and the scene's own object
        that places it, and only the latter for Indirect Only. What it does not see, a picture shows at most in a mirror,
        through glass or by its shadow; of a Shadow Catcher, the shadow on it."""
        if (obj.visible_camera and source.visible_camera
                and not (obj.is_shadow_catcher or source.is_shadow_catcher or source.original in self._indirect)):
            return True
        # Of all this EEVEE asks only whether the camera sees the thing itself, and Workbench nothing. What the file's own
        # render shows all the same is noted.
        hidden = self._engine == "CYCLES" or self._engine == "BLENDER_EEVEE" and not obj.visible_camera
        self.missing = self.missing or not hidden and obj.type in SHAPES
        return False

    def _is_a_hole(self, obj, source):
        """Whether the pictures or the file's own render show a hole there: EEVEE also asks a copy for its own setting."""
        return source.original in self._holes or self._engine == "BLENDER_EEVEE" and obj.is_holdout

    def _keep(self, node):
        self._path.append(node)
        if node.cut:
            return node
        if node.placer:
            node.placer.placed.append(node)  # what is out as well: what comes from it goes with what places it
        if not node.out:
            self.nodes.append(node)
            if len(self.nodes) > self._most:
                self._cut(len(self.nodes) // 2)
                self._most = max(self._most, 2 * len(self.nodes))
        return node

    def cut(self, times):
        """Leaves out so many copies, the last of the biggest crowds first; False when there is none left to cut."""
        before = len(self.nodes)
        self._cut(times)
        self._hang()
        return len(self.nodes) < before

    def _cut(self, times):
        placers = {}  # what places a copy that is in the .glb, and what places that one too when it is not in there itself
        for node in self.nodes:
            placer = node.placer
            while placer is not None and placer not in placers:
                placers[placer] = None
                placer = placer.placer if placer.out else None
        crowds = [(-len(placer.placed), index, placer) for index, placer in enumerate(placers)]
        heapq.heapify(crowds)
        while crowds and times > 0:
            size, index, placer = heapq.heappop(crowds)
            if placer.cut:
                continue
            going = [placer.placed.pop()]
            while going:  # with all that comes from it
                node = going.pop()
                node.cut = True
                times -= 0 if node.out else max(1, len(node.places))
                self.missing = self.missing or node.mesh is not None
                going.extend(node.placed)
            if placer.placed:
                heapq.heappush(crowds, (size + 1, index, placer))
        self.nodes = [node for node in self.nodes if not node.cut]

    def _hang(self):
        """Hangs each thing from its closest parent, else from what places it, as the file has them."""
        self.nodes = [node for node in self.nodes if not node.out]
        beside = {}
        for node in self.nodes:
            node.above, node.below = None, []
            for group in node.groups:
                beside[group, node.thing] = None if (group, node.thing) in beside else node
        for node in self.nodes:
            placer = node.placer
            while placer is not None and placer.out:
                placer = placer.placer
            node.hang_from(node.closest_parent(beside) or placer)
        # A shape or a placed collection that draws nothing stays only for what hangs from it: the app would list it as a
        # part, and no picture shows one. So each other thing keeps itself and all that it hangs from, and so does one of
        # the scene's own whose copies were cut, as they still count in its size.
        kept = set()
        for node in self.nodes:
            measured = node.placer is None and node.thing.name in self.boxes
            other = node.thing.type not in SHAPES and node.thing.instance_type != "COLLECTION"
            if node.drawn or measured or other:
                while node is not None and node not in kept:
                    kept.add(node)
                    node = node.above
        for node in self.nodes:
            node.out = node not in kept  # nor does it count when copies are cut
        self.nodes = [node for node in self.nodes if not node.out]
        for node in self.nodes:
            node.below = sorted((other for other in node.below if not other.out), key=Node.order)

    def top(self):
        return sorted((node for node in self.nodes if node.above is None), key=Node.order)

    def size(self, metres):
        return box_size(self.box, metres)

    def objects(self, scene, metres):
        return [{"name": plain(obj.name), "type": obj.type, "size": box_size(self.boxes[obj.name], metres),
                 "properties": properties(obj)}
                for obj in sorted(scene.objects, key=lambda item: item.name) if obj.name in self.boxes]


def by_name(thing):
    """Sorts as Blender's exporter does: by name, 2 before 10, capitals and small letters alike."""
    return [int(part) if index % 2 else part.lower() for index, part in enumerate(re.split(r"(\d+)", thing.name))]


def box_size(box, metres):
    return [finite((box[1][i] - box[0][i]) * metres) for i in range(3)]


def draws_unlisted(obj):
    """Whether the object's particles draw more than Blender lists: hair as strands, or moving copies of which only some
    show while working. None are drawn when their modifier is off for rendering."""
    systems = [modifier.particle_system.settings for modifier in obj.modifiers
               if modifier.type == "PARTICLE_SYSTEM" and modifier.show_render]
    return any(settings.type == "HAIR" and settings.render_type == "PATH"
               or settings.render_type in {"OBJECT", "COLLECTION"} and settings.display_percentage < 100
               for settings in systems)


def stands_on_some_particles(obj):
    """Whether the object stands on another's particles of which only some show while working, and all when it renders:
    those that stand still or are baked."""
    if obj.hide_render:
        return False
    systems = [modifier.particle_system for modifier in obj.modifiers
               if modifier.type == "PARTICLE_INSTANCE" and modifier.show_render]
    return any(system.settings.display_percentage < 100
               and (system.settings.physics_type in {"NO", "KEYED"} or system.point_cache.is_baked)
               for system in systems if system)


def node_trees(material):
    """The material's own nodes, then those of each node group in it that is not muted, in Blender's order. A group that is
    linked to nothing counts: it can hold the material's output. A damaged file can hold a loop of groups."""
    waiting, asked = [material.node_tree], {None}
    while waiting:
        tree = waiting.pop()
        if tree not in asked:
            asked.add(tree)
            yield tree
            waiting.extend(getattr(node, "node_tree", None) for node in reversed(list(tree.nodes)) if not node.mute)


def moves_the_surface(material):
    """Whether the material really moves the surface it is on, which only a render does. Of several outputs Cycles takes one
    that is for it alone, else the first (shader_nodes_inline.cc and ntreeShaderOutputNode)."""
    if material.displacement_method == "BUMP":
        return False
    outputs = [tree.get_output_node("CYCLES") for tree in node_trees(material)
               if tree.bl_idname == "ShaderNodeTree"]  # not one of a linked file that is not here
    output = min((node for node in outputs if node and node.bl_idname == "ShaderNodeOutputMaterial"),
                 key=lambda node: node.target != "CYCLES", default=None)
    return output is not None and output.inputs["Displacement"].is_linked


def cuts_a_hole(material):
    """Whether the material has a Holdout in use, also in a node group: Cycles and EEVEE show a hole there. One that is mixed
    in at nothing, that leads nowhere further on or that no face has costs a note for nothing."""
    return any(node.bl_idname == "ShaderNodeHoldout" and is_in_use(node)
               for tree in node_trees(material) for node in tree.nodes)


def draws_nothing(obj):
    """Whether the object is an empty without a shape: a modifier (Geometry Nodes) can give an empty one."""
    return obj.type == "EMPTY" and not obj.modifiers


def may_stand_unlisted(obj):
    """Whether Blender may list what this object places and not the object itself, on the corner or face where another
    one stands. Both have the same number there, so what the one places would count with the other. True as well for one
    that places nothing, which costs a note for nothing."""
    if obj.hide_render or obj.show_instancer_for_render or draws_nothing(obj):  # that is always listed
        return False
    asked = set()
    while obj.parent is not None and obj not in asked:
        asked.add(obj)
        obj = obj.parent
        if obj.instance_type in {"VERTS", "FACES"}:
            return True
    return False


def shape_key(obj):
    """The same for all listed objects that draw the same shape. Blender works out a mesh for each text or curve object,
    also when several share one text or curve and nothing of their own changes it. Where a text stands on the curve it
    follows changes it, and so does a parent that bends (an armature, lattice or curve)."""
    thing = obj.original
    alike = (thing.type in {"CURVE", "FONT", "SURFACE"} and not thing.modifiers and not thing.data.shape_keys
             and not getattr(thing.data, "follow_curve", None)
             and (thing.parent is None or thing.parent_type == "OBJECT"))
    return (thing if alike else obj).data.as_pointer()


def drawn_corners(obj):
    """Corners, in its own space, of the box around what a listed object draws; none when it draws nothing."""
    if obj.type == "MESH":
        return face_corners(obj.data)
    corners = [Vector(corner) for corner in obj.bound_box]
    return corners if any(corner != corners[0] for corner in corners) else []  # no strand, point or smoke in it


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


class ExportScene:
    """A scene of the helper's own with what Drawn lists and nothing else, in metres, for Blender's exporter.

    The exporter follows the file's own objects by other rules than a render does, and without end when a copy hangs
    from a part of what it places. It never sees them: only plain meshes and empties made here. Its own extension point
    (glTF2ExportUserExtension) gives each one the file's name for it, which Blender lets only one object have."""
    is_critical = True  # an error in here stops the export; the exporter only logs it otherwise
    numbers = itertools.count()

    def __init__(self, drawn, metres):
        self.scene = bpy.data.scenes.new("sqag_export")
        self.shapes = 0
        self.names = {}  # each object made: its name in the .glb
        self.asked = False
        waiting = [(node, None, None) for node in reversed(drawn.top())]
        while waiting:  # back: from metres to where the object above stands, or None for the scene's own space
            node, above, back = waiting.pop()
            name = node.thing.name
            places = [Matrix.Scale(metres, 4) @ node.places[0], *node.places[1:]] if node.places else []
            inner = places[0].inverted() if node.below and len(places) == 1 and is_even(places[0]) else None
            if places and back is not None:
                places[0] = back @ places[0]
            if inner is not None:  # the shape's own object, with what hangs from it below
                above, back = self._add(name, above, places[0], node), inner
            else:
                if node.below or not places:
                    above, name = self._add(name, above), "shape"
                self._add_shape(name, above, places, node)
            waiting.extend((child, above, back) for child in reversed(node.below))

    def _add_shape(self, name, above, places, node):
        for index, place in enumerate(places, 1):
            above, name = self._add(name, above, place, node if index == len(places) else None), "shape"

    def _add(self, name, above, place=None, node=None):
        """An empty, or an object with the node's shape."""
        # The exporter sorts by the objects' names in Blender: numbered, they stay in this order. Blender keeps all objects
        # sorted by name and looks from the end where a new one goes: 20,000 that each come last take no time.
        made = bpy.data.objects.new(f"~{next(self.numbers):09}", node and node.mesh)
        self.names[made] = name
        made.parent = above
        if place is not None:
            made.matrix_basis = place
        if node is not None:
            self.shapes += 1
            for slot, own in zip(made.material_slots, node.thing.material_slots):
                if own.link == "OBJECT":  # its colour is set on the object, not on its mesh
                    slot.link, slot.material = "OBJECT", own.material
        self.scene.collection.objects.link(made)
        return made

    def write(self, path):
        window = bpy.context.window
        own, window.scene = window.scene, self.scene
        # The exporter looks for extensions on each enabled add-on's module; its own is always one of them.
        sys.modules["io_scene_gltf2"].glTF2ExportUserExtension = lambda: self
        bpy.ops.export_scene.gltf(
            filepath=path, export_format="GLB", use_active_scene=True, export_cameras=False, export_lights=False,
            export_extras=False, export_yup=True, export_animations=False, will_save_settings=False)
        window.scene = own
        if not self.asked:
            raise RuntimeError("the exporter did not ask for the names in the file")

    def gather_node_name_hook(self, hook_name, blender_object, export_settings):
        hook_name.name = self.names[blender_object]
        self.asked = True


def is_even(place):
    """Whether things can hang from an object at this place and keep their own: it is not stretched, nor next to nothing."""
    sides = [abs(side) for side in place.to_scale()]
    return max(sides) - min(sides) <= 1e-5 * max(sides) and 1e-4 <= max(sides) <= 1e4


def standing(place):
    """The place as one an object can have, or as two, the second inside the first: an object can be moved, turned and
    stretched, but it cannot lean, as a turned part of a stretched one does."""
    plain_place = Matrix.LocRotScale(*place.decompose())
    size = max(abs(value) for row in place.to_3x3() for value in row)
    if all(abs(place[i][j] - plain_place[i][j]) <= 1e-5 * size for i in range(3) for j in range(3)):
        return (place,)
    import numpy
    turn, stretch, inside = numpy.linalg.svd(numpy.array(place.to_3x3()))
    # A shape pressed flat has no turn to read along that side. Thinner than this, the exporter's own sums, in 32-bit
    # numbers, move it by centimetres.
    stretch = numpy.maximum(stretch, 1e-4 * stretch[0])
    if numpy.linalg.det(turn) < 0:  # an object cannot be turned inside out, only stretched below zero
        turn[:, 2] *= -1
        stretch[2] *= -1
    if numpy.linalg.det(inside) < 0:
        inside[2] *= -1
        stretch[2] *= -1
    outside = Matrix((turn * stretch).tolist()).to_4x4()
    outside.translation = place.translation
    return outside, Matrix(inside.tolist()).to_4x4()


def export_glb(out, drawn, metres):
    """Writes the .glb, no bigger than the app reads as long as there are copies to cut. True when something the scene
    draws is not in it."""
    path = os.path.join(out, "model.glb")
    while True:
        export = ExportScene(drawn, metres)
        too_many = len(export.names) - MAX_NODES
        if too_many <= 0 or not drawn.cut(too_many):
            export.write(path)
            nodes, too_long = described(path)
            each = len(json.dumps(nodes, separators=(",", ":"))) / len(nodes)
            if too_long <= 0 or not drawn.cut(math.ceil(1.1 * too_long / each)):
                break
        bpy.data.scenes.remove(export.scene)
    bpy.data.scenes.remove(export.scene)
    return drawn.missing or sum("mesh" in node for node in nodes) < export.shapes


def described(path):
    """The nodes of a written .glb, and by how many bytes its scene description is longer than the app reads."""
    with open(path, "rb") as handle:
        length = int.from_bytes(handle.read(20)[12:16], "little")
        return json.loads(handle.read(length))["nodes"], length - MAX_DESCRIPTION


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
    engine = source.render.engine
    scene = clean_scene(source, view_layer)
    metres = 1.0 if scale is None else scale
    drawn = Drawn(engine)
    if drawn.box is None:
        sys.exit(EXIT_EMPTY)
    objects = drawn.objects(scene, metres)
    if scale is None:
        notes.add("units_unknown")
    if len(objects) > MAX_OBJECTS:
        notes.add("objects_truncated")
    if export_glb(out, drawn, metres):
        notes.add("parts_missing")
    facts = {
        "schema": FACTS_SCHEMA,
        "blender": bpy.app.version_string,
        "kind": kind,
        "units": {"known": scale is not None, "scale_to_metres": None if scale is None else finite(scale)},
        "size": drawn.size(metres),
        "counts": {"objects": len(objects), "triangles": drawn.triangles},
        "objects": objects[:MAX_OBJECTS],
        "views": [name for name, _ in VIEWS],
        "notes": sorted(notes),
    }
    render_views(scene, drawn.box, out, int(threads))
    with open(os.path.join(out, "facts.json"), "w", encoding="ascii") as handle:
        handle.write(fit_facts(facts, int(facts_limit)))


if __name__ == "__main__":
    main()
