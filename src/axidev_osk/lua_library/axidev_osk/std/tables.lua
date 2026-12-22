--- Small table and number helpers the rest of the library shares.

local null = require("axidev_osk.values").null

local M = {}

--- Add every item of each following list to the end of `list`, and return it.
function M.extend(list, ...)
	for _, items in ipairs({ ... }) do
		for _, item in ipairs(items) do
			list[#list + 1] = item
		end
	end
	return list
end

--- A list of what `transform(item, index)` gives for each item.
function M.map(list, transform)
	local result = {}
	for index, item in ipairs(list) do
		result[index] = transform(item, index)
	end
	return result
end

function M.contains(list, wanted)
	for _, item in ipairs(list or {}) do
		if item == wanted then
			return true
		end
	end
	return false
end

--- The keys of a map, sorted.
function M.sorted_keys(map)
	local keys = {}
	for key in pairs(map or {}) do
		keys[#keys + 1] = key
	end
	table.sort(keys)
	return keys
end

--- `map` without the fields `names` lists.
function M.without(map, names)
	local kept = {}
	for key, value in pairs(map or {}) do
		if not M.contains(names, key) then
			kept[key] = value
		end
	end
	return kept
end

--- The fields of an `opts` table that hold a value, for a helper that reads one instead of merging it.
--
-- `axidev_osk.null` takes a field away, so the helper then uses its default.
function M.given(opts)
	local fields = {}
	for key, value in pairs(opts or {}) do
		if value ~= null then
			fields[key] = value
		end
	end
	return fields
end

--- Whether `map` holds nothing; it may be a map read from state.
function M.is_empty(map)
	for _ in pairs(map or {}) do
		return false
	end
	return true
end

--- The nearest integer, a half going to the even one.
function M.round(value)
	return math.tointeger(tonumber(("%.0f"):format(value)))
end

--- Return a helper's named options, rejecting a name it does not take and a required one left out.
--
-- `required` and `optional` list the names `helper` takes.
function M.options(helper, given, required, optional)
	given = given or {}
	for _, name in ipairs(M.sorted_keys(given)) do
		if not M.contains(required, name) and not M.contains(optional, name) then
			error(("%s has no option %s"):format(helper, name), 3)
		end
	end
	for _, name in ipairs(required) do
		if given[name] == nil then
			error(("%s needs the option %s"):format(helper, name), 3)
		end
	end
	return given
end

return M
