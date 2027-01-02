"""Support the same test bootstrap for package and standalone imports."""

import sys

if "_test_env" not in sys.modules:
    from . import _test_env

    sys.modules["_test_env"] = _test_env
