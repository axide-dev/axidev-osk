from __future__ import annotations

from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QMainWindow, QWidget

from axidev_osk.windows.opacity import WindowOpacityController
from support import qt_app


class TestWindowOpacityController:
    @pytest.fixture(autouse=True)
    def _app(self) -> None:
        qt_app()

    def test_wayland_applies_every_opacity_value_to_content(self) -> None:
        window = QMainWindow()
        content = QWidget()
        window.setCentralWidget(content)
        controller = WindowOpacityController(window)

        with patch(
            "axidev_osk.windows.opacity.QGuiApplication.platformName",
            return_value="wayland",
        ):
            controller.set_opacity(0.85)
            effect = content.graphicsEffect()
            assert effect is not None
            assert effect.opacity() == pytest.approx(0.85, abs=0.005)

            controller.set_opacity(0.01)
            assert content.graphicsEffect() is effect
            assert effect.opacity() == pytest.approx(0.01, abs=0.005)

    def test_non_wayland_applies_opacity_to_native_window(self) -> None:
        window = QMainWindow()
        window.setCentralWidget(QWidget())
        controller = WindowOpacityController(window)

        with patch(
            "axidev_osk.windows.opacity.QGuiApplication.platformName",
            return_value="windows",
        ):
            controller.set_opacity(0.42)

        assert window.windowOpacity() == pytest.approx(0.42, abs=0.005)
        assert window.centralWidget().graphicsEffect() is None
