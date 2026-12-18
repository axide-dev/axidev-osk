import gc
import re
import weakref
from collections.abc import Iterator
from typing import Any

import pytest
from PySide6.QtCore import QPoint, QEvent
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from axidev_osk.attachments.runtime import AttachmentRuntime
from axidev_osk.config.reader import ConfigError
from axidev_osk.lua import LuaError
from axidev_osk.messages import RuntimeEvent
from axidev_osk.runtime.engine_messages import input_key, system_theme_changed
from axidev_osk.runtime.profile_runtime import state_set
from axidev_osk.styles.theme import AppTheme, installed_styles, widgets_kept
from lua_modules import axidev_osk, build_default_config, default_profile, themes
from support import (
    FakeOverlay,
    RecordingBackend,
    build_window,
    expect_logs,
    find_node,
    make_test_engine,
    qt_app,
    start_test_profile,
    wait_until,
)


@pytest.fixture
def app() -> Iterator[QApplication]:
    """The Qt application with the system's look, whose own look is put back afterwards."""

    app = qt_app()
    look = (app.styleSheet(), app.palette(), app.font())
    with widgets_kept():
        app.setStyleSheet("")
        app.setPalette(QPalette())
    style = app.style().name()
    yield app
    with widgets_kept():
        app.setStyleSheet("")
        app.setStyle(style)
        app.setStyleSheet(look[0])
        app.setPalette(look[1])
        app.setFont(look[2])


def style_name(app: QApplication) -> str:
    """The style in use, whose name a stylesheet hides."""

    with widgets_kept():
        app.setStyleSheet("")
    return app.style().name().lower()


def _decode(theme: dict[str, Any]) -> object:
    root = axidev_osk.config(
        active_profile="p",
        profiles={"p": axidev_osk.profile(theme=theme, windows=[axidev_osk.window(id="w", title="w", content=axidev_osk.box(id="r"))])},
    )
    return make_test_engine(RecordingBackend()).decoder().decode_config(root).active


