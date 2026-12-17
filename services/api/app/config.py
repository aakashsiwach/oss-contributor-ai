"""Compatibility facade; new code should import from :mod:`app.core.config`."""

import sys

from app.core import config as _implementation

sys.modules[__name__] = _implementation
