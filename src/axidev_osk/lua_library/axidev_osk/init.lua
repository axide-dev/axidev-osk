--- The profile-facing `axidev_osk` surface.
--
-- Everything here builds plain tables. Nothing calls the engine directly.
--
-- - Node builders: `window`, `grid`, `box`, `scroll`, `stack`, `canvas`,
--   `button`, `label`, `spacer`.
-- - Attachment builders: `dwell`, `pointer_locator`, `hot_corners`,
--   `secure_input_panel`.
-- - Action builders grouped by subject: `state`, `keyboard`, `window`,
--   `profile`, `timer`, `process`, `stdio`, `log`, `app`, `linux`.
-- - State declarations: `var` with the types `list_of`, `map_of`, and
--   `record`.
-- - Helpers: `config`, `profile`, `merge`, `read`, `list`, `null`.
--
-- A value field may hold a binding, `function(state) -> value`, which follows
-- state. A callback is `function(ctx, event) -> { actions }`: what happens
-- when an event arrives.
--
-- The state a function receives is read only and looked up as it is read:
-- `pairs` and `#` work on it, `next` does not.

local values = require("axidev_osk.values")

local M = {}

--- What stands for no value where `nil` cannot: a field an `opts` table takes
-- away from a helper's defaults, or a null inside a message.
M.null = values.null

--- Mark `items` as a list, so an empty one is sent to another program as a list and not as a map.
M.list = values.list

local function copy(fields)
	local copied = {}
	for key, value in pairs(fields or {}) do
		copied[key] = value
	end
	return copied
end

--- Build one action table; arguments left `nil` are absent.
function M.action(name, arguments)
	return { action = name, arguments = arguments or {} }
end

--- Return `defaults` with any field from `opts` replacing it; `axidev_osk.null` takes a field away.
function M.merge(defaults, opts)
	local merged = copy(defaults)
	for key, value in pairs(opts or {}) do
		merged[key] = value
	end
	return merged
end

--- Read a state path, returning `nil` when any part is absent or is not a map.
--
-- `path` is `"a.b.c"` or `{ "a", "b", "c" }`; use the list form when a
-- segment comes from a name that may contain dots, such as a key or node ID.
function M.read(state, path)
	local value = state
	if type(path) == "string" then
		for segment in path:gmatch("[^.]+") do
			if type(value) ~= "table" then
				return nil
			end
			value = value[segment]
		end
		return value
	end
	for _, segment in ipairs(path) do
		if type(value) ~= "table" then
			return nil
		end
		value = value[segment]
	end
	return value
end

--- Declare a state variable of `var_type`; setting it to `nil` resets it to `default`.
--
-- `var_type` is `"boolean"`, `"integer"`, `"number"`, `"string"`,
-- `list_of(T)`, `map_of(T)`, or `record({...})`. A list or map defaults to
-- empty, and a record takes its default from its fields. With
-- `{ saved = true }` the variable keeps its value when the app starts again.
function M.var(var_type, default, options)
	return { var = var_type, default = default, saved = options and options.saved or nil }
end

function M.list_of(item)
	return { list = item }
end

function M.map_of(item)
	return { map = item }
end

--- A record type whose fields are `var` declarations.
function M.record(fields)
	return { record = fields }
end

--- Build a root config from `active_profile`, `profiles`, and these optional fields:
--
-- - `state`: variables every profile shares, which survive a profile switch
-- - `save_profile`: start with the last profile used, and with
--   `active_profile` only until a switch
-- - `stdio`: exchange one message per line with the program that started the
--   app, as `"json"` or `"text"`: each arrives as `stdio.received`,
--   `stdio.send` answers, and `stdio.closed` tells that no more will come
function M.config(fields)
	return copy(fields)
end

--- `axidev_osk.profile{...}` builds a profile; `axidev_osk.profile.switch(...)` builds an action.
M.profile = setmetatable({}, {
	__call = function(_, fields)
		return copy(fields)
	end,
})

--- Run another profile of the root config once queued work finishes.
function M.profile.switch(profile)
	return M.action("profile.switch", { profile = profile })
end

--- A node table of `kind`; each builder names its own kind, so `fields` cannot replace it.
local function node(kind, fields)
	local built = copy(fields)
	if built.kind ~= nil then
		error(
			("axidev_osk.%s() builds a %s node; use the builder of the kind you want instead of 'kind'"):format(
				kind,
				kind
			),
			3
		)
	end
	built.kind = kind
	return built
end

function M.grid(fields)
	return node("grid", fields)
end

function M.box(fields)
	return node("box", fields)
end

function M.scroll(fields)
	return node("scroll", fields)
end

function M.stack(fields)
	return node("stack", fields)
end

function M.canvas(fields)
	return node("canvas", fields)
end