class TestTheme:
    def test_default_profile_theme_sets_palette_and_stylesheet_and_keeps_the_system_font(self, app: QApplication) -> None:
        profile = make_test_engine(RecordingBackend()).decoder().decode_config(build_default_config()).active

        theme = AppTheme(app)
        theme.apply(profile.theme.initial)

        assert app.styleSheet() == profile.theme.initial.qss
        assert app.palette().color(QPalette.ColorRole.Window) == QColor("#0B0B10")
        assert app.palette().color(QPalette.ColorRole.Highlight) == QColor("#E61E8C")
        assert app.font().families() == theme.system.font.families()

    def test_a_theme_without_a_color_or_font_goes_back_to_the_base_ones(self, app: QApplication) -> None:
        theme = AppTheme(app)
        system = (app.palette().color(QPalette.ColorRole.Window), app.font().pixelSize(), style_name(app))
        other = next(style for style in installed_styles() if style.lower() != system[2].lower())
        themed = _decode({"style": other, "palette": {"window": "#FF0000"}, "font": {"families": ["Inter"], "pixel_size": 31}})
        plain = _decode({})

        theme.apply(themed.theme.initial)  # type: ignore[attr-defined]
        assert (app.font().pixelSize(), style_name(app)) == (31, other.lower())
        theme.apply(plain.theme.initial)  # type: ignore[attr-defined]

        assert (app.palette().color(QPalette.ColorRole.Window), app.font().pixelSize(), style_name(app)) == system

    def test_a_styled_button_takes_the_font_of_each_theme(self, request: pytest.FixtureRequest, app: QApplication) -> None:
        theme = AppTheme(app)
        button = QPushButton("a")
        request.addfinalizer(button.deleteLater)

        for family in ("First", "Second"):
            font = {"families": [family], "pixel_size": 14, "weight": "medium"}
            theme.apply(_decode({"qss": "QPushButton { font-size: 16px; }", "font": font}).theme.initial)  # type: ignore[attr-defined]
            button.ensurePolished()
            assert (button.font().families(), button.font().pixelSize()) == ([family], 16)

    def test_no_widget_goes_away_while_a_theme_is_applied(self, request: pytest.FixtureRequest, app: QApplication) -> None:
        """Qt crashes when it reaches a widget that Python's garbage collector deleted after Qt listed it."""

        class Garbage(QWidget):
            def __init__(self) -> None:
                super().__init__()
                self.itself = self

        class Watcher(QWidget):
            alive: list[bool] = []

            def changeEvent(self, event: QEvent) -> None:
                # Enough new objects to make the collector run, as any Python code Qt calls may.
                made = [[index] for index in range(200)]
                if garbage is not None and made:
                    self.alive.append(garbage() is not None)
                super().changeEvent(event)

        garbage: weakref.ref[QWidget] | None = None
        watcher = Watcher()
        request.addfinalizer(watcher.deleteLater)
        theme = AppTheme(app)
        values = _decode({"qss": "QWidget { font-size: 17px; }"}).theme.initial  # type: ignore[attr-defined]
        gc.collect()
        garbage = weakref.ref(Garbage())
        threshold = gc.get_threshold()
        request.addfinalizer(lambda: gc.set_threshold(*threshold))
        gc.set_threshold(100)

        theme.apply(values)

        assert Watcher.alive and all(Watcher.alive)

    def test_a_style_that_is_not_installed_gives_the_system_one(self, app: QApplication, caplog: pytest.LogCaptureFixture) -> None:
        system = style_name(app)

        with expect_logs(caplog, "WARNING") as logs:
            AppTheme(app).apply(_decode({"style": "gone"}).theme.initial)  # type: ignore[attr-defined]

        assert style_name(app) == system
        assert len(logs) == 1 and logs[0].startswith("Qt style 'gone' is not installed")

    def test_a_change_of_the_system_theme_is_reported_and_the_theme_stays(self, app: QApplication) -> None:
        theme = AppTheme(app)
        colors = theme.system.colors()
        theme.apply(_decode({"palette": {"window": "#FF0000"}}).theme.initial)  # type: ignore[attr-defined]
        # Noted at once: applications left by other tests answer the same event and set their own look.
        reports: list[tuple[dict[str, str], str]] = []
        theme.changed.connect(lambda: reports.append((theme.system.colors(), app.palette().window().color().name())))

        # What Qt sends when the desktop changes.
        app.sendEvent(app.styleHints(), QEvent(QEvent.Type.ThemeChange))
        wait_until(lambda: reports)

        assert reports == [(colors, "#ff0000")]

    def test_a_palette_role_bound_to_none_is_absent_like_a_written_none(self) -> None:
        profile = _decode(
            {"palette": {"window": "#FF0000", "highlight": lambda s: None, "base": None}}
        )

        assert dict(profile.theme.initial.palette) == {"window": "#FF0000"}  # type: ignore[attr-defined]

    def test_theme_rejects_unknown_palette_roles_and_malformed_colors(self, subtests: pytest.Subtests) -> None:
        cases = {
            "unknown keys: glow": {"palette": {"glow": "#FFFFFF"}},
            "must be a color": {"palette": {"window": "black"}},
            "must be one of": {"font": {"families": ["Inter"], "pixel_size": 14, "weight": "heavy"}},
        }
        for message, theme in cases.items():
            with subtests.test(message), pytest.raises(ConfigError, match=message):
                _decode(theme)

    def test_every_name_and_property_the_default_stylesheet_targets_exists_on_a_keyboard(self, request: pytest.FixtureRequest) -> None:
        qt_app()
        widgets: list[QWidget] = []
        for profile_name in ("default", "wheel"):
            engine = make_test_engine(RecordingBackend())
            attachments = AttachmentRuntime(engine.bindings, engine.attachments, window_lookup=lambda _id: None)
            profile = start_test_profile(engine, {**build_default_config(), "active_profile": profile_name})
            attachments.start(profile)
            window = build_window(
                request,
                profile.window("keyboard"),
                engine,
                attachments=attachments.for_window("keyboard"),
                overlay=FakeOverlay(uses_custom_chrome=True),
            )
            widgets += [window, *window.findChildren(QWidget)]
        object_names = {widget.objectName() for widget in widgets}
        properties = {bytes(name.data()).decode() for widget in widgets for name in widget.dynamicPropertyNames()}
        selectors = "".join(re.findall(r"([^{}]+)\{", profile.theme.initial.qss))

        assert set(re.findall(r"#([A-Za-z_][\w-]*)", selectors)) - object_names == set()
        assert set(re.findall(r"\[([A-Za-z_]\w*)", selectors)) - properties == set()


