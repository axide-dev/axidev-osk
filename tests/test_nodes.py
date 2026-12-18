from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QKeySequence, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QStackedWidget, QWidget

from axidev_osk.components.button import Button
from axidev_osk.config.profile import ProfileConfig
from axidev_osk.config.reader import ConfigError
from axidev_osk.messages import DataMap
from axidev_osk.nodes import NodeKind
from axidev_osk.python_defaults import axidev_osk
from axidev_osk.runtime.engine_messages import keyboard_status_changed
from axidev_osk.runtime.functions import CallbackContext
from axidev_osk.runtime.profile_runtime import CALLBACK_FAILED, state_set
from support import RecordingBackend, build_window, find_node, make_test_engine, qt_app, start_test_profile


def _button(node_id: str, **fields: object) -> dict[str, object]:
    return {"kind": "button", "id": node_id, **fields}


class TestNode:
    @pytest.fixture(autouse=True)
    def _set_up(self) -> None:
        qt_app()
        self.engine = make_test_engine(RecordingBackend())
        self.pressed: list[DataMap] = []

    def _profile(self, content: dict[str, object], state: DataMap | None = None) -> ProfileConfig:
        window = {"id": "pad", "title": "Pad", "opacity": 0.9, "style": {"object_name": "padWindow"}, "content": content}
        return start_test_profile(
            self.engine,
            {"active_profile": "p", "profiles": {"p": {"state": state or {}, "windows": [window]}}},
        )

    def _window(self, request: pytest.FixtureRequest, profile: ProfileConfig) -> QWidget:
        window = build_window(request, profile.window("pad"), self.engine)
        window.show()
        return window

    def _find(self, window: QWidget, node_id: str) -> QWidget:
        return find_node(window, node_id)

    def test_buttons_bind_labels_and_states_to_profile_state(self, request: pytest.FixtureRequest) -> None:
        def legend(state: object) -> str:
            return "A" if state.shift else "a"  # type: ignore[attr-defined]

        profile = self._profile(
            {
                "kind": "grid",
                "id": "keys",
                "spacing": 4,
                "children": [
                    _button(
                        "a",
                        label=legend,
                        style={"properties": lambda s: {"latched": s.shift}},
                        cell={"row": 0, "column": 0},
                    ),
                    _button("plain", label="Plain", cell={"row": 0, "column": 1, "column_span": 2}),
                ],
            },
            state={"shift": axidev_osk.var("boolean", False)},
        )
        window = self._window(request, profile)
        key = self._find(window, "a")
        assert isinstance(key, Button)

        assert (key.text(), key.property("latched")) == ("a", False)
        self.engine.dispatcher.dispatch(state_set("shift", True))

        assert (key.text(), key.property("latched")) == ("A", True)
        assert self._find(window, "plain").text() == "Plain"  # type: ignore[attr-defined]
        assert key.focusPolicy() == Qt.FocusPolicy.NoFocus
        assert window.objectName() == "padWindow"

    def test_a_grid_shares_spare_space_by_its_bound_row_and_column_stretch(self, request: pytest.FixtureRequest) -> None:
        profile = self._profile(
            {
                "kind": "grid",
                "id": "keys",
                "column_stretch": lambda s: [3, 1] if s.wide_first else [],
                "row_stretch": [0, 1],
                "children": [
                    _button("a", cell={"row": 0, "column": 0}),
                    _button("b", cell={"row": 0, "column": 1}),
                    _button("c", cell={"row": 1, "column": 0, "column_span": 2}),
                ],
            },
            state={"wide_first": axidev_osk.var("boolean", True)},
        )
        window = self._window(request, profile)
        window.resize(400, 300)
        QApplication.processEvents()
        a, b, c = (self._find(window, node_id) for node_id in ("a", "b", "c"))

        assert a.width() == 3 * b.width()
        assert a.height() < c.height()
        self.engine.dispatcher.dispatch(state_set("wide_first", False))
        QApplication.processEvents()

        assert a.width() == b.width()

    def test_buttons_report_the_pointer_entering_and_leaving(self, request: pytest.FixtureRequest) -> None:
        seen: list[tuple[str, str]] = []

        def record(name: str) -> object:
            return lambda ctx, event: seen.append((name, event["node"])) or []

        profile = self._profile(
            {
                "kind": "box",
                "id": "row",
                "children": [_button("a", on_enter=record("enter"), on_leave=record("leave"))],
            }
        )
        key = self._find(self._window(request, profile), "a")
        # Showing the window may report the pointer already over it, so start from the pointer outside.
        QApplication.sendEvent(key, QEvent(QEvent.Type.Leave))
        self.engine.dispatcher.process_pending()
        seen.clear()

        QApplication.sendEvent(key, QEnterEvent(QPointF(1, 1), QPointF(1, 1), QPointF(1, 1)))
        QApplication.sendEvent(key, QEnterEvent(QPointF(2, 2), QPointF(2, 2), QPointF(2, 2)))
        QApplication.sendEvent(key, QEvent(QEvent.Type.Leave))
        self.engine.dispatcher.process_pending()

        assert seen == [("enter", "a"), ("leave", "a")]

    def test_a_node_reporting_the_pointer_follows_a_swipe_across_its_children_with_its_button(self, request: pytest.FixtureRequest) -> None:
        reports: list[tuple[str, str, float, float]] = []
        buttons: list[object] = []
        pressed: list[str] = []

        def record(ctx: object, event: DataMap) -> list[object]:
            del ctx
            reports.append((str(event["name"]), str(event["node"]), float(event["x"]), float(event["y"])))  # type: ignore[arg-type]
            buttons.append(event.get("button"))
            return []

        def on(name: str) -> object:
            return lambda ctx, event: record(ctx, {**event, "name": name})

        window = {
            "id": "pad",
            "title": "Pad",
            "content": {
                "kind": "grid",
                "id": "keys",
                "reports_pointer": True,
                "children": [
                    _button("a", cell={"row": 0, "column": 0}, on_press=lambda ctx, event: pressed.append(event["node"]) or []),
                    _button("b", cell={"row": 0, "column": 1}),
                ],
            },
        }
        handlers = {name: on(name) for name in ("node.pointer_pressed", "node.pointer_moved", "node.pointer_released")}
        profile = start_test_profile(
            self.engine,
            {"active_profile": "p", "profiles": {"p": {"windows": [window], "on": handlers}}},
        )
        shown = self._window(request, profile)
        shown.resize(200, 60)
        QTest.qWait(10)
        grid, a, b = (self._find(shown, node_id) for node_id in ("keys", "a", "b"))
        start = a.rect().center()
        end = b.mapTo(a, b.rect().center())

        QTest.mousePress(a, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, start)
        QTest.mouseMove(a, end)
        QTest.mouseRelease(a, Qt.MouseButton.RightButton, Qt.KeyboardModifier.NoModifier, end)
        QTest.qWait(10)

        in_grid = (a.mapTo(grid, start), a.mapTo(grid, end))
        assert pressed == ["a"]
        assert (
            [(name, node) for name, node, _x, _y in reports]
            == [("node.pointer_pressed", "keys"), ("node.pointer_moved", "keys"), ("node.pointer_released", "keys")]
        )
        assert (reports[0][2], reports[0][3]) == (in_grid[0].x(), in_grid[0].y())
        assert (reports[2][2], reports[2][3]) == (in_grid[1].x(), in_grid[1].y())
        assert buttons == ["right", None, "right"]

    def test_a_press_whose_release_was_lost_ends_at_the_next_press(self, request: pytest.FixtureRequest) -> None:
        reports: list[tuple[str, object]] = []

        def on(name: str) -> object:
            return lambda ctx, event: reports.append((name, event.get("button"))) or []

        window = {"id": "pad", "title": "Pad", "content": {"kind": "box", "id": "row", "reports_pointer": True, "children": [_button("a")]}}
        handlers = {name: on(name) for name in ("node.pointer_pressed", "node.pointer_released")}
        profile = start_test_profile(self.engine, {"active_profile": "p", "profiles": {"p": {"windows": [window], "on": handlers}}})
        shown = self._window(request, profile)
        QTest.qWait(10)
        a = self._find(shown, "a")
        point = a.rect().center()

        # The window hides mid-press, so the release never reaches the node.
        QTest.mousePress(a, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        shown.hide()
        shown.show()
        QTest.qWait(10)
        QTest.mousePress(a, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        QTest.mouseRelease(a, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)
        QTest.qWait(10)

        assert reports == [("node.pointer_pressed", "left"), ("node.pointer_pressed", "left"), ("node.pointer_released", "left")]

    def test_nodes_that_opt_in_report_hovering_leaving_and_wheel_turns(self, request: pytest.FixtureRequest) -> None:
        reports: list[DataMap] = []

        def record(name: str) -> object:
            return lambda ctx, event: reports.append({"name": name, **event}) or []

        window = {
            "id": "pad",
            "title": "Pad",
            "content": {
                "kind": "box",
                "id": "row",
                "reports_hover": True,
                "reports_wheel": True,
                "children": [_button("a"), _button("quiet")],
            },
        }
        names = ("node.pointer_hovered", "node.pointer_left", "node.wheel")
        profile = start_test_profile(
            self.engine,
            {"active_profile": "p", "profiles": {"p": {"windows": [window], "on": {n: record(n) for n in names}}}},
        )
        shown = self._window(request, profile)
        shown.resize(200, 60)
        QTest.qWait(10)
        row, a = self._find(shown, "row"), self._find(shown, "a")
        point = a.rect().center()

        QTest.mouseMove(a, point)
        turns = ((0, 240, 1), (-120, 0, 2))
        for dx, dy, timestamp in turns:
            local = QPointF(point)
            turn = QWheelEvent(
                local, QPointF(a.mapToGlobal(point)), QPoint(), QPoint(dx, dy),
                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
            )
            turn.setTimestamp(timestamp)
            QApplication.sendEvent(a, turn)
        QApplication.sendEvent(row, QEvent(QEvent.Type.Leave))
        QTest.qWait(10)

        in_row = a.mapTo(row, point)
        on_screen = a.mapToGlobal(point)
        assert [report for report in reports if report["name"] == "node.pointer_hovered"][-1] == {
            "name": "node.pointer_hovered", "node": "row", "x": in_row.x(), "y": in_row.y(),
            "screen_x": on_screen.x(), "screen_y": on_screen.y(),
        }
        assert [report for report in reports if report["name"] != "node.pointer_hovered"] == [
            {"name": "node.wheel", "node": "row", "dx": 0, "dy": 2},
            {"name": "node.wheel", "node": "row", "dx": -1, "dy": 0},
            {"name": "node.pointer_left", "node": "row"},
        ]

    def test_a_reporting_node_also_reports_over_a_child_widget_added_after_it_was_built(self, request: pytest.FixtureRequest) -> None:
        turns: list[object] = []
        window = {"id": "pad", "title": "Pad", "content": {"kind": "box", "id": "row", "reports_wheel": True, "children": [_button("a")]}}
        profile = start_test_profile(
            self.engine,
            {"active_profile": "p", "profiles": {"p": {"windows": [window], "on": {"node.wheel": lambda ctx, event: turns.append(event["node"]) or []}}}},
        )
        shown = self._window(request, profile)
        row = self._find(shown, "row")
        later = QWidget()
        row.layout().addWidget(later)  # type: ignore[union-attr]
        later.show()
        QTest.qWait(10)

        point = QPointF(later.rect().center())
        turn = QWheelEvent(
            point, QPointF(later.mapToGlobal(point)), QPoint(), QPoint(0, 120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
        )
        QApplication.sendEvent(later, turn)
        QTest.qWait(10)

        assert turns == ["row"]

    def test_a_node_reporting_its_geometry_records_its_place_in_state(self, request: pytest.FixtureRequest) -> None:
        profile = self._profile(
            {
                "kind": "box",
                "id": "row",
                "direction": "horizontal",
                "children": [_button("a"), _button("b", report_geometry=True)],
            }
        )
        shown = self._window(request, profile)
        shown.resize(240, 60)
        QTest.qWait(10)
        self.engine.dispatcher.process_pending()
        b = self._find(shown, "b")
        content = shown.centralWidget()  # type: ignore[attr-defined]
        corner = b.mapTo(content, QPoint(0, 0))

        state = self.engine.profile.state
        assert state.get(("nodes", "b", "position")) == {"x": corner.x(), "y": corner.y()}
        assert state.get(("nodes", "b", "size")) == {"width": b.width(), "height": b.height()}
        assert state.get(("nodes", "a", "position")) is None

    def test_button_labels_show_ampersands_as_written(self, request: pytest.FixtureRequest, subtests: pytest.Subtests) -> None:
        profile = self._profile(
            {"kind": "box", "id": "row", "children": [_button("and", label="&"), _button("save", label="S&ave")]}
        )
        window = self._window(request, profile)

        for node_id in ("and", "save"):
            with subtests.test(node_id):
                key = self._find(window, node_id)
                assert isinstance(key, Button)
                assert QKeySequence.mnemonic(key.text()).isEmpty()

    def test_a_spacer_keeps_its_minimum_size_and_lets_clicks_through(self, request: pytest.FixtureRequest) -> None:
        profile = self._profile(
            {"kind": "box", "id": "row", "direction": "horizontal", "children": [
                {"kind": "spacer", "id": "gap", "min_width": 30, "min_height": 10},
            ]}
        )
        gap = self._find(self._window(request, profile), "gap")

        assert (gap.minimumWidth(), gap.minimumHeight()) == (30, 10)
        assert gap.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def test_built_nodes_never_become_windows_of_their_own(self, request: pytest.FixtureRequest) -> None:
        profile = self._profile(
            {"kind": "box", "id": "row", "children": [_button("shown"), _button("hidden", visible=False)]}
        )
        shown_as_windows: list[str] = []

        class ShowWatcher(QObject):
            def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
                if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
                    shown_as_windows.append(str(watched.property("componentId")))
                return False

        watcher = ShowWatcher()
        qt_app().installEventFilter(watcher)
        try:
            row, _unbinds = self.engine.node_builder.build_tree(profile.window("pad").content)
        finally:
            qt_app().removeEventFilter(watcher)
        request.addfinalizer(row.deleteLater)

        assert shown_as_windows == []
        row.show()
        assert self._find(row, "shown").isVisible()
        assert not self._find(row, "hidden").isVisible()

    def test_a_binding_result_of_the_wrong_type_is_reported_not_converted(self, request: pytest.FixtureRequest) -> None:
        failures: list[DataMap] = []
        self.engine.dispatcher.add_raw_event_handler(CALLBACK_FAILED, lambda event: failures.append(event) or [])
        profile = self._profile(
            {"kind": "box", "id": "row", "children": [_button("a", enabled=lambda s: s.mode == "on" or s.mode)]},
            state={"mode": axidev_osk.var("string", "on")},
        )
        key = self._find(self._window(request, profile), "a")

        self.engine.dispatcher.dispatch(state_set("mode", "no"))

        assert key.isEnabled()
        assert [failure["source"] for failure in failures] == ["node:a"]
        assert "enabled must be a boolean" in str(failures[0]["message"])

    def test_a_kind_added_later_gets_its_events_and_collisions_are_rejected(self) -> None:
        nodes = self.engine.nodes
        nodes.register(NodeKind(name="dial", build=lambda node, builder: QWidget(), apply=lambda *args: None, decode_options=lambda reader: None, callbacks={"on_turn": "dial.turned"}))
        assert self.engine.dispatcher.has_event("dial.turned")

        clash = NodeKind(name="clash", build=lambda node, builder: QWidget(), apply=lambda *args: None, decode_options=lambda reader: None, callbacks={"on_x": "app.activated"})
        with pytest.raises(ValueError, match="already registered elsewhere: app.activated"):
            nodes.register(clash)
        assert "clash" not in nodes

    def test_press_and_release_run_node_callbacks_with_the_node_event(self, request: pytest.FixtureRequest) -> None:
        def on_press(ctx: CallbackContext, event: DataMap) -> list[object]:
            self.pressed.append(event)
            return [{"action": "state.set", "arguments": {"path": "count", "value": ctx.state.count + 1}}]

        profile = self._profile(
            {
                "kind": "box",
                "id": "root",
                "direction": "horizontal",
                "children": [
                    _button("cow", label=lambda s: f"Moo {s.count}", on_press=on_press),
                    _button("quiet"),
                ],
            },
            state={"count": axidev_osk.var("integer", 0)},
        )
        window = self._window(request, profile)
        cow = self._find(window, "cow")

        QTest.mouseClick(cow, Qt.MouseButton.LeftButton)
        QTest.mouseClick(cow, Qt.MouseButton.RightButton)
        QTest.mouseClick(cow, Qt.MouseButton.BackButton)
        QTest.mouseClick(cow, Qt.MouseButton.ForwardButton)
        QTest.mouseClick(self._find(window, "quiet"), Qt.MouseButton.LeftButton)
        self.engine.dispatcher.process_pending()

        assert self.pressed == [{"node": "cow", "button": name} for name in ("left", "right", "back", "forward")]
        assert cow.text() == "Moo 4"  # type: ignore[attr-defined]

    def _scroll_window(self, request: pytest.FixtureRequest, scroll: dict[str, object], on: dict[str, object] | None = None) -> tuple[QWidget, QScrollArea]:
        window = {"id": "pad", "title": "Pad", "content": {"kind": "box", "id": "root", "children": [scroll]}}
        profile = start_test_profile(
            self.engine, {"active_profile": "p", "profiles": {"p": {"windows": [window], "on": on or {}}}}
        )
        shown = self._window(request, profile)
        QTest.qWait(10)
        area = self._find(shown, str(scroll["id"]))
        assert isinstance(area, QScrollArea)
        return shown, area

    def _turn_wheel_down(self, area: QScrollArea) -> None:
        # Qt passes a turn a button ignores on to its parents only for real input, so the test turns it over the viewport.
        widget = area.viewport()
        point = QPointF(widget.rect().center())
        turn = QWheelEvent(
            point, QPointF(widget.mapToGlobal(point)), QPoint(), QPoint(0, -120),
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
        )
        QApplication.sendEvent(widget, turn)
        QTest.qWait(10)

    def test_a_scroll_stops_growing_at_its_maximum_and_scrolls_with_the_wheel(self, request: pytest.FixtureRequest) -> None:
        items = [_button(f"item{index}", label=f"Item {index}") for index in range(20)]
        _shown, area = self._scroll_window(request, {"kind": "scroll", "id": "list", "max_height": 120, "children": items})

        assert area.height() == 120
        self._turn_wheel_down(area)

        assert area.verticalScrollBar().value() > 0

    def test_a_scroll_shorter_than_its_maximum_shows_every_child_without_scrolling(self, request: pytest.FixtureRequest) -> None:
        items = [_button(f"item{index}", label=f"Item {index}") for index in range(2)]
        _shown, area = self._scroll_window(request, {"kind": "scroll", "id": "list", "max_height": 400, "children": items})

        content = area.widget()
        assert content is not None
        assert area.height() == content.sizeHint().height()
        assert area.verticalScrollBar().maximum() == 0

    def test_a_scroll_with_wheel_scrolling_off_stays_put_and_still_reports_the_turn(self, request: pytest.FixtureRequest) -> None:
        turns: list[DataMap] = []
        items = [_button(f"item{index}", label=f"Item {index}") for index in range(20)]
        _shown, area = self._scroll_window(
            request,
            {"kind": "scroll", "id": "list", "max_height": 120, "wheel_scrolls": False, "reports_wheel": True, "children": items},
            on={"node.wheel": lambda ctx, event: turns.append(dict(event)) or []},
        )

        self._turn_wheel_down(area)

        assert area.verticalScrollBar().value() == 0
        assert [(turn["node"], turn["dy"]) for turn in turns] == [("list", -1.0)]

    def test_labels_stacks_and_style_hooks(self, request: pytest.FixtureRequest) -> None:
        profile = self._profile(
            {
                "kind": "box",
                "id": "root",
                "children": [
                    {"kind": "label", "id": "status", "text": lambda s: s.keyboard.status, "word_wrap": True,
                     "style": {"object_name": "statusLabel", "classes": ["muted"]}},
                    {"kind": "stack", "id": "pages", "current": lambda s: s.page, "children": [
                        {"kind": "label", "id": "one", "text": "One"},
                        {"kind": "label", "id": "two", "text": "Two"},
                    ]},
                ],
            },
            state={"page": axidev_osk.var("string", "one")},
        )
        self.engine.dispatcher.dispatch(keyboard_status_changed(True, "ready", False, ""))
        window = self._window(request, profile)
        status = self._find(window, "status")
        pages = self._find(window, "pages")
        assert isinstance(status, QLabel) and isinstance(pages, QStackedWidget)

        assert (status.text(), status.objectName(), status.property("classes")) == ("ready", "statusLabel", ["muted"])
        assert pages.currentWidget().property("componentId") == "one"
        self.engine.dispatcher.dispatch(state_set("page", "two"))
        assert pages.currentWidget().property("componentId") == "two"

    def test_style_hooks_follow_state(self, request: pytest.FixtureRequest) -> None:
        profile = self._profile(
            {"kind": "label", "id": "status", "text": "Status",
             "style": lambda s: {"classes": ["warning"] if s.alert else [], "properties": {"level": s.level}}},
            state={"alert": axidev_osk.var("boolean", False), "level": axidev_osk.var("integer", 1)},
        )
        status = self._find(self._window(request, profile), "status")

        self.engine.dispatcher.dispatch(state_set("alert", True), state_set("level", 2))

        assert (status.property("classes"), status.property("level")) == (["warning"], 2)

    def test_a_style_property_changing_from_true_to_1_is_applied(self, request: pytest.FixtureRequest) -> None:
        profile = self._profile(
            {"kind": "label", "id": "status", "text": "Status",
             "style": lambda s: {"properties": {"flag": True if s.mode == "a" else 1}}},
            state={"mode": axidev_osk.var("string", "a")},
        )
        status = self._find(self._window(request, profile), "status")

        self.engine.dispatcher.dispatch(state_set("mode", "b"))

        assert type(status.property("flag")) is int

    def test_a_stack_page_that_does_not_exist_is_reported(self, request: pytest.FixtureRequest) -> None:
        failures: list[DataMap] = []
        self.engine.dispatcher.add_raw_event_handler(CALLBACK_FAILED, lambda event: failures.append(event) or [])
        profile = self._profile(
            {"kind": "stack", "id": "pages", "current": lambda s: s.page, "children": [
                {"kind": "label", "id": "one", "text": "One"},
            ]},
            state={"page": axidev_osk.var("string", "one")},
        )
        pages = self._find(self._window(request, profile), "pages")
        assert isinstance(pages, QStackedWidget)

        self.engine.dispatcher.dispatch(state_set("page", "nope"))

        assert (
            [failure["message"] for failure in failures]
            == ["config.profiles.p.windows[0].content.current names 'nope', which is not a page of this stack"]
        )
        assert pages.currentWidget().property("componentId") == "one"

    def test_a_stack_whose_current_names_no_page_fails_at_load(self) -> None:
        with pytest.raises(ConfigError, match=r"content\.current names 'nope', which is not a page of this stack"):
            self._profile(
                {"kind": "stack", "id": "pages", "current": "nope", "children": [{"kind": "label", "id": "one", "text": "One"}]}
            )

    def test_stack_pages_cannot_set_visible(self, subtests: pytest.Subtests) -> None:
        for visible in (True, lambda s: s.show):
            with subtests.test(visible=visible), pytest.raises(
                ConfigError, match=r"children\[1\]\.visible cannot be set on a stack page"
            ):
                self._profile(
                    {"kind": "stack", "id": "pages", "current": "one", "children": [
                        {"kind": "label", "id": "one", "text": "One"},
                        {"kind": "label", "id": "two", "text": "Two", "visible": visible},
                    ]}
                )

    def test_styles_cannot_set_the_properties_the_engine_sets(self, subtests: pytest.Subtests) -> None:
        cases = {
            "componentId": {"kind": "label", "id": "a"},
            "classes": _button("a"),
        }
        for name, node in cases.items():
            content = {**node, "style": {"properties": {name: "x"}}}
            with subtests.test(name), pytest.raises(ConfigError, match=f"cannot set engine properties: {name}"):
                self._profile(content)

    def test_placement_fields_are_checked_where_the_parent_reads_them(self, subtests: pytest.Subtests) -> None:
        cell = {"row": 0, "column": 0}
        cases = {
            r"children\[0\]\.cell is required": {"kind": "grid", "id": "keys", "children": [_button("a")]},
            r"children\[0\] has unknown keys: cell": {"kind": "box", "id": "row", "children": [_button("a", cell=cell)]},
            r"children\[0\] has unknown keys: stretch": {
                "kind": "grid",
                "id": "keys",
                "children": [_button("a", cell=cell, stretch=1)],
            },
            r"content has unknown keys: direction": {"kind": "grid", "id": "keys", "direction": "vertical"},
        }
        for message, content in cases.items():
            with subtests.test(message), pytest.raises(ConfigError, match=message):
                self._profile(content)

    def test_canvas_children_take_the_shape_their_binding_gives_and_follow_it(self, request: pytest.FixtureRequest) -> None:
        def triangle(state: object) -> list[list[int]]:
            left = 100 if state.moved else 0  # type: ignore[attr-defined]
            return [[left, 0], [left + 100, 0], [left, 100]]

        profile = self._profile(
            {
                "kind": "canvas",
                "id": "board",
                "min_width": 300,
                "min_height": 200,
                "children": [
                    _button("corner", shape=triangle),
                    _button("square", shape=[[0, 150], [50, 150], [50, 200], [0, 200]]),
                ],
            },
            state={"moved": {"var": "boolean", "default": False}},
        )
        window = self._window(request, profile)
        board = self._find(window, "board")

        def hit(x: int, y: int) -> object:
            found = board.childAt(QPoint(x, y))
            return found.property("componentId") if found else None

        assert hit(20, 20) == "corner"
        # Inside the triangle's bounding box but past its long side.
        assert hit(80, 80) is None
        assert hit(25, 175) == "square"

        self.engine.dispatcher.dispatch(state_set("moved", True))
        assert hit(20, 20) is None
        assert hit(120, 20) == "corner"

    def test_a_kind_with_live_child_placement_must_also_place_its_children(self) -> None:
        with pytest.raises(ValueError, match="must set both decode_live_placement and place_child"):
            NodeKind(
                name="half",
                build=lambda node, builder: QWidget(),
                apply=lambda *args: None,
                decode_options=lambda reader: None,
                has_children=True,
                decode_live_placement=lambda reader: None,
            )

    def test_a_canvas_child_with_an_anchor_centers_its_box_on_it(self, request: pytest.FixtureRequest) -> None:
        profile = self._profile(
            {
                "kind": "canvas",
                "id": "board",
                "min_width": 300,
                "min_height": 200,
                "children": [_button("wedge", shape=[[100, 0], [200, 0], [100, 100]], anchor=[120, 30])],
            }
        )
        window = self._window(request, profile)

        box = self._find(window, "wedge").geometry()
        assert (box.x() + box.width() / 2, box.y() + box.height() / 2) == (120, 30)
        assert box.contains(100, 0) and box.contains(199, 0) and box.contains(100, 99)

    def test_shape_is_required_under_a_canvas_and_unknown_anywhere_else(self, subtests: pytest.Subtests) -> None:
        square = [[0, 0], [10, 0], [10, 10], [0, 10]]
        cases = {
            r"children\[0\] has unknown keys: shape": {
                "kind": "box",
                "id": "row",
                "children": [_button("a", shape=square)],
            },
            r"children\[0\] has unknown keys: anchor": {
                "kind": "box",
                "id": "row",
                "children": [_button("a", anchor=[0, 0])],
            },
            r"children\[0\]\.shape is required": {"kind": "canvas", "id": "board", "children": [_button("a")]},
            r"children\[0\]\.shape must be a list of at least three \[x, y\] corners": {
                "kind": "canvas",
                "id": "board",
                "children": [_button("a", shape=[[0, 0], [10, 0]])],
            },
        }
        for message, content in cases.items():
            with subtests.test(message), pytest.raises(ConfigError, match=message):
                self._profile(content)

    def test_a_node_reporting_its_geometry_follows_a_resize(self, request: pytest.FixtureRequest) -> None:
        profile = self._profile({"kind": "canvas", "id": "board", "report_geometry": True, "children": []})
        window = self._window(request, profile)
        window.resize(320, 240)
        qt_app().processEvents()

        board = self._find(window, "board")
        assert self.engine.profile.state.get(("nodes", "board", "size")) == {"width": board.width(), "height": board.height()}