function M.button(fields)
	return node("button", fields)
end

function M.label(fields)
	return node("label", fields)
end

function M.spacer(fields)
	return node("spacer", fields)
end

--- `axidev_osk.window{...}` builds a window; `axidev_osk.window.show(...)` builds an action.
M.window = setmetatable({}, {
	__call = function(_, fields)
		return copy(fields)
	end,
})

function M.window.show(window)
	return M.action("window.show", { window = window })
end

function M.window.hide(window)
	return M.action("window.hide", { window = window })
end

function M.window.close(window)
	return M.action("window.close", { window = window })
end

function M.window.move_by(window, dx, dy)
	return M.action("window.move_by", { window = window, dx = dx, dy = dy })
end

function M.window.resize_by(window, dx, dy)
	return M.action("window.resize_by", { window = window, dx = dx, dy = dy })
end

--- Put `window`'s top-left corner at the screen point `(x, y)`.
function M.window.move_to(window, x, y)
	return M.action("window.move_to", { window = window, x = x, y = y })
end

function M.window.resize_to(window, width, height)
	return M.action("window.resize_to", { window = window, width = width, height = height })
end

--- Click whatever is under the screen point `(x, y)` in `window` with the mouse `button`, `"left"` by default.
function M.window.click(window, x, y, button)
	return M.action("window.click", { window = window, x = x, y = y, button = button or "left" })
end

function M.dwell(fields)
	return M.merge({ kind = "dwell" }, fields)
end

function M.pointer_locator(fields)
	return M.merge({ kind = "pointer_locator" }, fields)
end

function M.hot_corners(fields)
	return M.merge({ kind = "hot_corners" }, fields)
end

function M.secure_input_panel(fields)
	return M.merge({ kind = "secure_input_panel" }, fields)
end

M.state = {}

--- Set a declared state path (`"a.b"` or `{ "a", "b" }`); `nil` resets it to its default or removes a map entry.
function M.state.set(path, value)
	return M.action("state.set", { path = path, value = value })
end

--- Add `value` to the end of a declared list; appends queued together all land, in order.
function M.state.append(path, value)
	return M.action("state.append", { path = path, value = value })
end

--- Add `amount` to a declared integer or number, or to a map entry that may be absent (counted as 0).
--
-- The value is read when the action runs, so additions queued together all count.
function M.state.add(path, amount)
	return M.action("state.add", { path = path, amount = amount })
end

M.keyboard = {}

--- Hold `key` down with the modifiers `mods`; it repeats unless `repeats` is `false`.
function M.keyboard.down(key, mods, repeats)
	return M.action("keyboard.down", { key = key, mods = mods or {}, ["repeat"] = repeats ~= false })
end

function M.keyboard.up(key)
	return M.action("keyboard.up", { key = key })
end

function M.keyboard.tap(key, mods)
	return M.action("keyboard.tap", { key = key, mods = mods or {} })
end

function M.keyboard.type_text(text)
	return M.action("keyboard.type_text", { text = text })
end

M.timer = {}

--- Post `timer.fired` with `timer_id` after `delay_ms`, and every `delay_ms` while `repeats`.
function M.timer.start(timer_id, delay_ms, repeats)
	return M.action("timer.start", { id = timer_id, delay_ms = delay_ms, ["repeat"] = repeats or false })
end

function M.timer.cancel(timer_id)
	return M.action("timer.cancel", { id = timer_id })
end

M.process = {}

--- Run a program, with the options `detached` and `stdio`.
--
-- `stdio` exchanges one message per line with it, as `"json"` or `"text"`.
-- Each message arrives as `process.received` with the `tag`. Such a program
-- ends with the profile that started it.
function M.process.spawn(argv, tag, options)
	options = options or {}
	return M.action(
		"process.spawn",
		{ argv = argv, tag = tag, detached = options.detached or false, stdio = options.stdio }
	)
end

-- No value is a message too.
local function message_or_null(message)
	if message == nil then
		return M.null
	end
	return message
end

function M.process.send(tag, message)
	return M.action("process.send", { tag = tag, message = message_or_null(message) })
end

function M.process.stop(tag)
	return M.action("process.stop", { tag = tag })
end

M.stdio = {}

function M.stdio.send(message)
	return M.action("stdio.send", { message = message_or_null(message) })
end

M.log = {}

function M.log.info(message)
	return M.action("log.info", { message = message })
end

function M.log.warn(message)
	return M.action("log.warn", { message = message })
end

function M.log.error(message)
	return M.action("log.error", { message = message })
end

M.app = {}

function M.app.quit(exit_code)
	return M.action("app.quit", { exit_code = exit_code or 0 })
end

M.linux = {}

function M.linux.open_permission_setup()
	return M.action("linux.open_permission_setup")
end

return M
