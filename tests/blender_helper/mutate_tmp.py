"""Temporary: undo one part of the fix."""
import pathlib, sys
path = pathlib.Path("blender_helper/convert.py")
text = path.read_text(encoding="utf-8")
CHANGES = {
    "no-hair-switch": (' and modifier.show_render]', ']'),
    "no-empty-check": ('return corners if any(corner != corners[0] for corner in corners) else []', 'return corners'),
    "no-corner-check": ('elif places and not repeats and (', 'elif False and ('),
    "no-face-check": ('self._faces[thing] = (thing.type in EXPORTED\n', 'self._faces[thing] = thing.type in OUTLINED or (thing.type in EXPORTED\n'),
    "child-as-itself": ('drawn.parent.instance_type in {"VERTS", "FACES"}', 'False'),
    "viewport-instancer": ('obj.library is None and obj.show_instancer_for_viewport', 'False and obj.show_instancer_for_viewport'),
    "no-limit": ('MAX_ADDED = 10_000', 'MAX_ADDED = 20_000'),
}
old, new = CHANGES[sys.argv[1]]
assert text.count(old) == 1, text.count(old)
path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
