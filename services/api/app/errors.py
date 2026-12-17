"""Compatibility facade; new code should import from :mod:`app.core.errors`."""

import sys

from app.core import errors as _implementation

sys.modules[__name__] = _implementation
