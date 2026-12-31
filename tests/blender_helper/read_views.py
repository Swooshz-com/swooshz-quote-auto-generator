"""How much of each picture is magenta, green and black, read with Blender's own picture loader.

Run only by tests/test_blender_helper_container.py, in a throwaway container with the pictures mounted:
    blender -b -Y --python read_views.py -- FOLDER
In visibility.blend everything the file does not render glows magenta and one shown part glows green
(make_fixtures.py). Black is a hole: the grey surroundings light everything else. Prints one line, SQAG_VIEWS followed
by JSON: each picture's share of each colour, 0 to 1.
"""
import json
import os
import sys

import bpy
import numpy

folder = sys.argv[sys.argv.index("--") + 1]
shares = {}
for name in sorted(os.listdir(folder)):
    image = bpy.data.images.load(os.path.join(folder, name))
    pixels = numpy.empty(len(image.pixels), dtype=numpy.float32)
    image.pixels.foreach_get(pixels)
    red, green, blue = pixels.reshape(-1, image.channels)[:, :3].T
    shares[name] = {"magenta": float((numpy.minimum(red, blue) - green > 0.1).mean()),
                    "green": float((green - numpy.maximum(red, blue) > 0.1).mean()),
                    "black": float((numpy.maximum(numpy.maximum(red, green), blue) < 0.05).mean())}
print("SQAG_VIEWS " + json.dumps(shares, sort_keys=True))
