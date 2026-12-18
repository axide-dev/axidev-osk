--- Standard library: keyboard conventions built only from `axidev_osk` primitives.

local M = {
	board = require("axidev_osk.std.board"),
	context = require("axidev_osk.std.context"),
	controls = require("axidev_osk.std.controls"),
	failures = require("axidev_osk.std.failures"),
	keys = require("axidev_osk.std.keys"),
	layouts = require("axidev_osk.std.layouts"),
	locator = require("axidev_osk.std.locator"),
	prompts = require("axidev_osk.std.prompts"),
	rpc = require("axidev_osk.std.rpc"),
	styles = require("axidev_osk.std.styles"),
	themes = require("axidev_osk.std.themes"),
	wheel = require("axidev_osk.std.wheel"),
	windows = require("axidev_osk.std.windows"),
}

local axidev_osk = require("axidev_osk")
local tables = require("axidev_osk.std.tables")

M.lit = M.styles.lit

--- Return a profile `state` map with the library's variables declared under `std`.
function M.with_state(state)
	local merged = axidev_osk.merge(state)
	if merged.std ~= nil then
		error("Profile state cannot declare std; the library declares it", 2)
	end
	merged.std = {}
	for _, module in ipairs({ M.keys, M.windows, M.controls, M.wheel, M.failures, M.locator, M.rpc }) do
		merged.std = axidev_osk.merge(merged.std, module.STATE)
	end
	return merged
end

--- Return a profile `on` table with the event handlers the library needs added.
--
-- The library clears its latches on `keyboard.reset`, moves and resizes a
-- window its title bar or resize grip drags with the left mouse button, and
-- left-clicks where a dwell completes. With the option `failure_notice` it
-- also shows `failures.notice_window` on `callback.failed`, `action.failed`,
-- and `config.failed`; the profile must then have that window. The option
-- `also` lists handler tables some helpers give, such as `locator.on` and
-- `rpc.on`. A profile handler for the same event runs after the library's.
function M.with_handlers(on, options)
	options = tables.options("std.with_handlers", options, {}, { "also", "failure_notice" })
	local own = {
		["keyboard.reset"] = M.keys.on_reset,
		["window.dragged"] = M.windows.on_dragged,
		["window.resize_dragged"] = M.windows.on_resize_dragged,
		["dwell.completed"] = M.windows.on_dwell_completed,
	}
	if options.failure_notice then
		own["callback.failed"] = M.failures.on_callback_failed
		own["action.failed"] = M.failures.on_action_failed
		own["config.failed"] = M.failures.on_config_failed
	end
	local merged = {}
	for _, handlers in ipairs(tables.extend({ own }, options.also or {}, { on or {} })) do
		for event, handler in pairs(handlers) do
			merged[event] = tables.extend(merged[event] or {}, type(handler) == "table" and handler or { handler })
		end
	end
	return merged
end

return M
