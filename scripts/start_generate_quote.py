"""Starts generate_quote.py for the webapp: Python compiles the file it is told to run at every start, and keeps the
compiled copy only of a file that is imported (#429). `python scripts/generate_quote.py` still works by itself.

The app's image tells Python to keep no compiled copy (Nixpacks sets PYTHONDONTWRITEBYTECODE), so this start says it may."""
import sys

sys.dont_write_bytecode = False

import generate_quote  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(generate_quote.main())
