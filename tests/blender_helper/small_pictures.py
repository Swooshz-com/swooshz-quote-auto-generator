"""convert.py as it is, with small one-sample pictures, for tests about what is measured and exported.

Run only by tests/test_blender_helper_container.py, as a helper's HELPER_CONVERT script.
"""
import sys

sys.path.insert(0, "/opt/sqag-helper")

import convert  # noqa: E402

convert.SAMPLES, convert.LONG_EDGE, convert.SHORT_EDGE = 1, 480, 320
convert.main()
