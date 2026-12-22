--- Settings controls built only from `axidev_osk` primitives: checkbox, stepper, menu, dropdown, and strip.
--
-- Each control reads and writes state, so a profile decides what it controls.
-- Menus and dropdowns open as inline panels inside the window, not as popups,
-- because popups fail on layer-shell windows. A menu is a button plus a panel
-- the profile places anywhere in the same window; the window grows while the
-- panel shows and shrinks back when it hides. A dropdown's panel is a
-- scrolling list, so it stops growing past a few choices however many it
-- holds. A strip is a menu shaped as a bottom row: closed it shows only a `⋯`
-- button, open it shows its controls beside the button and their panels above
-- it.
--
-- Library state lives under `std.menus.<group>`: the ID of the menu open in
-- that group. Menus in one group close each other; a menu without a group is
-- its own group. Menus inside a strip share the group
-- `strip_group(strip id)`.

local axidev_osk = require("axidev_osk")
local styles = require("axidev_osk.std.styles")
local tables = require("axidev_osk.std.tables")

local M = {}

--- The library's control variables, merged under `std` by `std.with_state`.
M.STATE = { menus = axidev_osk.var(axidev_osk.map_of("string")) }

--- How tall a dropdown's list grows before it scrolls, in pixels: about five strip buttons.
M.LIST_MAX_HEIGHT = 180

function M.menu_open(state, menu, group)
	return axidev_osk.read(state, { "std", "menus", group or menu }) == menu
end

--- Open `menu`, closing whichever menu of its group was open.
function M.open_menu(menu, group)
	return { axidev_osk.state.set({ "std", "menus", group or menu }, menu) }
end

function M.close_menu(menu, group)
	return { axidev_osk.state.set({ "std", "menus", group or menu }, nil) }
end

function M.toggle_menu(state, menu, group)
	if M.menu_open(state, menu, group) then
		return M.close_menu(menu, group)
	end
	return M.open_menu(menu, group)
end

--- The menu group of the menus placed inside a strip.
function M.strip_group(strip)
	return strip .. ":items"
end

--- A button lit while the boolean at `path` is true; releasing it flips the value.
function M.checkbox(id, label, path, opts)
	local defaults = {
		id = id,
		label = label,
		style = styles.lit({
			latched = function(state)
				return axidev_osk.read(state, path)
			end,
		}),
		on_release = function(ctx)
			return { axidev_osk.state.set(path, not axidev_osk.read(ctx.state, path)) }
		end,
	}
	return axidev_osk.button(axidev_osk.merge(defaults, opts))
end

local function format_number(value)
	if math.type(value) == "float" then
		return ("%g"):format(value)
	end
	return tostring(value)
end

--- `value` without the drift repeated decimal steps such as 0.05 add up.
local function without_drift(value)
	if math.type(value) == "integer" then
		return value
	end
	return tonumber(("%.9f"):format(value))
end

--- A caption, a minus button, the value at `path`, and a plus button, in one row.
--
-- The options `minimum`, `maximum`, and `step` are required. `minimum` and
-- `maximum` may be bindings, so linked settings can bound each other. Each
-- press moves the value by `step` and clamps it to the bounds; a button is
-- disabled once the value reaches its bound. `label` is the caption, and
-- `format` a function that turns the value into its label text. `opts`
-- replaces fields of the row.
function M.stepper(id, path, options)
	options = tables.options(
		"controls.stepper",
		options,
		{ "minimum", "maximum", "step" },
		{ "label", "format", "opts" }
	)
	local show = options.format or format_number
	local step = options.step

	local function value(state)
		return axidev_osk.read(state, path)
	end

	local function move(direction)
		return function(ctx)
			local current = value(ctx.state)
			local moved = without_drift(current + direction * step)
			local clamped = math.min(
				math.max(moved, styles.resolve(options.minimum, ctx.state)),
				styles.resolve(options.maximum, ctx.state)
			)
			if math.type(current) == "integer" and math.type(step) == "integer" then
				clamped = math.floor(clamped)
			end
			if clamped == current then
				return {}
			end
			return { axidev_osk.state.set(path, clamped) }
		end
	end

	local children = {}
	if options.label ~= nil then
		children[1] = axidev_osk.label({ id = id .. ":label", text = options.label, stretch = 1 })
	end
	tables.extend(children, {
		axidev_osk.button({
			id = id .. ":down",
			label = "−",
			enabled = function(state)
				return value(state) > styles.resolve(options.minimum, state)
			end,
			on_release = move(-1),
			style = { classes = { "stepperButton" } },
		}),
		axidev_osk.label({
			id = id .. ":value",
			text = function(state)
				return show(value(state))
			end,
			align = "center",
			style = { classes = { "stepperValue" } },
		}),
		axidev_osk.button({
			id = id .. ":up",
			label = "+",
			enabled = function(state)
				return value(state) < styles.resolve(options.maximum, state)
			end,
			on_release = move(1),
			style = { classes = { "stepperButton" } },
		}),
	})
	local defaults = { id = id, direction = "horizontal", spacing = 4, children = children }
	return axidev_osk.box(axidev_osk.merge(defaults, options.opts))
