"""Regression tests for the API core package and legacy import compatibility."""

from importlib import import_module


def test_legacy_foundation_imports_resolve_to_core_modules() -> None:
    for module_name in ("config", "db", "errors", "crypto"):
        core_module = import_module(f"app.core.{module_name}")
        compatibility_module = import_module(f"app.{module_name}")
        assert compatibility_module is core_module
