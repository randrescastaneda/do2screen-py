"""Registry adapter behaviour with the installed registry and simulated failures."""

from __future__ import annotations

import pytest

from do2screen import registry as registry_module
from do2screen.registry import (
    RegistryAdapter,
    RegistryIncompatibilityError,
)


class RegistryWithFault:
    """Delegate lookups to the installed dictionary except the methods under test."""

    def __getattr__(self, name):
        import stata_registry

        return getattr(stata_registry, name)


class _BrokenRegistry(RegistryWithFault):
    # override the inherited method with a non-callable to simulate a missing
    # API surface on the upstream package.
    variable_effect = None


def test_resolves_known_command(registry):
    assert registry.canonical_command("generate") == "generate"


def test_resolves_abbreviation(registry):
    assert registry.canonical_command("g") == "generate"
    assert registry.canonical_command("ge") == "generate"
    assert registry.canonical_command("gen") == "generate"


def test_command_that_cannot_be_abbreviated(registry):
    # replace cannot be abbreviated; a common wrong abbreviation must fail.
    assert registry.canonical_command("re") is None
    assert registry.canonical_command("rep") is None


def test_unknown_token(registry):
    assert registry.canonical_command("notacommand") is None
    assert registry.canonical_command("whatever") is None


def test_upstream_unknown_token_is_normalized_to_none():
    adapter = RegistryAdapter()
    assert adapter.canonical_command("not_a_real_stata_command") is None


def test_prefix_detection(registry):
    assert registry.is_prefix("bysort") is True
    assert registry.is_prefix("generate") is False


def test_variable_effect_resolves_abbreviations(registry):
    assert registry.variable_effect("generate") == "creates"
    assert registry.variable_effect("gen") == "creates"
    assert registry.variable_effect("replace") == "modifies"
    assert registry.variable_effect("drop") == "removes"
    assert registry.variable_effect("label") == "labels"
    assert registry.variable_effect("rename") == "renames"


def test_is_include(registry):
    assert registry.is_include("include") is True
    assert registry.is_include("do") is True
    assert registry.is_include("generate") is False


def test_absent_registry_fails_cleanly_at_runtime(monkeypatch):
    monkeypatch.setattr(
        registry_module,
        "_load_module",
        lambda: (None, "simulated missing registry"),
    )
    adapter = RegistryAdapter()
    assert adapter.available is False
    assert "Registry" in adapter.describe_issue()
    with pytest.raises(RegistryIncompatibilityError):
        adapter.canonical_command("generate")


def test_broken_api_reported_as_incompatible():
    adapter = RegistryAdapter(module=_BrokenRegistry())
    assert adapter.available is False
    assert "variable_effect" in adapter.describe_issue()
    with pytest.raises(RegistryIncompatibilityError):
        adapter.variable_effect("generate")


def test_missing_is_include_is_incompatible():
    class NoInclude(RegistryWithFault):
        is_include = None  # upstream does not export the optional method

    adapter = RegistryAdapter(module=NoInclude())
    assert adapter.available is True
    assert adapter.source_driver_available is False
    with pytest.raises(RegistryIncompatibilityError):
        adapter.ensure_source_driver()


def test_old_source_driver_registry_is_incompatible():
    class OldRegistry(RegistryWithFault):
        __version__ = "0.3.9"

    adapter = RegistryAdapter(module=OldRegistry())
    with pytest.raises(RegistryIncompatibilityError, match="too old"):
        adapter.ensure_source_driver()


def test_raising_is_include_is_normalized():
    class RaisingInclude(RegistryWithFault):
        def is_include(self, command):
            raise RuntimeError("broken lookup")

    adapter = RegistryAdapter(module=RaisingInclude())
    with pytest.raises(RegistryIncompatibilityError):
        adapter.is_include("do")


def test_registry_module_is_never_imported_at_import_time():
    # The module must be importable without the registry present.
    import importlib

    assert importlib.util.find_spec("do2screen.registry") is not None
    assert registry_module._MODULE_NAME == "stata_registry"


def test_old_registry_cannot_silently_link_across_dataset_changes(tmp_path):
    from do2screen.parser import Parser

    class BeforeRoles(RegistryWithFault):
        __version__ = "0.4.0"
        command_role = None

    registry = RegistryAdapter(module=BeforeRoles())
    with pytest.raises(RegistryIncompatibilityError, match="command_role"):
        registry.ensure_source_driver()
    source = tmp_path / "loaded.do"
    source.write_text('gen x = a\nuse "new", clear\ngen out = x\n', encoding="utf-8")
    graph = Parser(registry).parse_graph(source)
    assert graph.attributions == []
    assert [block.range.start_line for block in graph.unresolved] == [1, 2, 3]
    assert all("0.6.0" in block.context["registry_error"] for block in graph.unresolved)


@pytest.mark.parametrize("mode", ["single", "files"])
@pytest.mark.parametrize("version,roles,message", [
    ("0.5.0", None, "too old"),
    ("0.6.0", frozenset({"read_varlist"}), "lacks required tracing roles"),
])
def test_public_traces_refuse_incomplete_dictionary(
    tmp_path, monkeypatch, mode, version, roles, message
):
    from do2screen import trace, trace_files

    class IncompleteRegistry(RegistryWithFault):
        __version__ = version

        def available_command_roles(self):
            return roles

    monkeypatch.setattr(registry_module, "_load_module", lambda: (IncompleteRegistry(), None))
    path = tmp_path / "source.do"
    path.write_text("format y %4.0f")
    with pytest.raises(RegistryIncompatibilityError, match=message):
        if mode == "single":
            trace(path, "y")
        else:
            trace_files([path], "y")
