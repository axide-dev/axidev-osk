--- Themes built only from `axidev_osk` primitives: a name, colors by what they color, and optional drawing.
--
-- A theme is a plain table that `theme` builds and checks, so a config keeps
-- its themes in a list and may take each from its own file, for example:
--
--     themes.theme("Forest", {
--         window = "#10201a", button = "#1c3328", text = "#e8f5ee", accent = "#4fd18b",
--     })
--
-- `system` is a theme in the system's colors, and `native` one whose keys an
-- installed Qt style draws. `chosen` gives the theme a state value names, and
-- `look`, `pointer_locator`, and `hot_corners` turn it into the fields a
-- profile passes to the engine.
--
-- Where a helper takes `themes`, it is a list of themes, or a binding giving
-- one, for themes that depend on the machine.

local axidev_osk = require("axidev_osk")
local styles = require("axidev_osk.std.styles")
local tables = require("axidev_osk.std.tables")

local M = {}

--- The colors every theme gives: the window, the keys, what is written on both, and what is pressed or chosen.
M.REQUIRED_COLORS = { "window", "button", "text", "accent" }

--- The red, green, and blue of a `#rrggbb` color, from 0 to 255.
local function channels(color)
	return { tonumber(color:sub(2, 3), 16), tonumber(color:sub(4, 5), 16), tonumber(color:sub(6, 7), 16) }
end

--- `color` moved by `amount`, from 0 to 1, toward `other`.
local function mix(color, other, amount)
	local from, to = channels(color), channels(other)
	local mixed = tables.map(from, function(channel, index)
		return ("%02x"):format(tables.round(channel + (to[index] - channel) * amount))
	end)
	return "#" .. table.concat(mixed)
end

--- The colors a theme may leave out, each with how it is made from those before it.
--
-- `raised` is the lighter end of a shaded surface, `border` goes around keys
-- and `edge` around windows, `muted` is secondary text, `veil` lightens what
-- is under it, and `gap` glows between keys near the pointer.
M.DERIVED_COLORS = {
	{
		"raised",
		function(c)
			return mix(c.window, c.button, 0.5)
		end,
	},
	{
		"hover",
		function(c)
			return mix(c.button, c.accent, 0.15)
		end,
	},
	{
		"pressed",
		function(c)
			return mix(c.button, c.accent, 0.55)
		end,
	},
	{
		"latched",
		function(c)
			return mix(c.button, c.accent, 0.35)
		end,
	},
	{
		"disabled",
		function(c)
			return c.window
		end,
	},
	{
		"border",
		function(c)
			return mix(c.window, c.text, 0.25)
		end,
	},
	{
		"edge",
		function(c)
			return mix(c.window, c.text, 0.15)
		end,
	},
	{
		"muted",
		function(c)
			return mix(c.text, c.window, 0.25)
		end,
	},
	{
		"title_hover",
		function(c)
			return mix(c.window, c.text, 0.08)
		end,
	},
	{
		"veil",
		function(c)
			return c.text
		end,
	},
	{
		"gap",
		function(c)
			return c.edge
		end,
	},
}

--- The style that gives a `controls.strip` its place in these themes.
M.STRIP_STYLE = { object_name = "settingsStrip" }

local FRAME = [[

QMainWindow {
    background: transparent;
}
QWidget {
    color: ${text};
    font-size: 14px;
}
QWidget#rootSurface {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 ${window},
        stop: 0.74 ${window},
        stop: 1 ${raised}
    );
    border: 1px solid ${edge};
    border-radius: 14px;
}
QFrame#layerShellTitleBar {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 ${raised},
        stop: 0.8 ${raised},
        stop: 1 rgba(${accent_rgb}, 32)
    );
    border: 1px solid ${edge};
    border-radius: 10px;
    padding: 8px 8px 8px 10px;
    qproperty-spacing: 8;
}
QFrame#layerShellTitleBar:hover {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 ${title_hover},
        stop: 0.76 ${title_hover},
        stop: 1 rgba(${accent_rgb}, 48)
    );
}
QLabel#layerShellTitleLabel {
    color: ${text};
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
}
QPushButton#layerShellCloseButton {
    background-color: ${button};
    border: 1px solid ${border};
    border-radius: 10px;
    padding: 0px;
    font-size: 13px;
    font-weight: 700;
    min-width: 28px;
    max-width: 28px;
}
QPushButton#layerShellCloseButton:hover {
    background-color: rgba(${accent_rgb}, 32);
    border-color: rgba(${accent_rgb}, 110);
}
QPushButton#layerShellCloseButton:pressed {
    background-color: ${latched};
    border-color: ${accent};
}
QLabel#statusLabel {
    color: ${muted};
    font-size: 13px;
}
QFrame#layerShellResizeHandle {
    background-color: qlineargradient(
        x1: 0,
        y1: 1,
        x2: 1,
        y2: 0,
        stop: 0 ${raised},
        stop: 0.45 ${raised},
        stop: 1 rgba(${accent_rgb}, 32)
    );
    border: 1px solid ${border};
    border-radius: 8px;
}
QWidget#keyboard {
    background: transparent;
    border: none;
}
]]

