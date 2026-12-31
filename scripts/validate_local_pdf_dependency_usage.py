#!/usr/bin/env python3
"""Fail CI if PDF rendering dependencies are used outside the local-only path."""

from __future__ import annotations

import ast
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PRODUCTION_SOURCE_ROOTS = (
    ROOT / "webapp",
    ROOT / "scripts",
)
SKIP_PATHS = {
    Path(__file__).resolve(),
}

# Each file's functions that work on uploaded pictures and PDFs.
PDF_LOCAL_FUNCTIONS_BY_FILE = {
    ROOT / "webapp" / "server.py": {
        "ai_image_data_url_from_bytes",
        "picture_in_srgb",
        "pillow_image",
        "prompt_image_data_url_from_pil",
    },
    ROOT / "webapp" / "pdf_pages.py": {"answer_pdfs", "next_page"},
}
PDF_LOCAL_FUNCTIONS = set().union(*PDF_LOCAL_FUNCTIONS_BY_FILE.values())

# In the app only this file may use pypdfium2, as a program of its own: a page being drawn inside the server cannot be
# stopped, and holds up every other PDF.
APP_ROOT = ROOT / "webapp"
PDF_PROGRAM_SOURCE = APP_ROOT / "pdf_pages.py"
PDF_PROGRAM_FUNCTION = "answer_pdfs"

# Only this function may import or use Pillow's ImageCms, and only these parts of it: the rest reads the
# computer's own screen settings or profile files.
COLOUR_PROFILE_SOURCE = ROOT / "webapp" / "server.py"
COLOUR_PROFILE_FUNCTION = "picture_in_srgb"
COLOUR_PROFILE_CALLS = {"ImageCmsProfile", "createProfile", "profileToProfile"}
COLOUR_PROFILE_NAMES = COLOUR_PROFILE_CALLS | {"Intent", "PyCMSError"}
# The two calls that give a profile without opening a file.
COLOUR_PROFILE_SOURCES = {"ImageCms.ImageCmsProfile", "ImageCms.createProfile"}

FORBIDDEN_PIL_IMPORTS = {
    "EpsImagePlugin",
    "GifImagePlugin",
    "ImageGrab",
    "ImageShow",
}

FORBIDDEN_LOCAL_NAMES = {
    "ImageGrab",
    "ImageShow",
    "requests",
    "socket",
    "subprocess",
}

FORBIDDEN_LOCAL_CALL_PREFIXES = (
    "http.client",
    "os.popen",
    "os.system",
    "requests",
    "shutil.which",
    "socket",
    "subprocess",
    "urllib.request.Request",
    "urllib.request.urlopen",
)


def iter_python_sources() -> list[Path]:
    files: list[Path] = []
    for root in PRODUCTION_SOURCE_ROOTS:
        if not root.exists():
            continue
        for path in root.rglob("*.py"):
            resolved = path.resolve()
            if resolved in SKIP_PATHS:
                continue
            if any(part in {"__pycache__", ".venv", "venv"} for part in path.parts):
                continue
            files.append(path)
    return sorted(files)


def full_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = full_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    if isinstance(node, ast.Call):
        return full_name(node.func)
    return ""


def node_location(path: Path, node: ast.AST) -> str:
    line = getattr(node, "lineno", 1)
    return f"{path.relative_to(ROOT)}:{line}"


def colour_profile_nodes(path: Path, tree: ast.AST) -> set[ast.AST]:
    """Everything inside the one function that may use ImageCms; nothing when the file has none or several."""
    functions = [node for node in ast.walk(tree)
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == COLOUR_PROFILE_FUNCTION]
    return set(ast.walk(functions[0])) if path == COLOUR_PROFILE_SOURCE and len(functions) == 1 else set()


def validate_colour_profile_use(path: Path, tree: ast.AST) -> list[str]:
    allowed = colour_profile_nodes(path, tree)
    known = {node.value for node in allowed if isinstance(node, ast.Attribute) and node.attr in COLOUR_PROFILE_NAMES}
    called = {node.func for node in allowed if isinstance(node, ast.Call)}
    errors: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "ImageCms" and node not in known:
            errors.append(f"{node_location(path, node)}: `ImageCms` may be used only in `{COLOUR_PROFILE_FUNCTION}`, "
                          f"and only for {', '.join(sorted(COLOUR_PROFILE_NAMES))}.")
        if (isinstance(node, ast.Attribute) and node.attr == "ImageCms"
                or isinstance(node, ast.Constant) and node.value in ("ImageCms", "PIL.ImageCms")):
            errors.append(f"{node_location(path, node)}: reach `ImageCms` only by `from PIL import ImageCms` in `{COLOUR_PROFILE_FUNCTION}`.")
        if (isinstance(node, ast.Attribute) and node.value in known and node.attr in COLOUR_PROFILE_CALLS
                and node not in called):
            errors.append(f"{node_location(path, node)}: call `ImageCms.{node.attr}` where it is named, so its arguments can be checked.")
        if not isinstance(node, ast.Call):
            continue
        if full_name(node.func) == "ImageCms.ImageCmsProfile" and not (node.args and is_io_bytesio_call(node.args[0])):
            errors.append(f"{node_location(path, node)}: `ImageCms.ImageCmsProfile` must read from `io.BytesIO(...)`, not from local paths.")
        if full_name(node.func) == "ImageCms.profileToProfile" and not (
                len(node.args) >= 3 and all(isinstance(profile, ast.Call) and full_name(profile) in COLOUR_PROFILE_SOURCES
                                            for profile in node.args[1:3])):
            errors.append(f"{node_location(path, node)}: `ImageCms.profileToProfile` takes both profiles straight from "
                          f"{' or '.join(sorted(COLOUR_PROFILE_SOURCES))}: it also opens file paths.")
    return errors


