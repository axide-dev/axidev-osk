--- Style helpers built only from `axidev_osk` primitives.

local axidev_osk = require("axidev_osk")
local tables = require("axidev_osk.std.tables")

local M = {}

--- A value, or what a binding returns for `state`.
function M.resolve(value, state)
	if type(value) == "function" then
		return value(state)
	end
	return value
end

--- A button style lit while `active` (its key is down) or `latched` (it holds) is true.
--
-- Each is a boolean or a binding. The style sets the properties the bundled
-- theme targets: `pressed`, `latched`, and `interactionState`, one of `idle`,
-- `pressed`, `latched`, or `latched_pressed`.
function M.lit(options)
	options = options or {}
	local function properties(state)
		local is_active = M.resolve(options.active, state) and true or false
		local is_latched = M.resolve(options.latched, state) and true or false
		local interaction = "idle"
		if is_active and is_latched then
			interaction = "latched_pressed"
		elseif is_active then
			interaction = "pressed"
		elseif is_latched then
			interaction = "latched"
		end
		return { pressed = is_active, latched = is_latched, interactionState = interaction }
	end
	return { properties = properties }
end

--- `base` with `extra` added: a field of `extra` replaces the same field of `base`, except `properties`.
--
-- The two `properties` merge, each a map or a binding, with `extra`'s winning
-- where both set a property, so a profile's style never drops the properties
-- a helper lights its widget with.
function M.merge_style(base, extra)
	local merged = axidev_osk.merge(base, extra)
	local first, second = tables.given(base).properties, tables.given(extra).properties
	if first ~= nil and second ~= nil then
		merged.properties = function(state)
			return axidev_osk.merge(M.resolve(first, state), M.resolve(second, state))
		end
	end
	return merged
end

return M
