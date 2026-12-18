from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QWidget

from axidev_osk.components.pointer_locator import PointerLocator, install_pointer_locator
from axidev_osk.config.models import PointerLocatorConfig
from axidev_osk.windows.surface import RootSurface
from support import qt_app


def _config() -> PointerLocatorConfig:
    return PointerLocatorConfig(
        id="test-pointer-locator",
        radius_percent=30,
        maximum_opacity_percent=60,
        radius_standard_deviations=3,
        gap_color="#242424",
    )


def _surface_with_content() -> tuple[RootSurface, QWidget]:
    surface = RootSurface()
    surface.resize(300, 160)
    content = QWidget(surface)
    content.setGeometry(surface.rect())
    content.show()
    return surface, content


class TestRootSurfaceComponent:
    @pytest.fixture(autouse=True)
    def _set_up(self) -> None:
        qt_app()

    def test_background_component_is_fitted_below_surface_content(self) -> None:
        surface, content = _surface_with_content()
        background = QWidget()
        background.show()

        surface.install_background_component(background)

        assert background.parentWidget() is surface
        assert background.geometry() == surface.rect()
        assert surface.childAt(QPoint(20, 20)) is content

    def test_background_components_keep_install_order_below_content(self, request: pytest.FixtureRequest) -> None:
        surface, content = _surface_with_content()
        first = QWidget()
        second = QWidget()

        surface.install_background_component(first)
        surface.install_background_component(second)
        surface.show()
        request.addfinalizer(surface.close)
        surface.resize(400, 220)

        assert surface.children() == [first, second, content]
        assert first.geometry() == surface.rect()
        assert second.geometry() == surface.rect()

    def test_pointer_locator_installs_as_background_component(self) -> None:
        surface, content = _surface_with_content()

        locator = install_pointer_locator(surface, _config())

        assert isinstance(locator, PointerLocator)
        assert surface.findChild(PointerLocator, "pointerLocator") is locator
        assert locator.parentWidget() is surface
        assert locator.property("componentId") == _config().id
        assert surface.property("pointerLocatorEnabled")
        assert surface.children() == [locator, content]
