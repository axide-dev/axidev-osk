--- Window helpers built only from `axidev_osk` primitives.
--
-- Library state lives under `std.ghosted.<window id>`. Ghosting fades a window
-- and lets clicks pass through it except on the Ghost button. The flag is the
-- only source: a ghostable window binds its `opacity` with `ghost_opacity` and
-- its `input_blocked` with `ghost_blocked`, so a rebuilt window comes back in
-- the right state on its own.
--
-- The engine reports title-bar drags, resize-grip drags, and finished dwells
-- without acting on them; `on_dragged`, `on_resize_dragged`, and
-- `on_dwell_completed` give them their usual meaning, and `std.with_handlers`
-- installs them.

local axidev_osk = require("axidev_osk")
local styles = require("axidev_osk.std.styles")

local M = {}

M.GHOST_OPACITY = 0.01

--- The library's window variables, merged under `std` by `std.with_state`.
M.STATE = { ghosted = axidev_osk.var(axidev_osk.map_of("boolean")) }

function M.visible(state, window)
	return axidev_osk.read(state, { "windows", window, "visible" }) or false
end

function M.minimized(state, window)
	return axidev_osk.read(state, { "windows", window, "minimized" }) or false
end

function M.ghosted(state, window)
	return axidev_osk.read(state, { "std", "ghosted", window }) or false
end

--- A window `opacity` binding: almost transparent while ghosted, otherwise `opacity`, a number or a binding.
function M.ghost_opacity(window, opacity)
	return function(state)
		if M.ghosted(state, window) then
			return M.GHOST_OPACITY
		end
		return styles.resolve(opacity, state)
	end
end

--- A window `input_blocked` binding: clicks pass through while ghosted.
function M.ghost_blocked(window)
	return function(state)
		return M.ghosted(state, window)
	end
end

function M.ghost(window)
	return { axidev_osk.state.set({ "std", "ghosted", window }, true) }
end

function M.unghost(window)
	return { axidev_osk.state.set({ "std", "ghosted", window }, nil) }
end

--- Show a window, bringing it back from ghost first.
function M.reveal(state, window)
	local actions = M.ghosted(state, window) and M.unghost(window) or {}
	actions[#actions + 1] = axidev_osk.window.show(window)
	return actions
end

--- Hide a window on screen, or reveal a hidden or minimized one.
function M.toggle(state, window)
	if M.visible(state, window) and not M.minimized(state, window) then
		return { axidev_osk.window.hide(window) }
	end
	return M.reveal(state, window)
end

--- A button that ghosts `window` and unghosts it when pressed again; it takes clicks while ghosted.
function M.ghost_button(window, opts)
	local defaults = {
		id = "ghost:" .. window,
		label = "Ghost",
		passes_input_block = true,
		on_press = function(ctx)
			if M.ghosted(ctx.state, window) then
				return M.unghost(window)
			end
			return M.ghost(window)
		end,
	}
	return axidev_osk.button(axidev_osk.merge(defaults, opts))
end

--- Bring a ghosted window back, otherwise toggle it.
function M.corner_toggle(state, window)
	if M.ghosted(state, window) then
		return M.reveal(state, window)
	end
	return M.toggle(state, window)
end

--- Move a window by as much as its title bar was dragged with the left mouse button.
function M.on_dragged(_, event)
	if event.button ~= "left" then
		return {}
	end
	return { axidev_osk.window.move_by(event.window, event.dx, event.dy) }
end

--- Resize a window by as much as its resize grip was dragged with the left mouse button.
function M.on_resize_dragged(_, event)
	if event.button ~= "left" then
		return {}
	end
	return { axidev_osk.window.resize_by(event.window, event.dx, event.dy) }
end

--- Left-click where the pointer came to rest.
function M.on_dwell_completed(_, event)
	return { axidev_osk.window.click(event.window, event.x, event.y) }
end

return M
