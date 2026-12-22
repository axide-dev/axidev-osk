--- Reading what the launch said about where and how the keyboard runs.
--
-- `app.context` holds the entries given with `--context` or
-- `AXIDEV_OSK_CONTEXT`, in order. The engine gives them no meaning. Login
-- screens give `login` and lock screens give `lock`; any other entry, such as
-- `no-ghost` or `theme=dark`, is between whoever starts the keyboard and the
-- profile.

local axidev_osk = require("axidev_osk")
local tables = require("axidev_osk.std.tables")

local M = {}

--- Whether `entry` was given, written exactly so.
function M.has(state, entry)
	return tables.contains(axidev_osk.read(state, "app.context"), entry)
end

--- What follows `name=`, from the last entry that gives it, or `nil`.
function M.value(state, name)
	local found = nil
	for _, entry in ipairs(axidev_osk.read(state, "app.context") or {}) do
		local key, given = entry:match("^%s*(.-)%s*=%s*(.-)%s*$")
		if key == name then
			found = given
		end
	end
	return found
end

return M
