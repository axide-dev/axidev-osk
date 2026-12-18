"""Built-in node kinds: button, label, spacer, grid, box, scroll, stack, and canvas.

Every value a kind reads from its options may be a binding. Fixed fields (a
box's direction, a grid child's cell, a box child's stretch) are read
separately and never change while the widget lives. A canvas child's place,
its ``shape`` and ``anchor``, is a value like any other, so it may follow state.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QBoxLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..components.button.widget import Button
from ..components.canvas import Canvas
from ..components.scroll.widget import SCROLLBAR_CHOICES, ScrollArea
from ..config.profile import NodeConfig
from ..config.reader import ConfigError, ConfigReader
from ..messages import DataMap, as_list
from ..runtime.decoding import non_empty_string_value, require_keys
from ..runtime.event_fields import profile_node, samples
from ..runtime.names import MOUSE_BUTTON_NAMES, OTHER_BUTTON
from ..widget_properties import COMPONENT_ID, LOCATOR_COLOR
from .registry import NodeBuilder, NodeKind, NodeKindRegistry

BUTTON_PRESSED = "button.pressed"
BUTTON_RELEASED = "button.released"
BUTTON_ENTERED = "button.entered"
BUTTON_LEFT = "button.left"


@dataclass(frozen=True, slots=True)
class ButtonPressArguments:
    """A press or release, with the mouse button behind it (``left``, ``right``, ``middle``, ...)."""

    node: str = profile_node()
    button: str = samples(*MOUSE_BUTTON_NAMES, OTHER_BUTTON)


def decode_button_press(arguments: DataMap) -> ButtonPressArguments:
    require_keys(arguments, ("node", "button"))
    return ButtonPressArguments(
        node=non_empty_string_value(arguments, "node"),
        button=non_empty_string_value(arguments, "button"),
    )


_QT_MAX_SIZE = 16_777_215
_ALIGNMENTS = {
    "left": Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
    "center": Qt.AlignmentFlag.AlignCenter,
    "right": Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
    "top_left": Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
}


@dataclass(frozen=True, slots=True)
class SizeOptions:
    """Pixel size limits; a maximum of 0 means unlimited."""

    min_width: int = 0
    min_height: int = 0
    max_width: int = 0
    max_height: int = 0

    def apply(self, widget: QWidget) -> None:
        widget.setMinimumSize(self.min_width, self.min_height)
        widget.setMaximumSize(self.max_width or _QT_MAX_SIZE, self.max_height or _QT_MAX_SIZE)


@dataclass(frozen=True, slots=True)
class ButtonOptions:
    label: str | tuple[str, ...] = ""
    """One label, or several parts the button spreads over its shape."""
    enabled: bool = True
    visible: bool = True
    size: SizeOptions = SizeOptions()
    locator_color: str | None = None
    """The color a ``pointer_locator`` glows over the button; without one it glows the gap color."""
    outline_color: str | None = None
    """The border color of a shaped button; without one it is sampled from the button's style."""
    label_min_px: int = 1
    """The smallest pixel size the label shrinks to when it does not fit; below it the label is cut."""


@dataclass(frozen=True, slots=True)
class LabelOptions:
    text: str = ""
    visible: bool = True
    word_wrap: bool = False
    align: str = "left"
    size: SizeOptions = SizeOptions()


@dataclass(frozen=True, slots=True)
class SpacerOptions:
    visible: bool = True
    size: SizeOptions = SizeOptions()


@dataclass(frozen=True, slots=True)
class LayoutOptions:
    """Values of a grid or box: spacing, margins, and whether it shows."""

    spacing: int = 0
    margins: tuple[int, int, int, int] = (0, 0, 0, 0)
    visible: bool = True


@dataclass(frozen=True, slots=True)
class GridOptions(LayoutOptions):
    """Values of a grid: its layout values and how its rows and columns share spare space.

    ``row_stretch`` and ``column_stretch`` give each row or column its share
    by index. A row or column past the end of its list takes a share of 1
    when a child sits in it and none when it is empty.
    """

    row_stretch: tuple[int, ...] = ()
    column_stretch: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class ScrollOptions(LayoutOptions):
    """Values of a scroll: its layout values, its size limits, and how it scrolls.

    ``wheel_scrolls`` lets the mouse wheel scroll it; ``scrollbar`` shows the
    scrollbar ``as_needed``, ``always``, or ``never``.
    """

    size: SizeOptions = SizeOptions()
    wheel_scrolls: bool = True
    scrollbar: str = "as_needed"


