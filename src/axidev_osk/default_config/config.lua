--- Default config: the bundled US ISO keyboard, a small social profile, and a wheel keyboard.
--
-- Everything here is profile knowledge: where each board position sits on the
-- grid, which layout is active, which keys latch, the settings strip, the
-- prompts, and how corners and quit requests behave. The engine knows none of
-- it.
--
-- Another config can start from this one, which `require("axidev_osk.default_config")`
-- gives as a module. It changes the tables below, such as `THEMES` or
-- `PROFILES`, before it calls `build_default_config`, or changes what that
-- returns.

local axidev_osk = require("axidev_osk")
local std = require("axidev_osk.std")
local tables = require("axidev_osk.std.tables")

local context, controls, failures, keys, layouts, prompts, themes, wheel, windows =
	std.context, std.controls, std.failures, std.keys, std.layouts, std.prompts, std.themes, std.wheel, std.windows

local M = {}

M.KEYBOARD = "keyboard"
M.KEYBOARD_OPACITY = 0.85

local KEYBOARD = M.KEYBOARD
local DWELL = "keyboard-dwell"
local QUIT_PROMPT = "quit-prompt"
local PERMISSION_PROMPT = "permission-prompt"
local LOGOUT_NOTICE = "permission-logout"
local TERMINAL_NOTICE = "permission-terminal-opened"
local NO_TERMINAL_NOTICE = "permission-no-terminal"

local UNIT = 4
local NAV_START = 68
local KEY_UNIT_PX = 32
local GRID_GAP_PX = 4
local OVERLAY = { placement = "center", screen_margin = 16 }
-- Closing a prompt cancels it, so the profile hides it instead of the engine asking to quit.
local PROMPT_OPTS = { overlay = OVERLAY, default_close = false }

--- Where each button of the keyboard sits: a board position, whose key comes from the active layout,
-- or one of the profile's own buttons, "ghost" or "ctrl-space", then its row,
-- column in quarter units, and width in key units.
M.SPOTS = tables.extend({}, std.board.TKL, {
	{ "ctrl-space", 0, 64, 1.0 },
	{ "ghost", 2, 54, 1.0 },
})

--- The themes the menu offers before the installed Qt styles; the first is the one used when the saved theme is gone.
M.THEMES = {
	themes.theme("Axidev", {
		id = "axidev",
		window = "#0b0b10",
		button = "#151520",
		text = "#f5f6fa",
		accent = "#e61e8c",
		raised = "#12121a",
		hover = "#1d1a27",
		pressed = "#101018",
		latched = "#2a1421",
		disabled = "#0f0f16",
		border = "#2e2a3f",
		edge = "#242433",
		muted = "#b9bbc7",
		title_hover = "#171723",
		veil = "#ffffff",
		gap = "#242424",
	}),
	themes.system("System colors", { id = "system" }),
}

--- Room in the theme menu for Qt styles; a machine rarely has more than a handful.
M.NATIVE_ROWS = 14

--- Qt styles the menu leaves out: this one is hard to read on a dark desktop.
M.HIDDEN_STYLES = { "windowsvista" }

--- Each dwell setting's type and default.
M.DWELL_SETTINGS = {
	enabled = { "boolean", false },
	delay_ms = { "integer", 200 },
	dead_zone_px = { "integer", 10 },
	full_speed_px_s = { "number", 20 },
	stop_speed_px_s = { "number", 240 },
	maximum_progress_rate = { "number", 1.75 },
	indicator_start_progress = { "number", 0.25 },
	direction_reversal_progress_factor = { "number", 0.5 },
	movement_penalty_px = { "number", 15 },
	distance_curve_full_px = { "number", 200 },
	velocity_release_ms = { "integer", 100 },
}

--- Settings every profile shares, so they survive a profile switch.
local function shared_state()
	local saved = { saved = true }
	local dwell = {}
	for name, setting in pairs(M.DWELL_SETTINGS) do
		dwell[name] = axidev_osk.var(setting[1], setting[2], saved)
	end
	return {
		settings = {
			layout = axidev_osk.var("string", "us", saved),
			theme = axidev_osk.var("string", "axidev", saved),
			opacity = axidev_osk.var("number", M.KEYBOARD_OPACITY, saved),
			dwell = dwell,
		},
	}