local KEYS = [[
QPushButton {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 ${raised},
        stop: 1 ${button}
    );
    border: 1px solid ${border};
    border-radius: 8px;
    padding: 3px 4px;
    text-align: center;
    font-size: 16px;
    font-weight: 600;
    color: ${text};
}
QPushButton:hover {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 ${hover},
        stop: 1 rgba(${accent_rgb}, 32)
    );
    border-color: rgba(${accent_rgb}, 110);
}
QPushButton:pressed {
    background-color: ${pressed};
    border-color: ${accent};
}
QPushButton[interactionState="pressed"],
QPushButton[interactionState="latched_pressed"] {
    background-color: ${pressed};
    border-color: ${accent};
}
QPushButton[latched="true"] {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 ${latched},
        stop: 1 rgba(${accent_rgb}, 32)
    );
    color: ${text};
    border-color: ${accent};
}
QPushButton[latched="true"]:hover {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 ${latched},
        stop: 1 rgba(${accent_rgb}, 48)
    );
}
QPushButton:disabled {
    color: ${muted};
    background-color: ${disabled};
    border-color: ${edge};
}
QWidget[pointerLocatorEnabled="true"] QPushButton {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 rgba(${raised_rgb}, 153),
        stop: 1 rgba(${button_rgb}, 153)
    );
}
QWidget[pointerLocatorEnabled="true"] QPushButton:hover {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 rgba(${hover_rgb}, 153),
        stop: 1 rgba(${latched_rgb}, 153)
    );
}
QWidget[pointerLocatorEnabled="true"] QPushButton:pressed,
QWidget[pointerLocatorEnabled="true"] QPushButton[interactionState="pressed"],
QWidget[pointerLocatorEnabled="true"] QPushButton[interactionState="latched_pressed"] {
    background-color: rgba(${pressed_rgb}, 153);
}
QWidget[pointerLocatorEnabled="true"] QPushButton[latched="true"] {
    background-color: qlineargradient(
        x1: 0,
        y1: 0,
        x2: 1,
        y2: 1,
        stop: 0 rgba(${latched_rgb}, 153),
        stop: 1 rgba(${hover_rgb}, 153)
    );
}
QWidget[pointerLocatorEnabled="true"] QPushButton:disabled {
    background-color: rgba(${disabled_rgb}, 153);
}
]]

-- Padding replaces the wide smallest size a Qt style gives its buttons, and leaves the drawing to the style.
local STYLE_KEYS = [[

QPushButton {
    padding: 3px 4px;
    font-size: 16px;
    font-weight: 600;
}
QPushButton[interactionState="pressed"],
QPushButton[interactionState="latched_pressed"] {
    background-color: ${pressed};
    border: 2px solid ${accent};
    border-radius: 5px;
}
QPushButton[interactionState="latched"] {
    background-color: ${latched};
    border: 1px solid ${accent};
    border-radius: 5px;
}
]]

-- A slice is cut to the wheel's shape, which no Qt style draws, so the stylesheet draws it.
local STYLE_WHEEL = [[

QPushButton[wheelItem] {
    background-color: rgba(${button_rgb}, 153);
    border: 1px solid ${border};
}
QPushButton[wheelItem]:hover {
    background-color: ${hover};
}
QPushButton[wheelItem]:pressed,
QPushButton[wheelItem][interactionState="pressed"],
QPushButton[wheelItem][interactionState="latched_pressed"] {
    background-color: ${pressed};
    border-color: ${accent};
}
QPushButton[wheelItem][interactionState="latched"] {
    background-color: ${latched};
    border-color: ${accent};
}
]]

local WHEEL = [[

QPushButton[wheelItem] {
    border-radius: 0px;
    padding: 0px;
}
QPushButton[wheelItem="key"] {
    font-size: 22px;
}
QPushButton[wheelItem="menu"] {
    font-size: 13px;
    font-weight: 500;
    color: ${muted};
}
QPushButton[wheelItem="empty"] {
    background: transparent;
}
QPushButton[wheelItem="center"] {
    font-size: 11px;
    font-weight: 600;
}
]]

-- Apart from the strip: a corner radius makes Qt draw the button instead of the style.
local STRIP_CORNERS = [[

QWidget#settingsStrip QPushButton {
    border-radius: 6px;
}
]]