@dataclass(frozen=True, slots=True)
class StackOptions:
    current: str | None = None
    visible: bool = True


@dataclass(frozen=True, slots=True)
class CanvasOptions:
    visible: bool = True
    size: SizeOptions = SizeOptions()


@dataclass(frozen=True, slots=True)
class CanvasPlacement:
    """Where a canvas child sits: its ``shape`` corners and the optional ``anchor`` its box centers on, in pixels."""

    shape: tuple[tuple[float, float], ...]
    anchor: tuple[float, float] | None = None


@dataclass(frozen=True, slots=True)
class BoxStructure:
    direction: str = "vertical"


@dataclass(frozen=True, slots=True)
class GridCell:
    """Where a grid child sits, read from its ``cell`` field."""

    row: int
    column: int
    row_span: int = 1
    column_span: int = 1


@dataclass(frozen=True, slots=True)
class BoxPlacement:
    """How much spare space a box child takes, read from its ``stretch`` field."""

    stretch: int = 0


def register_builtin_nodes(registry: NodeKindRegistry) -> None:
    registry.register(
        NodeKind(
            name="button",
            build=_build_button,
            apply=_apply_button,
            decode_options=_decode_button,
            callbacks={
                "on_press": BUTTON_PRESSED,
                "on_release": BUTTON_RELEASED,
                "on_enter": BUTTON_ENTERED,
                "on_leave": BUTTON_LEFT,
            },
            event_decoders={BUTTON_PRESSED: decode_button_press, BUTTON_RELEASED: decode_button_press},
        )
    )
    registry.register(NodeKind(name="label", build=_build_label, apply=_apply_label, decode_options=_decode_label))
    registry.register(NodeKind(name="spacer", build=_build_spacer, apply=_apply_spacer, decode_options=_decode_spacer))
    registry.register(
        NodeKind(
            name="grid",
            build=_build_grid,
            apply=_apply_grid,
            decode_options=_decode_grid,
            has_children=True,
            decode_child_placement=_decode_grid_cell,
        )
    )
    registry.register(
        NodeKind(
            name="box",
            build=_build_box,
            apply=_apply_layout,
            decode_options=_decode_layout,
            has_children=True,
            decode_structure=_decode_box_structure,
            decode_child_placement=_decode_box_placement,
        )
    )
    registry.register(
        NodeKind(
            name="scroll",
            build=_build_scroll,
            apply=_apply_scroll,
            decode_options=_decode_scroll,
            has_children=True,
            decode_structure=_decode_box_structure,
            decode_child_placement=_decode_box_placement,
        )
    )
    registry.register(
        NodeKind(
            name="stack",
            build=_build_stack,
            apply=_apply_stack,
            decode_options=_decode_stack,
            has_children=True,
            decode_child_placement=_decode_stack_page,
            check_options=_check_stack,
        )
    )
    registry.register(
        NodeKind(
            name="canvas",
            build=_build_canvas,
            apply=_apply_canvas,
            decode_options=_decode_canvas,
            has_children=True,
            decode_live_placement=_decode_canvas_placement,
            place_child=_place_on_canvas,
        )
    )


def _decode_size(reader: ConfigReader) -> SizeOptions:
    return SizeOptions(
        min_width=reader.integer("min_width", 0, minimum=0),
        min_height=reader.integer("min_height", 0, minimum=0),
        max_width=reader.integer("max_width", 0, minimum=0),
        max_height=reader.integer("max_height", 0, minimum=0),
    )


def _visible(reader: ConfigReader) -> bool:
    return reader.boolean("visible", True)


def _decode_button(reader: ConfigReader) -> ButtonOptions:
    label = reader.raw("label", "")
    parts = as_list(label)
    if parts is not None and all(isinstance(part, str) for part in parts):
        label = tuple(str(part) for part in parts)
    elif not isinstance(label, str):
        raise ConfigError(f"{reader.field_path('label')} must be a string or a list of strings")
    return ButtonOptions(
        label=label,
        enabled=reader.boolean("enabled", True),
        visible=_visible(reader),
        size=_decode_size(reader),
        locator_color=reader.optional_color("locator_color"),
        outline_color=reader.optional_color("outline_color"),
        label_min_px=reader.integer("label_min_px", 1, minimum=1),
    )