end

--- Return a button that opens and closes the menu, and the panel it shows: a title over `children`.
--
-- The profile places both, usually the button in a strip and the panel in that
-- strip's panels. Every option may be left out. Opening the menu closes the
-- other menus of `group`. `title` is `label` by default. `panel` is the node
-- builder that holds `children`, such as `axidev_osk.box` (the default),
-- `axidev_osk.grid`, or `axidev_osk.scroll`. `opts` replaces fields of the
-- button and `panel_opts` fields of the node that holds `children`. The style
-- classes are `menuPanel` and `menuTitle`.
function M.menu(id, label, children, options)
	options = tables.options("controls.menu", options, {}, { "title", "group", "panel", "opts", "panel_opts" })
	local group = options.group
	local panel = options.panel or axidev_osk.box

	local function is_open(state)
		return M.menu_open(state, id, group)
	end

	local button = axidev_osk.button(axidev_osk.merge({
		id = id,
		label = label,
		style = styles.lit({ latched = is_open }),
		on_release = function(ctx)
			return M.toggle_menu(ctx.state, id, group)
		end,
	}, options.opts))
	local title = options.title
	if title == nil then
		title = label
	end
	local framed = axidev_osk.box({
		id = id .. ":panel",
		visible = is_open,
		margins = { 10, 8, 10, 10 },
		spacing = 6,
		children = {
			axidev_osk.label({ id = id .. ":title", text = title, style = { classes = { "menuTitle" } } }),
			panel(axidev_osk.merge({ id = id .. ":items", spacing = 4, children = children }, options.panel_opts)),
		},
		style = { classes = { "menuPanel" } },
	})
	return button, framed
end

--- A thin line between two groups of controls; its style class is `separator`.
function M.separator(id, fields)
	local defaults = { id = id, text = "", min_height = 1, max_height = 1, style = { classes = { "separator" } } }
	return axidev_osk.label(axidev_osk.merge(defaults, fields))
end