local STRIP = [[

QWidget#settingsStrip QPushButton {
    font-size: 11px;
    font-weight: 500;
    padding: 2px 6px;
    min-height: 18px;
}
QWidget#settingsStrip QPushButton#stripToggle {
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 0px;
    min-height: 20px;
    font-size: 14px;
    font-weight: 700;
    color: ${muted};
}
QWidget#settingsStrip QPushButton#stripToggle:hover {
    background: rgba(${veil_rgb}, 18);
}
QWidget#settingsStrip QPushButton#stripToggle[latched="true"] {
    color: ${accent};
}
QWidget#settingsStrip QLabel {
    color: ${muted};
    font-size: 11px;
}
QWidget#settingsStrip QLabel[classes~="menuTitle"] {
    color: ${text};
    font-weight: 700;
}
QWidget#settingsStrip QLabel[classes~="separator"] {
    background: ${border};
}
QWidget#settingsStrip QWidget[classes~="menuPanel"] {
    background: rgba(${veil_rgb}, 12);
    border: 1px solid ${border};
    border-radius: 8px;
}
QWidget#settingsStrip QPushButton[classes~="menuChoice"] {
    background: transparent;
    border: none;
    border-left: 3px solid transparent;
    border-radius: 3px;
    padding: 2px 8px;
    text-align: left;
}
QWidget#settingsStrip QPushButton[classes~="menuChoice"]:hover {
    background: rgba(${veil_rgb}, 24);
}
QWidget#settingsStrip QPushButton[classes~="menuChoice"][latched="true"] {
    background: rgba(${accent_rgb}, 48);
    border-left-color: ${accent};
    font-weight: 700;
}
QWidget#settingsStrip QScrollArea,
QWidget#settingsStrip QScrollArea > QWidget,
QWidget#settingsStrip QScrollArea > QWidget > QWidget {
    background: transparent;
}
QWidget#settingsStrip QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 0px 0px 0px 2px;
}
QWidget#settingsStrip QScrollBar::handle:vertical {
    background: rgba(${veil_rgb}, 60);
    border-radius: 3px;
    min-height: 24px;
}
QWidget#settingsStrip QScrollBar::add-line:vertical,
QWidget#settingsStrip QScrollBar::sub-line:vertical,
QWidget#settingsStrip QScrollBar::add-page:vertical,
QWidget#settingsStrip QScrollBar::sub-page:vertical {
    background: transparent;
    height: 0px;
}
]]

local COLORS = tables.extend(
	{},
	M.REQUIRED_COLORS,
	tables.map(M.DERIVED_COLORS, function(derived)
		return derived[1]
	end)
)

--- Put `colors` in place of `${name}` and `${name_rgb}` in `rules`; `$$` is a dollar sign.
local function stylesheet(rules, colors)
	local names = {}
	for name, color in pairs(colors) do
		names[name] = color
		names[name .. "_rgb"] = table.concat(channels(color), ", ")
	end
	return (
		rules:gsub("%$(.?)([%w_]*)(}?)", function(open, name, close)
			if open == "$" then
				return "$" .. name .. close
			end
			if open ~= "{" or close ~= "}" then
				error(("'$%s%s%s'"):format(open, name, close), 0)
			end
			if names[name] == nil then
				error(("'%s'"):format(name), 0)
			end
			return names[name]
		end)
	)
end

local function check_color(name, color, value)
	if type(value) ~= "string" or not value:find("^#%x%x%x%x%x%x$") then
		error(
			("Theme '%s' has '%s' as %s, which must be a color such as '#1c3328'"):format(name, tostring(value), color),
			0
		)
	end
	return value
end

