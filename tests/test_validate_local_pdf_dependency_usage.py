"""The guard keeps Pillow and pypdfium2 on the local path, and Pillow's ImageCms in one function."""

from __future__ import annotations

import ast
import subprocess
import sys
import unittest

from scripts import validate_local_pdf_dependency_usage as guard


SERVER = guard.ROOT / "webapp" / "server.py"
ALLOWED = '''
def picture_in_srgb(image, profile):
    from PIL import ImageCms

    with contextlib.suppress(ImageCms.PyCMSError, OSError):
        return ImageCms.profileToProfile(image, ImageCms.ImageCmsProfile(io.BytesIO(profile)), ImageCms.createProfile("sRGB"))
'''


class LocalPdfDependencyUsageGuardTest(unittest.TestCase):
    def errors_for(self, source, path=SERVER):
        tree = ast.parse(source)
        return [*guard.validate_imports(path, tree), *guard.validate_colour_profile_use(path, tree)]

    def test_image_cms_is_allowed_in_the_one_named_function(self):
        self.assertEqual(self.errors_for(ALLOWED), [])

    def test_image_cms_is_refused_everywhere_else(self):
        cases = {
            "import in another function": "def other():\n    from PIL import ImageCms\n",
            "import for the whole file": "from PIL import ImageCms\n",
            "import next to Image": "def other():\n    from PIL import Image, ImageCms\n",
            "import under another name": ALLOWED.replace("import ImageCms", "import ImageCms as colours"),
            "import of the module path": "def other():\n    import PIL.ImageCms\n",
            "import from the module": "def other():\n    from PIL.ImageCms import profileToProfile\n",
            "import by text": 'def other():\n    return importlib.import_module("PIL.ImageCms")\n',
            "use in another function": ALLOWED + "\ndef other(image):\n    return ImageCms.createProfile('sRGB')\n",
            "use through Pillow": "def other():\n    return PIL.ImageCms.createProfile('sRGB')\n",
            "second function of the same name": ALLOWED + "\nclass Other:" + ALLOWED.replace("\n", "\n    "),
            "screen profile in the one function": ALLOWED + "    return ImageCms.get_display_profile()\n",
            "the module handed on": ALLOWED + "    return ImageCms\n",
            "profile read from a path": ALLOWED.replace("io.BytesIO(profile)", "profile"),
            "path as the picture's profile": ALLOWED.replace("ImageCms.ImageCmsProfile(io.BytesIO(profile))", "profile"),
            "path as the target profile": ALLOWED.replace('ImageCms.createProfile("sRGB")', "'screen.icc'"),
            "path by its argument name": ALLOWED.replace("image, ImageCms.Image", "image, inputProfile=ImageCms.Image").replace(
                'ImageCms.createProfile("sRGB")', "outputProfile='screen.icc'"),
            "arguments handed on": ALLOWED + "    return ImageCms.profileToProfile(*profile)\n",
            "profile reader under another name": ALLOWED + "    read = ImageCms.ImageCmsProfile\n    return read(profile)\n",
            "converter under another name": ALLOWED + "    turn = ImageCms.profileToProfile\n    return turn(image, profile, profile)\n",
        }
        for label, source in cases.items():
            with self.subTest(case=label):
                self.assertTrue(self.errors_for(source))
        with self.subTest(case="the same function in another file"):
            self.assertTrue(self.errors_for(ALLOWED, guard.ROOT / "webapp" / "ai_gateway.py"))

    def test_other_pillow_modules_stay_refused_in_the_one_function(self):
        for module in ("ImageGrab", "ImageShow", "ImageFile", "EpsImagePlugin"):
            with self.subTest(module=module):
                self.assertTrue(self.errors_for(ALLOWED.replace("import ImageCms", f"import ImageCms, {module}")))

    def test_the_app_uses_pdfium_only_in_the_program_that_can_be_ended(self):
        inside = "def answer_pdfs():\n    import pypdfium2 as pdfium\n"
        refused = {
            "the server": (inside, SERVER),
            "another function": ("def other():\n    import pypdfium2 as pdfium\n", guard.PDF_PROGRAM_SOURCE),
            "the whole file": ("import pypdfium2 as pdfium\n" + inside, guard.PDF_PROGRAM_SOURCE),
            "a part of it": ("from pypdfium2.raw import FPDF_GetPageCount\n", SERVER),
            "by text": ("importlib.import_module('pypdfium2')\n", SERVER),
        }
        self.assertEqual(guard.validate_pdf_program(guard.PDF_PROGRAM_SOURCE, ast.parse(inside)), [])
        self.assertEqual(guard.validate_pdf_program(guard.ROOT / "scripts" / "read_quote_files.py", ast.parse(inside)), [])
        for label, (source, path) in refused.items():
            with self.subTest(case=label):
                self.assertEqual(len(guard.validate_pdf_program(path, ast.parse(source))), 1)
        for path, names in guard.PDF_LOCAL_FUNCTIONS_BY_FILE.items():
            self.assertEqual(len(guard.validate_local_functions(path, ast.parse(""))), len(names))

    def test_every_place_the_server_opens_a_picture_reads_from_memory(self):
        tree = ast.parse(SERVER.read_text(encoding="utf-8"))
        checked = {node for function in ast.walk(tree)
                   if isinstance(function, ast.FunctionDef) and function.name in guard.PDF_LOCAL_FUNCTIONS
                   for node in ast.walk(function)}
        opens = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and guard.full_name(node.func) == "Image.open"]
        self.assertTrue(opens)
        self.assertEqual([node.lineno for node in opens if node not in checked], [])

    def test_repository_passes_the_guard(self):
        result = subprocess.run([sys.executable, "scripts/validate_local_pdf_dependency_usage.py"],
                                cwd=guard.ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
