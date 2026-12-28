"""Throwaway: what Blender answers and draws for a holdout. Run as probe.py -- ENGINE."""
import json
import sys

sys.path.insert(0, "/opt/sqag-helper")
import bpy  # noqa: E402
import convert  # noqa: E402

ENGINE = sys.argv[sys.argv.index("--") + 1]


def cube(name, x=0.0):
    v = [(a, b, c) for a in (-.5, .5) for b in (-.5, .5) for c in (-.5, .5)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(v, [], [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
    obj = bpy.data.objects.new(name, mesh)
    obj.location.x = x
    return obj


def text(name):
    curve = bpy.data.curves.new(name, "FONT")
    curve.body, curve.size, curve.extrude, curve.align_x = "MMM", 2.0, 0.1, "CENTER"
    obj = bpy.data.objects.new(name, curve)
    obj.rotation_euler.x = 1.5708
    return obj


def group(scene, name, parent=None):
    made = bpy.data.collections.new(name)
    (parent or scene.collection).children.link(made)
    return made


def layer(name, top=None):
    top = top or bpy.context.view_layer.layer_collection
    for child in top.children:
        if child.collection.name == name:
            return child
        found = layer(name, child)
        if found:
            return found


def placer(source, name="placer"):
    made = bpy.data.objects.new(name, None)
    made.instance_type, made.instance_collection = "COLLECTION", source
    return made


def build(case):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = ENGINE
    top = scene.collection.objects
    loose = bpy.data.collections.new("S")
    H = group(scene, "H")
    thing = text("thing") if case == "text_own" else cube("thing")
    if case in {"none", "own", "text_own", "hidden_thing"}:
        top.link(thing)
        thing.is_holdout = case in {"own", "text_own"}
        thing.visible_camera = case != "hidden_thing"
    elif case in {"coll", "coll_and_indirect", "own_in_indirect", "coll_and_plain", "excluded_coll_and_plain"}:
        H.objects.link(thing)
        layer("H").holdout = case != "own_in_indirect"
        layer("H").indirect_only = case in {"coll_and_indirect", "own_in_indirect"}
        thing.is_holdout = case == "own_in_indirect"
        if "plain" in case:
            group(scene, "P").objects.link(thing)
        layer("H").exclude = case == "excluded_coll_and_plain"
    elif case == "nested_in_coll":
        layer("H").holdout = True
        group(scene, "K", H).objects.link(thing)
        layer("K")
    elif case.startswith("copy"):
        loose.objects.link(thing)
        copy = placer(loose)
        (H.objects if "placer_coll" in case else top).link(copy)
        layer("H").holdout = "placer_coll" in case
        thing.is_holdout = case == "copy_thing_own"
        copy.is_holdout = "placer_own" in case
        thing.visible_camera = case != "copy_hidden_thing"
        copy.visible_camera = case != "copy_hidden_placer"
    elif case == "copied_from_coll":
        H.objects.link(thing)
        layer("H").holdout = True
        thing.location.x = 40.0
        copy = placer(H)
        copy.location.x = -40.0
        top.link(copy)
    return scene


CASES = ("none", "own", "text_own", "coll", "nested_in_coll", "coll_and_plain", "excluded_coll_and_plain", "coll_and_indirect",
         "own_in_indirect", "copy_plain", "copy_thing_own", "copy_placer_own", "copy_placer_coll", "copy_placer_own_placer_coll",
         "copied_from_coll", "hidden_thing", "copy_hidden_thing", "copy_hidden_placer")


def asked(obj, name):
    try:
        return bool(getattr(obj, name)())
    except Exception as error:
        return type(error).__name__ + ": " + str(error)[:80]


def answers():
    bpy.context.view_layer.update()
    objects = {obj.name: [obj.is_holdout, asked(obj, "holdout_get"), asked(obj, "indirect_only_get")] for obj in bpy.data.objects}
    listed = []
    for one in bpy.context.evaluated_depsgraph_get().object_instances:
        obj = one.object
        source = one.parent if one.is_instance and one.parent else obj
        listed.append([obj.original.name, obj.type, source.original.name, "thing own", obj.is_holdout, "placer own", source.is_holdout,
                       "placer asked", asked(source.original, "holdout_get"), "evaluated placer asked", asked(source, "holdout_get")])
    return {"is_holdout, holdout_get, indirect_only_get": objects, "listed": listed}


def solid(scene):
    """The share of the picture that is not see-through: 0 when the thing is a hole or not there."""
    data = bpy.data.cameras.new("eye")
    data.type, data.ortho_scale = "ORTHO", 3.0
    eye = bpy.data.objects.new("eye", data)
    eye.location, eye.rotation_euler = (0.0, -5.0, 0.0), (1.5707963, 0.0, 0.0)
    scene.collection.objects.link(eye)
    render = scene.render
    scene.camera, render.engine, render.film_transparent = eye, ENGINE, True
    render.resolution_x, render.resolution_y, render.resolution_percentage = 48, 48, 100
    render.image_settings.file_format, render.image_settings.color_mode = "PNG", "RGBA"
    render.filepath = "/tmp/probe.png"
    if ENGINE == "CYCLES":
        scene.cycles.device, scene.cycles.samples, scene.cycles.use_denoising = "CPU", 1, False
    elif ENGINE == "BLENDER_EEVEE":
        scene.eevee.taa_render_samples = 1
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load("/tmp/probe.png", check_existing=False)
    alpha = list(image.pixels)[3::4]
    bpy.data.images.remove(image)
    return round(sum(value > 0.5 for value in alpha) / len(alpha), 3)


for case in CASES:
    build(case)
    row = {"case": case, "engine": ENGINE}
    if ENGINE == "CYCLES":
        row["source"] = answers()
        for name, copied in (("rebuilt as on main", False), ("rebuilt with the flag", True)):
            source = build(case)
            wanted = {child.collection.name: child.holdout for child in bpy.context.view_layer.layer_collection.children}
            scene = convert.clean_scene(source, bpy.context.view_layer)
            if copied:
                for child in bpy.context.view_layer.layer_collection.children:
                    child.holdout = wanted[child.collection.name]
            row[name] = answers()
            row[name]["solid"] = solid(scene)
    scene = build(case)
    row["solid"] = solid(scene)
    print("PROBE " + json.dumps(row), flush=True)
print("PROBE done " + ENGINE, flush=True)
