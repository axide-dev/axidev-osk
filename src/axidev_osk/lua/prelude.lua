--- The Lua side of the bridge, run once in each new Lua state before any config.
--
-- The engine passes the functions it offers Lua, and gets back the ones it
-- needs to look at Lua values and make new ones.

local engine = ...

-- What each Lua value made for an engine object stands for, by that value.
local originals = setmetatable({}, { __mode = "k" })
local list_marker = { __name = "list" }
local null = setmetatable({}, {
	__name = "null",
	__tostring = function()
		return "null"
	end,
})

local state_view = {
	__name = "state",
	__index = function(view, name)
		return engine.read_state(originals[view], name)
	end,
	__newindex = function()
		error("State is read only; return axidev_osk.state.set(path, value) from a callback", 2)
	end,
	__len = function(view)
		return #engine.state_names(originals[view])
	end,
	__pairs = function(view)
		local names, index = engine.state_names(originals[view]), 0
		return function()
			index = index + 1
			local name = names[index]
			if name ~= nil then
				return name, view[name]
			end
		end
	end,
}

local function mark_list(items)
	return setmetatable(items, list_marker)
end

local function load_text(source, name)
	local chunk, problem = load(source, "@" .. name, "t")
	if chunk == nil then
		error(problem, 0)
	end
	return chunk
end

package.preload["axidev_osk.values"] = function()
	return { null = null, list = mark_list }
end

-- Modules come from the folders the engine searches, whose paths may hold characters Lua's own file functions refuse.
package.path, package.cpath = "", ""
package.searchers = {
	package.searchers[1],
	function(module)
		local source, name = engine.find_module(module)
		if source == nil then
			return name
		end
		return load_text(source, name), name
	end,
}

-- Standard output may carry the messages of `stdio`.
function print(...)
	local parts = table.pack(...)
	for index = 1, parts.n do
		parts[index] = tostring(parts[index])
	end
	engine.log(table.concat(parts, "\t"))
end

python, package.loaded.python = nil, nil

return {
	--- Say what a table stands for: "original" and the engine's object, "null", "list", or "table".
	describe = function(value)
		local original = originals[value]
		if original ~= nil then
			return "original", original
		end
		if value == null then
			return "null"
		end
		return getmetatable(value) == list_marker and "list" or "table"
	end,
	new_state_view = function(original)
		local view = setmetatable({}, state_view)
		originals[view] = original
		return view
	end,
	new_context = function(original, state)
		local context = { state = state }
		originals[context] = original
		return context
	end,
	new_table = function()
		return {}
	end,
	null = null,
	mark_list = mark_list,
	load = load_text,
}