--- Build a theme called `name`.
--
-- It needs `REQUIRED_COLORS` and may set any of `DERIVED_COLORS`; each is
-- `"#rrggbb"` or a binding. The other fields are optional:
--
-- - `id`: what a setting saves, `name` by default
-- - `font`: the profile theme's font; the system's by default
-- - `style`: an installed Qt style that draws the keys
-- - `palette`: the Qt palette, or a binding giving it; made from the colors by default
-- - `qss`: rules added after the others, which may name a color as `${accent}` or `${accent_rgb}`
function M.theme(name, fields)
	fields = tables.given(fields)
	local missing = {}
	for _, color in ipairs(M.REQUIRED_COLORS) do
		if fields[color] == nil then
			missing[#missing + 1] = color
		end
	end
	if #missing > 0 then
		error(("Theme '%s' needs a color for %s"):format(name, table.concat(missing, ", ")), 0)
	end
	local colors, sample = {}, {}
	for _, color in ipairs(COLORS) do
		local value = fields[color]
		if value ~= nil and type(value) ~= "function" then
			check_color(name, color, value)
		end
		colors[color] = value
		sample[color] = "#000000"
	end
	local rest = tables.without(fields, COLORS)
	local unknown = tables.sorted_keys(tables.without(rest, { "id", "font", "style", "palette", "qss" }))
	if #unknown > 0 then
		error(("Theme '%s' has no field %s"):format(name, table.concat(unknown, ", ")), 0)
	end
	local built = axidev_osk.merge({ id = name, name = name, colors = colors, qss = "" }, rest)
	local named, problem = pcall(stylesheet, built.qss, sample)
	if not named then
		error(("Theme '%s' has a qss that names no color: %s"):format(name, problem), 0)
	end
	return built
end

--- A theme in the system's colors, with any field replaced by `fields`.
function M.system(name, fields)
	local defaults = {
		window = function(state)
			return state.system.palette.window
		end,
		button = function(state)
			return state.system.palette.button
		end,
		text = function(state)
			return state.system.palette.window_text
		end,
		accent = function(state)
			return state.system.palette.highlight
		end,
		palette = {},
	}
	return M.theme(name, axidev_osk.merge(defaults, fields))
end

--- A key color that lets the pointer's glow show under a key a Qt style draws.
local function see_through(color)
	return "#99" .. color:sub(2)
end

--- A theme whose keys the installed Qt `style` draws in the system's colors; `fields` may set its `name`.
function M.native(style, fields)
	fields = fields or {}
	local defaults = {
		style = style,
		palette = function(state)
			return { button = see_through(state.system.palette.button) }
		end,
	}
	return M.system(fields.name or style, axidev_osk.merge(defaults, tables.without(fields, { "name" })))
end

--- The themes, without those whose ID an earlier one has, so a config can replace a native style's theme.
local function listed(themes, state)
	local kept, seen = {}, {}
	for _, entry in ipairs(styles.resolve(themes, state)) do
		if not seen[entry.id] then
			seen[entry.id] = true
			kept[#kept + 1] = entry
		end
	end
	return kept
end

--- A binding giving each theme's ID and name, as `controls.dropdown` takes its choices.
function M.choices(themes)
	return function(state)
		return tables.map(listed(themes, state), function(entry)
			return { entry.id, entry.name }
		end)
	end
end

--- A binding giving the theme whose ID the binding `name` gives, or the first theme when none has it.
function M.chosen(themes, name)
	return function(state)
		local found, wanted = listed(themes, state), name(state)
		for _, entry in ipairs(found) do
			if entry.id == wanted then
				return entry
			end
		end
		return found[1]
	end
end

--- Every color of a theme, with those it leaves out made from the others.
function M.colors(entry, state)
	local found = {}
	for color, value in pairs(entry.colors) do
		found[color] = check_color(entry.name, color, styles.resolve(value, state))
	end
	for _, derived in ipairs(M.DERIVED_COLORS) do
		local color, derive = derived[1], derived[2]
		found[color] = found[color] or derive(found)
	end
	return found
end

--- The profile `theme` that follows the theme the binding `current` gives.
function M.look(current)
	local function qss(state)
		local entry = current(state)
		local drawn = KEYS .. WHEEL .. STRIP_CORNERS
		if entry.style ~= nil then
			drawn = STYLE_KEYS .. WHEEL .. STYLE_WHEEL
		end
		return stylesheet(FRAME .. drawn .. STRIP .. entry.qss, M.colors(entry, state))
	end

	local function palette(state)
		local entry = current(state)
		if entry.palette ~= nil then
			return styles.resolve(entry.palette, state)
		end
		local found = M.colors(entry, state)
		return {
			window = found.window,
			base = found.window,
			alternate_base = found.raised,
			window_text = found.text,
			text = found.text,
			button = entry.style == nil and found.button or see_through(found.button),
			button_text = found.text,
			highlight = found.accent,
			highlighted_text = found.window,
			placeholder_text = found.muted,
		}
	end

	return {
		style = function(state)
			return current(state).style
		end,
		qss = qss,
		palette = palette,
		font = function(state)
			return current(state).font
		end,
	}
end

--- The `pointer_locator` colors of the theme the binding `current` gives.
function M.pointer_locator(current)
	return {
		gap_color = function(state)
			return M.colors(current(state), state).gap
		end,
	}
end

--- The `hot_corners` indicator colors of the theme the binding `current` gives.
function M.hot_corners(current)
	local function with_alpha(alpha, color)
		return function(state)
			return "#" .. alpha .. M.colors(current(state), state)[color]:sub(2)
		end
	end
	return {
		indicator_background = with_alpha("dc", "window"),
		indicator_track = with_alpha("b4", "edge"),
		indicator_progress = with_alpha("eb", "accent"),
		indicator_center = with_alpha("c3", "latched"),
	}
end

return M
