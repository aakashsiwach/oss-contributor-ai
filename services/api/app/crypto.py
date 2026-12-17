"""Compatibility facade; new code should import from :mod:`app.core.crypto`."""

import sys

from app.core import crypto as _implementation

sys.modules[__name__] = _implementation