class KeyboardLook:
    """The bundled keyboard, following the look chosen in its settings as the app does."""

    def __init__(self, request: pytest.FixtureRequest, app: QApplication, profile: str = "default", look: str = "axidev") -> None:
        self.engine = make_test_engine(RecordingBackend())
        self.theme = AppTheme(app)
        system = self.theme.system
        self.send = self.engine.dispatcher.dispatch
        self.send(system_theme_changed(system.style, installed_styles(), system.colors()))
        config = start_test_profile(self.engine, {**build_default_config(), "active_profile": profile})
        unbind = self.engine.bindings.bind(
            config.theme.decode, "theme", lambda values, _previous: self.theme.apply(values), fallback=config.theme.initial
        )
        request.addfinalizer(unbind)
        self.send(state_set("settings.theme", look))
        attachments = AttachmentRuntime(self.engine.bindings, self.engine.attachments, window_lookup=lambda _id: None)
        attachments.start(config)
        self.window = build_window(
            request,
            config.window("keyboard"),
            self.engine,
            attachments=attachments.for_window("keyboard"),
            overlay=FakeOverlay(uses_custom_chrome=True),
        )

    def choose(self, look: str) -> None:
        self.send(state_set("settings.theme", look))

    def color(self, node: str) -> QColor:
        """What a key's face looks like, beside its legend."""

        key = find_node(self.window, node)
        return key.grab().toImage().pixelColor(key.width() // 2, 5)


class TestLooks:
    def test_keys_keep_their_size_and_show_their_state_in_every_look(
        self, request: pytest.FixtureRequest, app: QApplication, subtests: pytest.Subtests
    ) -> None:
        keyboard = KeyboardLook(request, app)
        keyboard.choose("system")
        size = find_node(keyboard.window, "key:AC01").sizeHint()

        for look in ("system", *(style for style in installed_styles() if style != "windowsvista")):
            with subtests.test(look):
                keyboard.choose(look)
                hint = find_node(keyboard.window, "key:AC01").sizeHint()
                idle = keyboard.color("key:AC01")
                keyboard.send(input_key("A", "a", (), True))
                pressed = keyboard.color("key:AC01")
                keyboard.send(input_key("A", "a", (), False))

                # Each style counts its own frame in the size, a pixel or so on each side.
                assert abs(hint.width() - size.width()) <= 2
                assert abs(hint.height() - size.height()) <= 2
                assert sum(abs(a - b) for a, b in zip(idle.getRgb(), pressed.getRgb())) > 60

    def test_a_key_looks_the_same_before_and_after_it_is_typed(
        self, request: pytest.FixtureRequest, app: QApplication, subtests: pytest.Subtests
    ) -> None:
        for look in ("axidev", "system", "Fusion"):
            with subtests.test(look):
                keyboard = KeyboardLook(request, app, look=look)
                keyboard.window.show()
                app.processEvents()
                # Seen through the keys, as the pointer's glow is.
                surface = keyboard.window.centralWidget()
                backdrop = QWidget(surface)
                backdrop.setGeometry(surface.rect())
                backdrop.setStyleSheet("background: #00ff00;")
                backdrop.lower()
                backdrop.show()
                key = find_node(keyboard.window, "key:AC01")
                corner = key.mapTo(keyboard.window, QPoint())

                def face() -> QColor:
                    image = keyboard.window.grab().toImage()
                    return image.pixelColor(corner.x() + key.width() // 2, corner.y() + 5)

                fresh = face()
                keyboard.send(input_key("A", "a", (), True))
                keyboard.send(input_key("A", "a", (), False))

                assert face() == fresh

    def test_opening_the_settings_leaves_the_button_and_the_keys_in_place(
        self, request: pytest.FixtureRequest, app: QApplication, subtests: pytest.Subtests
    ) -> None:
        for profile in ("default", "wheel"):
            with subtests.test(profile):
                keyboard = KeyboardLook(request, app, profile)
                keyboard.window.show()
                toggle = find_node(keyboard.window, "keyboard:strip:toggle")
                theme = find_node(keyboard.window, "keyboard:theme-menu")

                def place(node: QWidget) -> QPoint:
                    return node.mapTo(keyboard.window, QPoint())

                def tap(node: str) -> None:
                    keyboard.send(RuntimeEvent("button.released", {"node": node, "button": "left"}))
                    # The window settles over a few rounds of events.
                    for _ in range(10):
                        app.processEvents()

                closed = place(toggle)
                tap("keyboard:strip:toggle")
                assert place(toggle) == closed
                row = place(theme)
                height = keyboard.window.height()
                for menu in ("theme", "dwell", "profile"):
                    tap(f"keyboard:{menu}-menu")
                    assert place(toggle) == closed
                    assert place(theme) == row
                    assert keyboard.window.height() > height

    def test_a_chosen_style_that_is_gone_gives_the_keyboard_its_own_look(
        self, request: pytest.FixtureRequest, app: QApplication
    ) -> None:
        keyboard = KeyboardLook(request, app)

        own = app.styleSheet()
        keyboard.choose("system")

        keyboard.choose("gone")

        assert app.styleSheet() == own

    def test_the_system_look_follows_the_system_colors(self, request: pytest.FixtureRequest, app: QApplication) -> None:
        keyboard = KeyboardLook(request, app)
        keyboard.choose("system")

        keyboard.send(system_theme_changed("Fusion", ["Fusion"], {**keyboard.theme.system.colors(), "button": "#123456"}))

        assert "#123456" in app.styleSheet()

    def test_the_theme_menu_lists_what_is_installed_and_picking_applies_it(
        self, request: pytest.FixtureRequest, app: QApplication
    ) -> None:
        keyboard = KeyboardLook(request, app)
        names = ["Axidev", "System colors", *(style for style in installed_styles() if style != "windowsvista")]
        rows = [find_node(keyboard.window, f"keyboard:theme-menu:choice:{index}") for index in range(16)]

        assert [row.text() for row in rows if not row.isHidden()] == names  # type: ignore[attr-defined]
        keyboard.send(RuntimeEvent("button.released", {"node": "keyboard:theme-menu:choice:2", "button": "left"}))
        assert style_name(app) == names[2].lower()
        assert keyboard.engine.profile.state.get(("settings", "theme")) == names[2]


FOREST = {"window": "#10201a", "button": "#1c3328", "text": "#e8f5ee", "accent": "#4fd18b"}


class TestCustomThemes:
    """Themes a config adds to its list, chosen in the keyboard's menu."""

    def _keyboard(
        self, request: pytest.FixtureRequest, app: QApplication, monkeypatch: pytest.MonkeyPatch, *added: dict[str, Any]
    ) -> KeyboardLook:
        monkeypatch.setattr(default_profile, "THEMES", [*default_profile.THEMES, *added])
        return KeyboardLook(request, app)

    def test_a_theme_in_the_list_is_in_the_menu_and_colors_the_keyboard(
        self, request: pytest.FixtureRequest, app: QApplication, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        keyboard = self._keyboard(request, app, monkeypatch, themes.theme("Forest", **FOREST))

        row = find_node(keyboard.window, "keyboard:theme-menu:choice:2")
        assert row.text() == "Forest"  # type: ignore[attr-defined]
        keyboard.send(RuntimeEvent("button.released", {"node": "keyboard:theme-menu:choice:2", "button": "left"}))

        assert keyboard.engine.profile.state.get(("settings", "theme")) == "Forest"
        # Prompt buttons and labels take these from the palette.
        assert app.palette().window().color() == QColor(FOREST["window"])
        assert app.palette().buttonText().color() == QColor(FOREST["text"])
        face = keyboard.color("key:AC01")
        assert face.green() > face.red() and face.green() > face.blue()

    def test_the_glow_and_the_corner_indicator_follow_the_theme(self) -> None:
        theme = themes.theme("Forest", **FOREST, edge="#223344", latched="#556677")

        def current(_state: object) -> dict[str, Any]:
            return theme

        assert themes.pointer_locator(current)["gap_color"](None) == "#223344"
        corners = {field: color(None)[3:] for field, color in themes.hot_corners(current).items()}
        assert corners == {
            "indicator_background": "10201a",
            "indicator_track": "223344",
            "indicator_progress": "4fd18b",
            "indicator_center": "556677",
        }

    def test_a_field_taken_away_is_made_from_the_colors_again(self) -> None:
        plain = themes.theme("Forest", **FOREST)
        cleared = themes.theme("Forest", **FOREST, palette=axidev_osk.null, style=axidev_osk.null)

        state: dict[str, object] = {}
        looks = [themes.look(lambda _state, entry=entry: entry)["palette"](state) for entry in (plain, cleared)]
        assert looks[0] == looks[1]
        assert looks[0]["window"] == FOREST["window"]

    def test_a_theme_may_set_its_font_its_style_and_its_own_rules(
        self, request: pytest.FixtureRequest, app: QApplication, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        font = {"families": ["Forest Sans"], "pixel_size": 15}
        rules = "QPushButton { color: ${accent}; }"
        keyboard = self._keyboard(request, app, monkeypatch, themes.theme("Forest", **FOREST, font=font, style="Fusion", qss=rules))

        keyboard.choose("Forest")

        key = find_node(keyboard.window, "key:AC01")
        assert key.font().families() == ["Forest Sans"]
        assert key.palette().buttonText().color() == QColor(FOREST["accent"])
        assert style_name(app) == "fusion"

    def test_a_theme_with_the_id_of_a_style_takes_its_place(
        self, request: pytest.FixtureRequest, app: QApplication, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        keyboard = self._keyboard(request, app, monkeypatch, themes.theme("My Fusion", id="Fusion", **FOREST))

        keyboard.choose("Fusion")

        assert app.palette().window().color() == QColor(FOREST["window"])

    @pytest.mark.parametrize(
        ("fields", "problem"),
        [
            ({**FOREST, "accent": None}, "needs a color for accent"),
            ({**FOREST, "border": "green"}, "has 'green' as border"),
            ({**FOREST, "acent": "#4fd18b"}, "has no field acent"),
            ({**FOREST, "qss": "QPushButton { color: ${acent}; }"}, "'acent'"),
        ],
    )
    def test_a_mistake_names_the_theme_and_the_field(self, fields: dict[str, object], problem: str) -> None:
        with pytest.raises(LuaError, match="Theme 'Forest'") as raised:
            themes.theme("Forest", **fields)

        assert problem in str(raised.value)