def _decode_label(reader: ConfigReader) -> LabelOptions:
    return LabelOptions(
        text=reader.optional_string("text") or "",
        visible=_visible(reader),
        word_wrap=reader.boolean("word_wrap", False),
        align=reader.choice("align", frozenset(_ALIGNMENTS), "left"),
        size=_decode_size(reader),
    )


def _decode_spacer(reader: ConfigReader) -> SpacerOptions:
    return SpacerOptions(visible=_visible(reader), size=_decode_size(reader))


def _decode_layout(reader: ConfigReader) -> LayoutOptions:
    left, top, right, bottom = reader.integer_list("margins", (0, 0, 0, 0), shape="[left, top, right, bottom] in pixels")
    return LayoutOptions(
        spacing=reader.integer("spacing", 0, minimum=0),
        margins=(left, top, right, bottom),
        visible=_visible(reader),
    )


def _decode_grid(reader: ConfigReader) -> GridOptions:
    layout = _decode_layout(reader)
    shape = "a list of non-negative integers, one per index"
    return GridOptions(
        spacing=layout.spacing,
        margins=layout.margins,
        visible=layout.visible,
        row_stretch=reader.integer_list("row_stretch", (), shape=shape, any_length=True),
        column_stretch=reader.integer_list("column_stretch", (), shape=shape, any_length=True),
    )


def _decode_scroll(reader: ConfigReader) -> ScrollOptions:
    layout = _decode_layout(reader)
    return ScrollOptions(
        spacing=layout.spacing,
        margins=layout.margins,
        visible=layout.visible,
        size=_decode_size(reader),
        wheel_scrolls=reader.boolean("wheel_scrolls", True),
        scrollbar=reader.choice("scrollbar", SCROLLBAR_CHOICES, "as_needed"),
    )


def _decode_stack(reader: ConfigReader) -> StackOptions:
    return StackOptions(current=reader.optional_string("current"), visible=_visible(reader))


def _decode_canvas(reader: ConfigReader) -> CanvasOptions:
    return CanvasOptions(visible=_visible(reader), size=_decode_size(reader))


def _decode_canvas_placement(reader: ConfigReader) -> CanvasPlacement:
    """Read a canvas child's ``shape``, at least three ``[x, y]`` corners, and its optional ``anchor`` point."""

    shape = reader.raw("shape")
    corners = [_point(corner) for corner in shape] if isinstance(shape, list) else []
    if len(corners) < 3 or None in corners:
        raise ConfigError(f"{reader.field_path('shape')} must be a list of at least three [x, y] corners in pixels")
    anchor = reader.raw("anchor", None)
    point = _point(anchor) if anchor is not None else None
    if anchor is not None and point is None:
        raise ConfigError(f"{reader.field_path('anchor')} must be an [x, y] point in pixels")
    return CanvasPlacement(shape=tuple(corner for corner in corners if corner is not None), anchor=point)


def _point(value: object) -> tuple[float, float] | None:
    if (
        isinstance(value, list)
        and len(value) == 2
        and all(isinstance(axis, (int, float)) and not isinstance(axis, bool) and math.isfinite(axis) for axis in value)
    ):
        return (float(value[0]), float(value[1]))
    return None


def _decode_box_structure(reader: ConfigReader) -> BoxStructure:
    return BoxStructure(direction=reader.choice("direction", frozenset({"vertical", "horizontal"}), "vertical"))


def _decode_grid_cell(reader: ConfigReader) -> GridCell:
    cell = reader.child("cell")
    return cell.decode(
        lambda fields: GridCell(
            row=fields.integer("row", minimum=0),
            column=fields.integer("column", minimum=0),
            row_span=fields.integer("row_span", 1, minimum=1),
            column_span=fields.integer("column_span", 1, minimum=1),
        )
    )


def _decode_box_placement(reader: ConfigReader) -> BoxPlacement:
    return BoxPlacement(stretch=reader.integer("stretch", 0, minimum=0))


def _check_stack(reader: ConfigReader, options: object, children: tuple[str, ...]) -> None:
    assert isinstance(options, StackOptions)
    if options.current is not None and options.current not in children:
        raise ConfigError(f"{reader.field_path('current')} names {options.current!r}, which is not a page of this stack")


def _decode_stack_page(reader: ConfigReader) -> None:
    """A stack shows its ``current`` page, so its pages cannot set ``visible``."""

    if reader.has("visible"):
        raise ConfigError(f"{reader.field_path('visible')} cannot be set on a stack page; the stack's current chooses the page")


