from __future__ import annotations

import os
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject

from axidev_osk.app import CONTEXT_ENV, ApplicationMode, _input_panel_services, launch_context
from axidev_osk.platform.overlay import OverlayBackend


class TestInputPanelRuntime:
    def test_input_panel_starts_only_keyboard_service(self) -> None:
        app = QObject()

        services = _input_panel_services(
            app,
            OverlayBackend.WAYLAND_INPUT_PANEL,
            mode=ApplicationMode.PLASMA_LOCK,
        )

        assert services is not None
        assert len(tuple(services.services())) == 2
        assert len(tuple(services.autostart_services())) == 1

    def test_plasma_login_input_panel_starts_keyboard_without_lock_monitor(self) -> None:
        services = _input_panel_services(
            QObject(),
            OverlayBackend.WAYLAND_INPUT_PANEL,
            mode=ApplicationMode.PLASMA_LOGIN,
        )

        assert services is not None
        assert len(tuple(services.services())) == 1
        assert tuple(services.autostart_services()) == tuple(services.services())

    def test_ordinary_overlay_uses_default_services(self) -> None:
        services = _input_panel_services(
            Mock(),
            OverlayBackend.WAYLAND_LAYER_SHELL,
            mode=ApplicationMode.DESKTOP,
        )

        assert services is None


class TestLaunchContext:
    def test_variable_and_argument_add_up_and_the_variable_is_not_inherited(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(CONTEXT_ENV, "lock, no-ghost,")

        assert launch_context("theme=dark") == ["lock", "no-ghost", "theme=dark"]
        assert CONTEXT_ENV not in os.environ

    def test_an_ordinary_launch_has_no_context(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(CONTEXT_ENV, raising=False)

        assert launch_context("") == []
