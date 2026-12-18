--- Calls to programs that answer, as JSON-RPC 2.0 over `process` messages.
--
-- Start the program with
-- `axidev_osk.process.spawn(argv, tag, { stdio = "json" })`. `request` gives
-- the actions that call one of its methods, and `on` the handlers that bring
-- each answer to the profile's callbacks. Every request ends in exactly one
-- callback: its result, or an error when the program refuses, exits, cannot be
-- reached, or takes too long.
--
-- Library state lives under `std.rpc`: the requests waiting for an answer, by
-- request ID. A profile switch forgets them.

local axidev_osk = require("axidev_osk")
local tables = require("axidev_osk.std.tables")

local M = {}

--- The library's waiting requests, merged under `std` by `std.with_state`.
M.STATE = {
	rpc = axidev_osk.var(axidev_osk.map_of(axidev_osk.record({
		process = axidev_osk.var("string", ""),
		method = axidev_osk.var("string", ""),
	}))),
}

local TIMER = "std.rpc:"

--- A request ID; random, because two requests made before state changes would count to the same number.
local function new_id()
	local parts = {}
	for index = 1, 4 do
		parts[index] = ("%08x"):format(math.random(0, 0xffffffff))
	end
	return table.concat(parts)
end

--- Call `method` of the program tagged `process`; `on` must know both.
--
-- The option `timeout_ms` is how long to wait for the answer, 5000 by default.
function M.request(process, method, params, options)
	options = tables.options("rpc.request", options, {}, { "timeout_ms" })
	local id = new_id()
	return {
		axidev_osk.state.set({ "std", "rpc", id }, { process = process, method = method }),
		axidev_osk.timer.start(TIMER .. id, options.timeout_ms or 5000),
		axidev_osk.process.send(process, { jsonrpc = "2.0", id = id, method = method, params = params }),
	}
end

--- Call `method` without asking for an answer.
function M.notify(process, method, params)
	return { axidev_osk.process.send(process, { jsonrpc = "2.0", method = method, params = params }) }
end

--- Whether the request `id` waits for an answer, from the program tagged `process` when given.
local function waits(ctx, id, process)
	if type(id) ~= "string" then
		return false
	end
	local waiting = axidev_osk.read(ctx.state, { "std", "rpc", id })
	return waiting ~= nil and (process == nil or process == waiting.process)
end

--- Handlers for the `also` of `std.with_handlers` that run `processes[tag][method]`'s callbacks.
--
-- `on_result` receives `{ process, method, result }`. `on_error` receives
-- `{ process, method, reason, message }`, where `reason` is `refused`,
-- `exited`, `not_sent`, or `timeout`, and a refusal also has the program's
-- `code`.
function M.on(processes)
	local function finish(ctx, id, field, outcome)
		local waiting = ctx.state.std.rpc[id]
		local process, method = waiting.process, waiting.method
		local callback = processes[process][method][field]
		return tables.extend({
			axidev_osk.state.set({ "std", "rpc", id }, nil),
			axidev_osk.timer.cancel(TIMER .. id),
		}, callback(ctx, axidev_osk.merge({ process = process, method = method }, outcome)) or {})
	end

	local function fail(ctx, id, reason, message)
		return finish(ctx, id, "on_error", { reason = reason, message = message })
	end

	local function on_received(ctx, event)
		local message = event.message
		if type(message) ~= "table" or not waits(ctx, message.id, event.tag) then
			return {}
		end
		local refusal = message.error
		if refusal == nil or message.result ~= nil then
			return finish(ctx, message.id, "on_result", { result = message.result })
		end
		if type(refusal) ~= "table" then
			return {}
		end
		return finish(
			ctx,
			message.id,
			"on_error",
			{ reason = "refused", message = tostring(refusal.message or ""), code = refusal.code }
		)
	end

	local function on_exited(ctx, event)
		local why = event.error or ("The program ended with code %s"):format(event.code)
		local actions = {}
		-- State gives its entries in the order they were added, so answers come in the order of the requests.
		for id in pairs(ctx.state.std.rpc) do
			if waits(ctx, id, event.tag) then
				tables.extend(actions, fail(ctx, id, "exited", why))
			end
		end
		return actions
	end

	local function on_fired(ctx, event)
		if event.id:sub(1, #TIMER) ~= TIMER then
			return {}
		end
		local id = event.id:sub(#TIMER + 1)
		if not waits(ctx, id) then
			return {}
		end
		return fail(ctx, id, "timeout", "The program did not answer in time")
	end

	local function on_failed(ctx, event)
		local message = event.arguments.message
		if event.action ~= "process.send" or type(message) ~= "table" or not waits(ctx, message.id) then
			return {}
		end
		return fail(ctx, message.id, "not_sent", event.message)
	end

	return {
		["process.received"] = on_received,
		["process.exited"] = on_exited,
		["timer.fired"] = on_fired,
		["action.failed"] = on_failed,
	}
end

return M