def _apply_visible(widget: QWidget, visible: bool) -> None:
    if not visible:
        widget.hide()
    elif widget.parentWidget() is not None:
        widget.show()
    # A widget without a parent yet must not be shown: it would become its
    # own window. Qt shows it with its parent once it is placed.


def _build_button(node: NodeConfig, builder: NodeBuilder) -> QWidget:
    button = Button()
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    button.pressed.connect(lambda: builder.emit(BUTTON_PRESSED, node.id, button=button.pressed_with))
    button.released.connect(lambda: builder.emit(BUTTON_RELEASED, node.id, button=button.pressed_with))
    button.entered.connect(lambda: builder.emit(BUTTON_ENTERED, node.id))
    button.left.connect(lambda: builder.emit(BUTTON_LEFT, node.id))
    return button


def _apply_button(widget: QWidget, options: object, previous: object | None) -> None:
    assert isinstance(widget, Button) and isinstance(options, ButtonOptions)
    old = previous if isinstance(previous, ButtonOptions) else None
    if old is None or options.size != old.size:
        options.size.apply(widget)
    if old is None or options.label != old.label:
        if isinstance(options.label, tuple):
            widget.set_parts(options.label)
        else:
            widget.set_parts(None)
            # Qt reads a single "&" as a shortcut marker; doubling it shows the label as written.
            widget.setText(options.label.replace("&", "&&"))
    if old is None or options.label_min_px != old.label_min_px:
        widget.set_label_min_px(options.label_min_px)
    if old is None or options.enabled != old.enabled:
        widget.setEnabled(options.enabled)
    if old is None or options.visible != old.visible:
        _apply_visible(widget, options.visible)
    if old is None or options.locator_color != old.locator_color:
        widget.setProperty(LOCATOR_COLOR, options.locator_color)
    if old is None or options.outline_color != old.outline_color:
        widget.set_outline_color(options.outline_color)


def _build_label(node: NodeConfig, builder: NodeBuilder) -> QWidget:
    del node, builder
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _apply_label(widget: QWidget, options: object, previous: object | None) -> None:
    assert isinstance(widget, QLabel) and isinstance(options, LabelOptions)
    old = previous if isinstance(previous, LabelOptions) else None
    if old is None or options.word_wrap != old.word_wrap:
        widget.setWordWrap(options.word_wrap)
        # A wrapped label must keep the height its lines need at its width.
        vertical = QSizePolicy.Policy.Minimum if options.word_wrap else QSizePolicy.Policy.Preferred
        horizontal = QSizePolicy.Policy.Expanding if options.word_wrap else QSizePolicy.Policy.Preferred
        widget.setSizePolicy(horizontal, vertical)
    if old is None or options.align != old.align:
        widget.setAlignment(_ALIGNMENTS[options.align])
    if old is None or options.size != old.size:
        options.size.apply(widget)
    if old is None or options.text != old.text:
        widget.setText(options.text)
    if old is None or options.visible != old.visible:
        _apply_visible(widget, options.visible)


def _build_spacer(node: NodeConfig, builder: NodeBuilder) -> QWidget:
    del node, builder
    spacer = QWidget()
    spacer.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    return spacer


def _apply_spacer(widget: QWidget, options: object, previous: object | None) -> None:
    assert isinstance(options, SpacerOptions)
    old = previous if isinstance(previous, SpacerOptions) else None
    if old is None or options.size != old.size:
        options.size.apply(widget)
    if old is None or options.visible != old.visible:
        _apply_visible(widget, options.visible)


def _build_grid(node: NodeConfig, builder: NodeBuilder) -> QWidget:
    container = QWidget()
    layout = QGridLayout(container)
    for child in node.children:
        cell = child.placement
        assert isinstance(cell, GridCell)
        widget = builder.build(child)
        layout.addWidget(widget, cell.row, cell.column, cell.row_span, cell.column_span)
    return container


def _apply_grid(widget: QWidget, options: object, previous: object | None) -> None:
    assert isinstance(options, GridOptions)
    _apply_layout(widget, options, previous)
    old = previous if isinstance(previous, GridOptions) else None
    layout = widget.layout()
    assert isinstance(layout, QGridLayout)
    if old is None or options.row_stretch != old.row_stretch:
        for row in range(layout.rowCount()):
            used = any(layout.itemAtPosition(row, column) is not None for column in range(layout.columnCount()))
            layout.setRowStretch(row, _stretch(options.row_stretch, row, used))
    if old is None or options.column_stretch != old.column_stretch:
        for column in range(layout.columnCount()):
            used = any(layout.itemAtPosition(row, column) is not None for row in range(layout.rowCount()))
            layout.setColumnStretch(column, _stretch(options.column_stretch, column, used))