--- A menu listing `choices` as `{ value, text }` pairs; picking one runs `on_select` and closes it.
--
-- The options `value` and `on_select` are required. `value` is a binding
-- naming the current choice, which the button shows and the panel lights; a
-- choice's style class is `menuChoice`. `on_select` is
-- `function(ctx, value) -> { actions }`. `label` is the caption before the
-- current choice. The list is an `axidev_osk.scroll` holding one choice per
-- row, which scrolls once it is `LIST_MAX_HEIGHT` pixels tall; `panel_opts`
-- may set another `max_height` or `direction`. `group` and `opts` are those of
-- `menu`.
--
-- `choices` may be a binding. A window's nodes are fixed, so the option `rows`
-- then says how many choices the list has room for, and later ones are left
-- out.
function M.dropdown(id, choices, options)
	options = tables.options(
		"controls.dropdown",
		options,
		{ "value", "on_select" },
		{ "label", "group", "rows", "opts", "panel_opts" }
	)
	local value, group = options.value, options.group
	local rows = options.rows
	if type(choices) ~= "function" then
		rows = #choices
	elseif rows == nil then
		error("A dropdown whose choices follow state needs rows", 2)
	end

	local function choice(state, index)
		return styles.resolve(choices, state)[index]
	end

	local function button_label(state)
		local current = value(state)
		local text = tostring(current)
		for _, pair in ipairs(styles.resolve(choices, state)) do
			if pair[1] == current then
				text = pair[2]
			end
		end
		if options.label ~= nil then
			return ("%s: %s ▾"):format(options.label, text)
		end
		return text .. " ▾"
	end

	local items = {}
	for index = 1, rows do
		items[index] = axidev_osk.button({
			id = ("%s:choice:%d"):format(id, index - 1),
			label = function(state)
				local found = choice(state, index)
				return found and found[2] or ""
			end,
			visible = function(state)
				return choice(state, index) ~= nil
			end,
			style = axidev_osk.merge(
				{ classes = { "menuChoice" } },
				styles.lit({
					latched = function(state)
						local found = choice(state, index)
						return found ~= nil and value(state) == found[1]
					end,
				})
			),
			on_release = function(ctx)
				local found = choice(ctx.state, index)
				local actions = M.close_menu(id, group)
				if found ~= nil then
					tables.extend(actions, options.on_select(ctx, found[1]) or {})
				end
				return actions
			end,
		})
	end
	return M.menu(id, button_label, items, {
		title = options.label or button_label,
		group = group,
		panel = axidev_osk.scroll,
		opts = options.opts,
		panel_opts = axidev_osk.merge({ max_height = M.LIST_MAX_HEIGHT, spacing = 2 }, options.panel_opts),
	})
end

--- A bottom row holding a `⋯` button that shows `children` below it, and `panels` below them.
--
-- Closed, the strip is only that button: wide and easy to hit, but one short
-- row tall. Open, the option `title` shows beside the button and `children`
-- follow a `separator` in a row, or in a column with a `"vertical"`
-- `direction`. Everything opens below what is already shown, so the pointer
-- stays on the button it pressed. Menus among `children` take
-- `group = strip_group(id)` and put their panels in the option `panels`.
-- Closing the strip closes them too. `opts` replaces fields of the strip's
-- outer box and `toggle_opts` fields of the `⋯` button, whose style name is
-- `stripToggle`.
function M.strip(id, children, options)
	options = tables.options("controls.strip", options, {}, { "title", "panels", "direction", "opts", "toggle_opts" })

	local function is_open(state)
		return M.menu_open(state, id)
	end

	local button = axidev_osk.button(axidev_osk.merge({
		id = id .. ":toggle",
		label = "⋯",
		on_release = function(ctx)
			if is_open(ctx.state) then
				return tables.extend(
					M.close_menu(id),
					{ axidev_osk.state.set({ "std", "menus", M.strip_group(id) }, nil) }
				)
			end
			return M.open_menu(id)
		end,
		min_width = 64,
		max_width = 64,
		min_height = 24,
		max_height = 24,
		style = axidev_osk.merge({ object_name = "stripToggle" }, styles.lit({ latched = is_open })),
	}, options.toggle_opts))
	local defaults = {
		id = id,
		spacing = 4,
		children = {
			axidev_osk.box({
				id = id .. ":row",
				direction = "horizontal",
				spacing = 6,
				children = {
					axidev_osk.label({
						id = id .. ":title",
						text = options.title or "",
						visible = is_open,
						style = { classes = { "menuTitle" } },
					}),
					axidev_osk.spacer({ id = id .. ":gap", stretch = 1 }),
					button,
				},
			}),
			axidev_osk.box({
				id = id .. ":open",
				visible = is_open,
				spacing = 8,
				children = tables.extend({
					M.separator(id .. ":separator"),
					axidev_osk.box({
						id = id .. ":controls",
						direction = options.direction or "horizontal",
						spacing = 6,
						children = children,
					}),
				}, options.panels or {}),
			}),
		},
	}
	return axidev_osk.box(axidev_osk.merge(defaults, options.opts))
end

--- Return `window` with `strip_node` placed under its content, which takes all spare height.
function M.with_strip(window, strip_node)
	local content = axidev_osk.merge(window.content, { stretch = 1 })
	return axidev_osk.window(axidev_osk.merge(window, {
		content = axidev_osk.box({ id = content.id .. ":with-strip", children = { content, strip_node } }),
	}))
end

return M
