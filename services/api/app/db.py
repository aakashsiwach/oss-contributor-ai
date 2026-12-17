"""Compatibility facade; new code should import from :mod:`app.core.db`."""

import sys

from app.core import db as _implementation

sys.modules[__name__] = _implementation