def validate_pdf_program(path: Path, tree: ast.AST) -> list[str]:
    """In the app, pypdfium2 is named only inside the one function that runs as a program of its own."""
    if APP_ROOT not in path.parents:
        return []
    inside = {node for function in ast.walk(tree) if path == PDF_PROGRAM_SOURCE and isinstance(function, ast.FunctionDef)
              and function.name == PDF_PROGRAM_FUNCTION for node in ast.walk(function)}
    named = [node for node in ast.walk(tree) if node not in inside and (
        isinstance(node, ast.Import) and any(alias.name.split(".")[0] == "pypdfium2" for alias in node.names)
        or isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "pypdfium2"
        or isinstance(node, ast.Constant) and node.value == "pypdfium2")]
    return [f"{node_location(path, node)}: use pypdfium2 only in `{PDF_PROGRAM_FUNCTION}` of webapp/pdf_pages.py, which runs as "
            "a program of its own; the server cannot stop a page it draws itself." for node in named]


def validate_imports(path: Path, tree: ast.AST) -> list[str]:
    errors: list[str] = []
    colour_profile_code = colour_profile_nodes(path, tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "pypdfium2" and alias.asname == "pdfium":
                    continue
                if alias.name == "pypdfium2" or alias.name.startswith("pypdfium2."):
                    errors.append(f"{node_location(path, node)}: import pypdfium2 only as `import pypdfium2 as pdfium`.")
                if alias.name == "PIL" or alias.name.startswith("PIL."):
                    errors.append(f"{node_location(path, node)}: import Pillow only as `from PIL import Image`.")

        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "PIL":
                for alias in node.names:
                    if alias.name == "ImageCms" and alias.asname is None and node in colour_profile_code:
                        continue
                    if alias.name != "Image":
                        errors.append(f"{node_location(path, node)}: Pillow import `{alias.name}` is not allowed; use only `from PIL import Image`.")
                    if alias.name in FORBIDDEN_PIL_IMPORTS:
                        errors.append(f"{node_location(path, node)}: Pillow module `{alias.name}` can invoke non-local system features.")
            elif module.startswith("PIL."):
                errors.append(f"{node_location(path, node)}: Pillow submodule imports are not allowed; use only `from PIL import Image`.")

            if module == "pypdfium2" or module.startswith("pypdfium2."):
                errors.append(f"{node_location(path, node)}: pypdfium2 submodule imports are not allowed; use `import pypdfium2 as pdfium`.")
    return errors


def is_io_bytesio_call(node: ast.AST) -> bool:
    return isinstance(node, ast.Call) and full_name(node.func) == "io.BytesIO"


def validate_local_function(path: Path, function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    errors: list[str] = []
    for node in ast.walk(function):
        if node is function:
            continue
        name = full_name(node)
        if isinstance(node, ast.Name) and node.id in FORBIDDEN_LOCAL_NAMES:
            errors.append(f"{node_location(path, node)}: `{node.id}` is not allowed inside local PDF/Pillow rendering functions.")
        if isinstance(node, ast.Attribute):
            if name == "Image.show" or name.endswith(".show"):
                errors.append(f"{node_location(path, node)}: image display helpers are not allowed in local PDF/Pillow rendering functions.")
            for prefix in FORBIDDEN_LOCAL_CALL_PREFIXES:
                if name == prefix or name.startswith(f"{prefix}."):
                    errors.append(f"{node_location(path, node)}: `{name}` is not allowed inside local PDF/Pillow rendering functions.")
        if isinstance(node, ast.Call):
            call_name = full_name(node.func)
            if call_name == "Image.open":
                if not node.args or not is_io_bytesio_call(node.args[0]):
                    errors.append(f"{node_location(path, node)}: `Image.open` must read from `io.BytesIO(...)`, not from local paths or URLs.")
            for prefix in FORBIDDEN_LOCAL_CALL_PREFIXES:
                if call_name == prefix or call_name.startswith(f"{prefix}."):
                    errors.append(f"{node_location(path, node)}: `{call_name}` is not allowed inside local PDF/Pillow rendering functions.")
    return errors


def validate_local_functions(path: Path, tree: ast.AST) -> list[str]:
    errors: list[str] = []
    functions = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for name in sorted(PDF_LOCAL_FUNCTIONS_BY_FILE.get(path, set()) - set(functions)):
        errors.append(f"{path.relative_to(ROOT)}: expected local PDF/Pillow function `{name}` was not found.")
    for name in sorted(PDF_LOCAL_FUNCTIONS & set(functions)):
        errors.extend(validate_local_function(path, functions[name]))
    return errors


def main() -> int:
    errors: list[str] = []
    for path in iter_python_sources():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as exc:
            errors.append(f"{path.relative_to(ROOT)}:{exc.lineno}: Python syntax error: {exc.msg}")
            continue
        errors.extend(validate_imports(path, tree))
        errors.extend(validate_pdf_program(path, tree))
        errors.extend(validate_colour_profile_use(path, tree))
        errors.extend(validate_local_functions(path, tree))

    if errors:
        print("Local PDF dependency usage guard failed:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1

    print("Local PDF dependency usage guard passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