end

local function setting(path)
	return function(state)
		return axidev_osk.read(state, "settings." .. path)
	end
end

--- The chosen layout, or US when the saved name is one this keyboard no longer has.
local function layout(state)
	local name = state.settings.layout
	return layouts.LAYOUTS[name] and name or "us"
end

local function offered_themes(state)
	local offered = tables.extend({}, M.THEMES)
	for _, style in ipairs(state.system.styles) do
		if not tables.contains(M.HIDDEN_STYLES, style) then
			offered[#offered + 1] = themes.native(style)
		end
	end
	return offered
end

--- A binding giving the theme in use.
local theme = themes.chosen(offered_themes, setting("theme"))

--- Map sparse quarter-unit columns to grid columns, dropping empty ones.
local function dense_columns(spots)
	local occupied = {}
	for _, spot in ipairs(spots) do
		for offset = 0, math.floor(spot[4] * UNIT) - 1 do
			occupied[spot[3] + offset] = true
		end
	end
	local dense = {}
	for index, column in ipairs(tables.sorted_keys(occupied)) do
		dense[column] = index - 1
	end
	return dense
end

--- The grid cell of each of `M.SPOTS`.
local function cells()
	local body, function_left = {}, {}
	for _, spot in ipairs(M.SPOTS) do
		if spot[2] > 0 then
			body[#body + 1] = spot
		elseif spot[3] < NAV_START then
			function_left[#function_left + 1] = spot
		end
	end
	local body_columns, left_columns = dense_columns(body), dense_columns(function_left)
	return tables.map(M.SPOTS, function(spot)
		local _, row, column, width = table.unpack(spot)
		local columns = row == 0 and column < NAV_START and left_columns or body_columns
		return { row = row, column = columns[column], row_span = 1, column_span = math.floor(width * UNIT) }
	end)
end

--- Not on login and lock screens, which have no hot corner to bring a ghosted keyboard back, nor with `no-ghost`.
local function ghost_offered(state)
	return not (context.has(state, "login") or context.has(state, "lock") or context.has(state, "no-ghost"))
end

--- Ctrl+Space in one press, the shortcut many systems give voice dictation.
local function ctrl_space_button(placement)
	local function ctrl_down(state)
		return keys.key_down(state, "CtrlLeft") or keys.key_down(state, "CtrlRight")
	end

	return axidev_osk.button(axidev_osk.merge({
		id = "ctrl-space",
		label = "Ctrl\nSpace",
		style = std.lit({
			active = function(state)
				return ctrl_down(state) and keys.key_down(state, "Space")
			end,
		}),
		on_press = function(ctx)
			-- A Ctrl already held, such as a latched one, does the work and stays held after the release.
			local mods = ctrl_down(ctx.state) and {} or { "Ctrl" }
			return { axidev_osk.keyboard.down("Space", mods, false) }
		end,
		on_release = function()
			return { axidev_osk.keyboard.up("Space") }
		end,
	}, placement))
end

local function key_nodes()
	local placed = cells()
	return tables.map(M.SPOTS, function(spot, index)
		local what, width = spot[1], spot[4]
		local placement = {
			cell = placed[index],
			min_width = math.max(KEY_UNIT_PX, tables.round(KEY_UNIT_PX * width)),
			min_height = KEY_UNIT_PX,
		}
		if what == "ghost" then
			return windows.ghost_button(
				KEYBOARD,
				axidev_osk.merge({ id = "ghost", visible = ghost_offered }, placement)
			)
		end
		if what == "ctrl-space" then
			return ctrl_space_button(placement)
		end
		return keys.at(what, layouts.LAYOUTS, layout, placement)
	end)
end

--- Dwell option, caption, minimum, maximum, step, unit.
--
-- Each range holds the default and stays inside the dwell validation; the full
-- speed and stop speed bounds follow each other so the two never cross.
local DWELL_STEPPERS = {
	{ "delay_ms", "Delay", 50, 2000, 50, " ms" },
	{ "dead_zone_px", "Dead zone", 0, 50, 2, " px" },
	{
		"full_speed_px_s",
		"Full speed",
		0,
		function(state)
			return math.min(200, axidev_osk.read(state, "settings.dwell.stop_speed_px_s") - 5)
		end,
		5,
		" px/s",
	},
	{
		"stop_speed_px_s",
		"Stop speed",
		function(state)
			return axidev_osk.read(state, "settings.dwell.full_speed_px_s") + 5
		end,
		1000,
		20,
		" px/s",
	},
	{ "maximum_progress_rate", "Max progress rate", 1.0, 4.0, 0.25, "" },
	{ "indicator_start_progress", "Indicator start", 0.0, 1.0, 0.05, "" },
	{ "direction_reversal_progress_factor", "Reversal factor", 0.0, 1.0, 0.05, "" },
	{ "movement_penalty_px", "Movement penalty", 1, 100, 1, " px" },
	{ "distance_curve_full_px", "Distance curve", 10, 1000, 10, " px" },
	{ "velocity_release_ms", "Velocity release", 10, 1000, 10, " ms" },
}

local function with_unit(unit)
	return function(value)
		local whole = math.type(value) == "integer" or value % 1 == 0
		return (whole and "%g%s" or "%.2f%s"):format(value, unit)
	end
end

local function profile_dropdown(window, group)
	local choices = tables.map(M.PROFILES, function(profile)
		return { profile[1], profile[2] }
	end)
	return controls.dropdown(window .. ":profile-menu", choices, {
		value = function(state)
			return axidev_osk.read(state, "app.profile")
		end,
		on_select = function(_, profile)
			return { axidev_osk.profile.switch(profile) }
		end,
		label = "Profile",
		group = group,
	})
end

--- The layouts' names: US first, then the others in order.
local function layout_names()
	return tables.extend({ "us" }, tables.sorted_keys(tables.without(layouts.LAYOUTS, { "us" })))
end

local function layout_dropdown(window, group)
	local choices = tables.map(layout_names(), function(name)
		return { name, name:upper() }
	end)
	return controls.dropdown(window .. ":layout-menu", choices, {
		value = layout,
		on_select = function(_, name)
			return { axidev_osk.state.set("settings.layout", name) }
		end,
		label = "Layout",
		group = group,
	})
end

local function theme_dropdown(window, group)
	return controls.dropdown(window .. ":theme-menu", themes.choices(offered_themes), {
		value = function(state)
			return theme(state).id
		end,
		on_select = function(_, name)
			return { axidev_osk.state.set("settings.theme", name) }
		end,
		label = "Theme",
		group = group,
		rows = #M.THEMES + M.NATIVE_ROWS,
	})
end

local function dwell_menu(window, group, columns)
	-- An empty column between two columns of steppers keeps each caption with its own buttons.
	local last = 2 * columns - 2
	local items = {
		controls.checkbox(
			window .. ":dwell-enabled",
			"Dwell enabled",
			"settings.dwell.enabled",
			{ cell = { row = 0, column = 0, column_span = last + 1 } }
		),
		controls.separator(window .. ":dwell-separator", { cell = { row = 1, column = 0, column_span = last + 1 } }),
	}
	if columns > 1 then
		items[#items + 1] =
			axidev_osk.spacer({ id = window .. ":dwell-gap", min_width = 16, cell = { row = 2, column = 1 } })
	end
	for number, stepper in ipairs(DWELL_STEPPERS) do
		local index = number - 1
		local name, caption, minimum, maximum, step, unit = table.unpack(stepper)
		items[#items + 1] = controls.stepper(("%s:dwell-%s"):format(window, name), "settings.dwell." .. name, {
			minimum = minimum,
			maximum = maximum,
			step = step,
			label = caption,
			format = with_unit(unit),
			opts = { cell = { row = 2 + index // columns, column = 2 * (index % columns) } },
		})
	end
	return controls.menu(window .. ":dwell-menu", "Dwell settings", items, {
		group = group,
		panel = axidev_osk.grid,
		panel_opts = { spacing = 6, column_stretch = columns > 1 and { 1, 0, 1 } or { 1 } },
	})
end

--- The collapsed settings strip every window carries: profile, layout, theme, keyboard opacity, and dwell settings.
--
-- With the option `wide` the window has room for them in one row; otherwise
-- they are stacked.
function M.settings_strip(window, options)
	local wide = options and options.wide
	local strip_id = window .. ":strip"
	local group = controls.strip_group(strip_id)
	local profile_button, profile_panel = profile_dropdown(window, group)
	local layout_button, layout_panel = layout_dropdown(window, group)
	local theme_button, theme_panel = theme_dropdown(window, group)
	local dwell_button, dwell_panel = dwell_menu(window, group, wide and 2 or 1)
	local opacity = controls.stepper(window .. ":opacity", "settings.opacity", {
		minimum = 0.3,
		maximum = 1.0,
		step = 0.05,
		label = "Opacity",
		format = function(value)
			return ("%.2f"):format(value)
		end,
	})
	return controls.strip(strip_id, { profile_button, layout_button, theme_button, opacity, dwell_button }, {
		panels = { profile_panel, layout_panel, theme_panel, dwell_panel },
		title = "Settings",
		direction = wide and "horizontal" or "vertical",
		opts = {
			-- Closed, the strip's own button leaves room above the window's edge.
			margins = function(state)
				return { 10, 0, 10, controls.menu_open(state, strip_id) and 10 or 2 }
			end,
			style = themes.STRIP_STYLE,
		},
	})
end

--- Why keyboard output is unavailable, shown under a keyboard only while it is.
local function status_label()
	return axidev_osk.label({
		id = "keyboard-status",
		text = function(state)
			return axidev_osk.read(state, "keyboard.status") or ""
		end,
		visible = function(state)
			return not axidev_osk.read(state, "keyboard.ready")
		end,
		word_wrap = true,
		style = { object_name = "statusLabel" },
	})
end

--- Give every window the settings strip, which takes the place of its content's bottom margin.
--
-- `wide` names the window with room for the settings in one row.
local function with_settings(framed, wide)
	return tables.map(framed, function(window)
		local left, top, right = table.unpack(window.content.margins or { 0, 0, 0, 0 })
		local content = axidev_osk.merge(window.content, { margins = { left, top, right, 0 } })
		return controls.with_strip(
			axidev_osk.merge(window, { content = content }),
			M.settings_strip(window.id, { wide = window.id == wide })
		)
	end)
end

--- A window holding a keyboard, opening where the last one was; `fields` replaces any of its fields.
local function surface_window(title, surface_id, keyboard, fields)
	local defaults = {
		id = KEYBOARD,
		title = title,
		opacity = windows.ghost_opacity(KEYBOARD, setting("opacity")),
		input_blocked = windows.ghost_blocked(KEYBOARD),
		show_on_start = true,
		default_close = false,
		overlay = OVERLAY,
		chrome = { enabled = true },
		content = axidev_osk.box({
			id = surface_id,
			margins = { 10, 10, 10, 10 },
			spacing = 8,
			children = { keyboard, status_label() },
		}),
	}
	return axidev_osk.window(axidev_osk.merge(defaults, fields))
end

function M.keyboard_window()
	return surface_window(
		"axidev OSK",
		"keyboard-surface",
		axidev_osk.grid({
			id = "keyboard-grid",
			spacing = GRID_GAP_PX,
			style = { object_name = "keyboard" },
			children = std.locator.colored(key_nodes()),
		})
	)
end

local function hide(window)
	return function()
		return { axidev_osk.window.hide(window) }
	end
end

local function notice(window, title, message)
	return prompts.prompt_window(window, {
		title = title,
		message = message,
		glyph = "i",
		buttons = { prompts.prompt_button(window .. ":ok", "OK", hide(window), { accept = true }) },
		opts = PROMPT_OPTS,
	})
end

local function quit_prompt(hint)
	return prompts.prompt_window(QUIT_PROMPT, {
		title = "Close axidev-osk?",
		message = "Do you want to close axidev-osk? This will stop OSK input.",
		danger = true,
		hint = hint,
		opts = PROMPT_OPTS,
		buttons = {
			prompts.prompt_button(QUIT_PROMPT .. ":yes", "Yes", function()
				return { axidev_osk.app.quit() }
			end, { accept = true }),
			prompts.prompt_button(QUIT_PROMPT .. ":no", "No", hide(QUIT_PROMPT), { accept = false }),
		},
	})
end

function M.prompt_windows()
	return {
		quit_prompt(
			"Tip: if you only want to hide OSK, move your cursor into "
				.. "the screen corner; the hot-corner sensor will hide it without "
				.. "shutting the app down."
		),
		prompts.prompt_window(PERMISSION_PROMPT, {
			title = "Linux Input Permission",
			message = "Keyboard output is blocked by Linux permissions.",
			glyph = "?",
			hint = "Choose Open In Terminal to run permission setup where sudo can prompt. "
				.. "If you already ran setup, this session may just need a log out and back in.",
			opts = axidev_osk.merge(PROMPT_OPTS, { minimum_size = { 560, 150 } }),
			buttons = {
				axidev_osk.button({
					id = PERMISSION_PROMPT .. ":open_terminal",
					label = "Open In Terminal",
					on_release = function()
						return { axidev_osk.window.hide(PERMISSION_PROMPT), axidev_osk.linux.open_permission_setup() }
					end,
				}),
				axidev_osk.button({
					id = PERMISSION_PROMPT .. ":already_configured",
					label = "Already Configured",
					on_release = function()
						return { axidev_osk.window.hide(PERMISSION_PROMPT), axidev_osk.window.show(LOGOUT_NOTICE) }
					end,
				}),
				axidev_osk.button({
					id = PERMISSION_PROMPT .. ":cancel",
					label = "Cancel",
					on_release = hide(PERMISSION_PROMPT),
				}),
			},
		}),
		notice(
			LOGOUT_NOTICE,
			"Log Out Required",
			"The Linux permission setup may already be applied, but this desktop session "
				.. "does not have the updated group membership yet.\n\n"
				.. "Log out and back in, then relaunch axidev-osk and test keyboard output again."
		),
		notice(
			TERMINAL_NOTICE,
			"Terminal Opened",
			"A terminal window was opened for Linux permission setup.\n\n"
				.. "Complete the sudo prompt there. When setup finishes, log out and back in, "
				.. "then relaunch axidev-osk and test keyboard output again."
		),
		notice(NO_TERMINAL_NOTICE, "No Terminal Launcher Found", function(state)
			return axidev_osk.read(state, "keyboard.permission_setup_text") or ""
		end),
	}
end

--- Closing the keyboard asks first; closing a prompt or notice hides it, like its cancel button.
local function on_close_requested(_, event)
	if event.window == KEYBOARD then
		return { axidev_osk.window.show(QUIT_PROMPT) }
	end
	return { axidev_osk.window.hide(event.window) }
end

local function on_quit_requested()
	return { axidev_osk.window.show(QUIT_PROMPT) }
end

local function on_activated(ctx)
	return windows.reveal(ctx.state, KEYBOARD)
end

local SOCIAL_KEYS = { { "↑", "Up" }, { "↓", "Down" }, { "L", "L" }, { "K", "K" } }

local function social_keys()
	return tables.map(SOCIAL_KEYS, function(key)
		return keys.key(key[1], key[2], { min_width = KEY_UNIT_PX * 2, min_height = KEY_UNIT_PX * 2 })
	end)
end

--- A small keyboard for scrolling a feed, opening where the main keyboard was.
function M.social_window()
	return surface_window(
		"axidev OSK: social",
		"social-surface",
		axidev_osk.box({
			id = "social-keys",
			direction = "horizontal",
			spacing = GRID_GAP_PX,
			children = std.locator.colored(social_keys()),
		}),
		{ opacity = setting("opacity"), input_blocked = axidev_osk.null }
	)
end

--- The 10-slice wheel, each slice and the center glowing their own locator color.
local function keyboard_wheel()
	local canvas = wheel.wheel(
		"wheel",
		wheel.TKL,
		layouts.LAYOUTS,
		layout,
		{ min_width = 260, min_height = 260 },
		{ inner = 0.34, spacing = GRID_GAP_PX }
	)
	return axidev_osk.merge(canvas, { children = std.locator.colored(canvas.children) })
end

--- The keyboard as a 10-slice wheel, opening where the main keyboard was.
function M.wheel_window()
	return surface_window("axidev OSK: wheel", "wheel-surface", keyboard_wheel())
end

local function locator_attachment()
	return axidev_osk.pointer_locator(axidev_osk.merge({
		id = "keyboard-locator",
		window = KEYBOARD,
		radius_percent = 30,
		maximum_opacity_percent = 60,
		radius_standard_deviations = 3,
	}, themes.pointer_locator(theme)))
end

--- Dwell, the pointer glow, hot corners, and the lock-screen panel, all on the keyboard window.
local function keyboard_attachments()
	local dwell = { id = DWELL, window = KEYBOARD }
	for name in pairs(M.DWELL_SETTINGS) do
		dwell[name] = setting("dwell." .. name)
	end
	return {
		axidev_osk.dwell(dwell),
		locator_attachment(),
		axidev_osk.hot_corners(axidev_osk.merge({
			id = "hot-corners",
			corners = { "top_left", "top_right", "bottom_left", "bottom_right" },
		}, themes.hot_corners(theme))),
		axidev_osk.secure_input_panel({ id = "lock-screen-panel", window = KEYBOARD }),
	}
end

--- The keyboard window's handlers, with `std.locator` coloring the `colored` buttons.
local function keyboard_handlers(colored)
	return std.with_handlers({
		["hot_corner.triggered"] = function(ctx)
			return windows.corner_toggle(ctx.state, KEYBOARD)
		end,
		["window.close_requested"] = on_close_requested,
		["app.quit_requested"] = on_quit_requested,
		["app.activated"] = on_activated,
		["keyboard.permission_required"] = function()
			return { axidev_osk.window.show(PERMISSION_PROMPT) }
		end,
		["linux.permission_setup_opened"] = function(_, event)
			return { axidev_osk.window.show(event.opened and TERMINAL_NOTICE or NO_TERMINAL_NOTICE) }
		end,
	}, { also = { std.locator.on(colored) }, failure_notice = true })
end

--- `window` with every prompt, as the windows of one profile.
local function with_prompts(window)
	return tables.extend({ window }, M.prompt_windows(), { failures.notice_window(PROMPT_OPTS) })
end

--- The keyboard the app starts with.
function M.keyboard_profile()
	return axidev_osk.profile({
		state = std.with_state(),
		theme = themes.look(theme),
		windows = with_settings(with_prompts(M.keyboard_window()), KEYBOARD),
		attachments = keyboard_attachments(),
		on = keyboard_handlers(key_nodes()),
	})
end

function M.social_profile()
	return axidev_osk.profile({
		state = std.with_state(),
		theme = themes.look(theme),
		windows = with_settings({ M.social_window(), quit_prompt(nil), failures.notice_window(PROMPT_OPTS) }),
		attachments = { locator_attachment() },
		on = std.with_handlers({
			["window.close_requested"] = on_close_requested,
			["app.quit_requested"] = on_quit_requested,
			["app.activated"] = on_activated,
		}, { also = { std.locator.on(social_keys()) }, failure_notice = true }),
	})
end

function M.wheel_profile()
	return axidev_osk.profile({
		state = std.with_state(),
		theme = themes.look(theme),
		windows = with_settings(with_prompts(M.wheel_window())),
		attachments = keyboard_attachments(),
		on = keyboard_handlers(keyboard_wheel().children),
	})
end

--- Every profile of the config: its name, its caption in the profile menu, and the function that builds it.
M.PROFILES = {
	{ "default", "Default", M.keyboard_profile },
	{ "social", "Social", M.social_profile },
	{ "wheel", "Wheel", M.wheel_profile },
}

--- Return the bundled root config: the keyboard the app starts with, the social profile, and the wheel.
function M.build_default_config()
	local profiles = {}
	for _, profile in ipairs(M.PROFILES) do
		local name, _, build = table.unpack(profile)
		profiles[name] = build()
	end
	return axidev_osk.config({
		active_profile = "default",
		save_profile = true,
		state = shared_state(),
		profiles = profiles,
	})
end

-- `require` passes the module's name; the app runs the file without one.
if ... then
	return M
end
return M.build_default_config()