def _stretch(stretches: tuple[int, ...], index: int, used: bool) -> int:
    if index < len(stretches):
        return stretches[index]
    return 1 if used else 0


def _build_box(node: NodeConfig, builder: NodeBuilder) -> QWidget:
    structure = node.structure
    assert isinstance(structure, BoxStructure)
    container = QWidget()
    layout: QBoxLayout = QVBoxLayout(container) if structure.direction == "vertical" else QHBoxLayout(container)
    for child in node.children:
        placement = child.placement
        assert isinstance(placement, BoxPlacement)
        layout.addWidget(builder.build(child), placement.stretch)
    return container


def _build_scroll(node: NodeConfig, builder: NodeBuilder) -> QWidget:
    """A box whose children scroll along its direction once they outgrow its maximum size."""

    structure = node.structure
    assert isinstance(structure, BoxStructure)
    return ScrollArea(_build_box(node, builder), structure.direction)


def _apply_scroll(widget: QWidget, options: object, previous: object | None) -> None:
    assert isinstance(widget, ScrollArea) and isinstance(options, ScrollOptions)
    old = previous if isinstance(previous, ScrollOptions) else None
    content = widget.widget()
    assert content is not None
    # Spacing and margins belong to the box inside; visibility to the area itself.
    _apply_layout(
        content,
        LayoutOptions(spacing=options.spacing, margins=options.margins),
        LayoutOptions(spacing=old.spacing, margins=old.margins) if old is not None else None,
    )
    if old is None or options.size != old.size:
        options.size.apply(widget)
        widget.updateGeometry()
    if old is None or options.wheel_scrolls != old.wheel_scrolls:
        widget.set_wheel_scrolls(options.wheel_scrolls)
    if old is None or options.scrollbar != old.scrollbar:
        widget.set_scrollbar(options.scrollbar)
    if old is None or options.visible != old.visible:
        _apply_visible(widget, options.visible)


def _apply_layout(widget: QWidget, options: object, previous: object | None) -> None:
    assert isinstance(options, LayoutOptions)
    old = previous if isinstance(previous, LayoutOptions) else None
    layout = widget.layout()
    assert isinstance(layout, QLayout)
    if old is None or options.margins != old.margins:
        layout.setContentsMargins(*options.margins)
    if old is None or options.spacing != old.spacing:
        if isinstance(layout, QGridLayout):
            layout.setHorizontalSpacing(options.spacing)
            layout.setVerticalSpacing(options.spacing)
        else:
            layout.setSpacing(options.spacing)
    if old is None or options.visible != old.visible:
        _apply_visible(widget, options.visible)


def _build_stack(node: NodeConfig, builder: NodeBuilder) -> QWidget:
    stack = QStackedWidget()
    for child in node.children:
        stack.addWidget(builder.build(child))
    return stack


def _apply_stack(widget: QWidget, options: object, previous: object | None) -> None:
    assert isinstance(widget, QStackedWidget) and isinstance(options, StackOptions)
    old = previous if isinstance(previous, StackOptions) else None
    if options.current is not None and (old is None or options.current != old.current):
        for index in range(widget.count()):
            page = widget.widget(index)
            # The decoder checked that ``current`` names a page.
            if page is not None and page.property(COMPONENT_ID) == options.current:
                widget.setCurrentWidget(page)
                break
    if old is None or options.visible != old.visible:
        _apply_visible(widget, options.visible)


def _build_canvas(node: NodeConfig, builder: NodeBuilder) -> QWidget:
    canvas = Canvas()
    for child in node.children:
        builder.build(child, into=canvas)
    return canvas


def _place_on_canvas(parent: QWidget, child: QWidget, placement: object) -> None:
    assert isinstance(parent, Canvas) and isinstance(placement, CanvasPlacement)
    parent.place(child, placement.shape, placement.anchor)


def _apply_canvas(widget: QWidget, options: object, previous: object | None) -> None:
    assert isinstance(widget, Canvas) and isinstance(options, CanvasOptions)
    old = previous if isinstance(previous, CanvasOptions) else None
    if old is None or options.size != old.size:
        options.size.apply(widget)
    if old is None or options.visible != old.visible:
        _apply_visible(widget, options.visible)
