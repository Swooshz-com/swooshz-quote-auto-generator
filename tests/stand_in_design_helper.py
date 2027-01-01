"""A stand-in for the 3D helper (docs/blender-helper.md), for an app that runs in a test: behind the app's own client code, so
only the network to the helper is made up. It answers every file with pictures and the sizes of a made-up booth."""
import io

from PIL import Image

from tests.test_design_converter import answer, b64
from tests.test_model_intake import glb, plan_document
from webapp import design_converter
from webapp.model_readings import ModelReadings


def picture():
    picture = io.BytesIO()
    Image.new("RGB", (64, 48), (90, 120, 150)).save(picture, "JPEG")
    return picture.getvalue()


VIEWS = [{"name": name, "mime": "image/jpeg", "data": b64(picture())} for name in design_converter.VIEW_NAMES]


def booth(parts):
    """The model of a booth, from (name, low corner, high corner) of each part: across the front, into the booth and up, in metres."""
    return glb(plan_document("y", [(name, tuple(low), tuple(high)) for name, low, high in parts]))


def converted(kind, model, size, notes=()):
    """What the helper answers for a file that holds this model."""
    return 200, answer(kind, glb=b64(model), views=VIEWS, facts={"units": {"known": True, "scale_to_metres": 1.0}, "size": size, "notes": list(notes)})


def use(webapp, convert):
    """The app's 3D files go to convert(kind), which returns (status, answer) or raises as a helper that is not there."""
    def transport(_url, _key, kind, _data, *, timeout):
        return convert(kind)

    webapp.MODEL_READINGS = ModelReadings(design_converter.HelperConverter("http://helper.test:8080", b"k" * 32, transport=transport))
