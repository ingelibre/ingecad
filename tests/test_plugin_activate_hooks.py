# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Marco Sumari Tellez and IngeCAD contributors.
"""on_activate / on_deactivate (contract level 3): what a plugin sets up
for the whole program by itself -- a patched class, a timer -- comes down
when it is turned off and back up when it is turned on again, with no
restart. Asked for by the architecture plugin, whose patches outlived
turning it off. Once per program: the first window on, the last one off."""
from __future__ import annotations

from pathlib import Path

import pytest

from core import plugins
from core.plugins import LoadedPlugin, PluginManager, PluginSpec
from tests.test_plugin_api_version import _Host


class _EchoHost(_Host):
    def __init__(self):
        super().__init__()
        self.said = []

    def echo(self, text):
        self.said.append(text)


@pytest.fixture
def calls(monkeypatch):
    monkeypatch.setattr(plugins, "_HOOKED", plugins.Counter())
    return []


def _manager(spec):
    manager = PluginManager(_EchoHost(), bundled_dir=Path("/nonexistent"),
                            user_dir=Path("/nonexistent"))
    manager.loaded[spec.id] = LoadedPlugin(spec.id, Path("."), False, spec=spec)
    return manager


def _spec(calls, **extra):
    return PluginSpec(
        id="patcher", name="Patcher", api_version=3,
        commands={"PATCHPING": lambda ctx: None},
        on_activate=lambda ctx: calls.append("on"),
        on_deactivate=lambda ctx: calls.append("off"), **extra)


def test_turned_off_and_on_again_it_sets_itself_up_again(calls):
    manager = _manager(_spec(calls))
    assert manager.activate("patcher")
    assert calls == ["on"]
    assert "PATCHPING" in manager.host.commands     # registered before on_activate
    manager.deactivate("patcher")
    assert calls == ["on", "off"]
    assert manager.activate("patcher")
    assert calls == ["on", "off", "on"]


def test_once_per_program_the_first_window_on_the_last_off(calls):
    spec = _spec(calls)
    first, second = _manager(spec), _manager(spec)
    first.activate("patcher")
    second.activate("patcher")
    assert calls == ["on"]
    first.deactivate("patcher")
    assert calls == ["on"]                          # the second still uses it
    second.deactivate("patcher")
    assert calls == ["on", "off"]


def test_a_failing_on_activate_turns_nothing_on(calls):
    def boom(ctx):
        raise RuntimeError("no")

    spec = PluginSpec(id="patcher", name="Patcher", api_version=3,
                      commands={"PATCHPING": lambda ctx: None},
                      on_activate=boom,
                      on_deactivate=lambda ctx: calls.append("off"))
    manager = _manager(spec)
    assert manager.activate("patcher") is False
    assert "PATCHPING" not in manager.host.commands
    assert calls == []                              # nothing to take down
    assert plugins._HOOKED["patcher"] == 0


def test_a_failing_on_deactivate_is_told_and_the_rest_comes_off(calls):
    def boom(ctx):
        raise RuntimeError("stuck")

    spec = PluginSpec(id="patcher", name="Patcher", api_version=3,
                      commands={"PATCHPING": lambda ctx: None},
                      on_deactivate=boom)
    manager = _manager(spec)
    manager.activate("patcher")
    manager.deactivate("patcher")
    assert "PATCHPING" not in manager.host.commands
    assert any("on_deactivate" in s and "stuck" in s for s in manager.host.said)
