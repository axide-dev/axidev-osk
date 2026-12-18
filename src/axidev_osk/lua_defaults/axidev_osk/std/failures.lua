--- A notice window that tells the user when a callback, binding, action, or config file failed.
--
-- The engine reports every failure as `callback.failed`, `action.failed`, or
-- `config.failed` and keeps running. `notice_window` builds a hidden prompt
-- window, and `on_callback_failed`, `on_action_failed`, and
-- `on_config_failed` store each different failure once, oldest first, and
-- count how often it happened with `state.add`, so failures queued together
-- all count and a binding that keeps failing adds one line, not hundreds. OK
-- hides the notice and clears what it stored.
--
-- A failure the notice causes is not shown, so it cannot report itself in a
-- loop: a failure of these handlers, of an action the notice sends, or of a
-- callback or binding handling a change to `std.failure` or to the notice
-- window's observed state. `std.with_handlers(on, { failure_notice = true })`
-- adds the handlers; the profile adds the window to its `windows`.
--
-- Library state lives under `std.failure`: `entries` lists every different
-- failure since the last OK, and `counts` maps each to how often it happened.

local axidev_osk = require("axidev_osk")
local context = require("axidev_osk.std.context")
local prompts = require("axidev_osk.std.prompts")
local tables = require("axidev_osk.std.tables")

local M = {}

M.NOTICE = "std:failure-notice"

--- The notice's default advice under the failures; the option `hint` of `notice_window` replaces it.
M.HINT = "Run `axidev-osk check` to find configuration problems before they happen."

--- The library's failure variables, merged under `std` by `std.with_state`.
M.STATE = {
	failure = axidev_osk.var(axidev_osk.record({
		entries = axidev_osk.var(axidev_osk.list_of("string")),
		counts = axidev_osk.var(axidev_osk.map_of("integer")),
	})),
}

local STAGES = { lookup = "looked up", decode = "read", execute = "run" }
local OWN_EVENTS = { "callback.failed", "action.failed", "config.failed" }

local function lines(failure)
	local counts = failure.counts
	local shown = {}
	for _, entry in ipairs(failure.entries) do
		local count = counts[entry] or 0
		local line = count > 1 and ("%s ×%d"):format(entry, count) or entry
		if not tables.contains(shown, line) then
			shown[#shown + 1] = line
		end
	end
	return table.concat(shown, "\n")
end

--- The hidden notice window; `opts` replaces any window field.
--
-- The option `hint` is the advice under the failures, or `false` for none.
function M.notice_window(opts, options)
	options = tables.options("failures.notice_window", options, {}, { "hint" })
	local hint = options.hint
	if hint == nil then
		hint = M.HINT
	end
	return prompts.prompt_window(M.NOTICE, {
		title = "Something failed",
		message = function(state)
			return lines(axidev_osk.read(state, "std.failure"))
		end,
		hint = hint or nil,
		danger = true,
		buttons = {
			prompts.prompt_button(M.NOTICE .. ":ok", "OK", function()
				return { axidev_osk.window.hide(M.NOTICE), axidev_osk.state.set("std.failure", nil) }
			end, { accept = true }),
		},
		opts = opts,
	})
end

--- Whether a failed action was one the notice itself sends.
local function from_notice(arguments)
	local path = arguments.path
	if type(path) == "table" then
		path = table.concat(tables.map(path, tostring), ".")
	end
	return arguments.window == M.NOTICE or path == "std.failure" or (path or ""):find("std.failure.", 1, true) == 1
end

--- Whether a function failed while handling a change to the notice's state or to its window.
local function from_notice_change(during)
	if during == nil or during.event ~= "state.changed" then
		return false
	end
	local path = during.arguments.path
	return (path[1] == "std" and path[2] == "failure") or (path[1] == "windows" and path[2] == M.NOTICE)
end

local function show(ctx, text)
	local actions = {}
	if axidev_osk.read(ctx.state, { "std", "failure", "counts", text }) == nil then
		-- Two reports of a new failure queued together both land here; the list shows the text once.
		actions[1] = axidev_osk.state.append("std.failure.entries", text)
	end
	actions[#actions + 1] = axidev_osk.state.add({ "std", "failure", "counts", text }, 1)
	if not axidev_osk.read(ctx.state, { "windows", M.NOTICE, "visible" }) then
		actions[#actions + 1] = axidev_osk.window.show(M.NOTICE)
	end
	return actions
end

function M.on_callback_failed(ctx, event)
	if tables.contains(OWN_EVENTS, event.source) or from_notice_change(event.during) then
		-- A failing failure handler, or a function that fails on the notice's own change, would report itself forever.
		return {}
	end
	local what = event.kind == "binding" and "A binding" or "A callback"
	return show(ctx, ("%s of %s failed: %s: %s"):format(what, event.source, event.exception_type, event.message))
end

function M.on_action_failed(ctx, event)
	if from_notice(event.arguments) then
		-- Showing the notice failed; showing it again would fail the same way, forever.
		return {}
	end
	local stage = STAGES[event.stage] or event.stage
	return show(
		ctx,
		("The action %s failed while it was %s: %s: %s"):format(
			event.action,
			stage,
			event.exception_type,
			event.message
		)
	)
end

--- Say which config file could not be used; a login or lock screen stays free of the notice.
function M.on_config_failed(ctx, event)
	if context.has(ctx.state, "login") or context.has(ctx.state, "lock") then
		return {}
	end
	return show(
		ctx,
		("The config %s cannot be used, so %s runs instead: %s"):format(event.path, event.used, event.message)
	)
end

return M
