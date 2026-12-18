--- Pointer-locator colors built only from `axidev_osk` primitives.
--
-- The engine's `pointer_locator` attachment glows each button in its
-- `locator_color`, and in the attachment's `gap_color` between buttons.
-- `colored` gives a set of buttons the standard pattern: keys alternate warm
-- and cool hues like a checkerboard, and nearby keys of the same temperature
-- get different hues, so the glow shows which key the pointer is on.
--
-- The pattern follows where the keys really are on screen. `colored` turns on
-- `report_geometry` for its buttons and binds each one's color to
-- `std.locator.<node id>`; `on` gives the handlers that fill those colors. Qt
-- places the keys one by one, so each placement only restarts the
-- `std.locator` timer, and the colors are computed once when it fires.
--
-- Library state lives under `std.locator`: each colored node's color, by node
-- ID.

local axidev_osk = require("axidev_osk")
local tables = require("axidev_osk.std.tables")

local M = {}

--- The pattern's defaults, which the `opts` of `on` and `palette` override field by field.
--
-- `warm` and `cool` give where each temperature's hues start on the hue wheel
-- and how far they span, in degrees. Keys closer than `nearby_sizes` typical
-- key sizes count as nearby and get different hues.
M.PALETTE = { warm = { 330.0, 90.0 }, cool = { 150.0, 120.0 }, nearby_sizes = 2.25 }

--- The timer that gathers one layout's geometry reports into one coloring.
M.TIMER = "std.locator"

--- The library's locator variables, merged under `std` by `std.with_state`.
M.STATE = { locator = axidev_osk.var(axidev_osk.map_of("string")) }

--- Return `nodes` reporting their geometry, each glowing the color `on` gives it.
--
-- `opts` fields replace the fields this sets on every node.
function M.colored(nodes, opts)
	return tables.map(nodes, function(node)
		local reported = axidev_osk.merge(node, {
			report_geometry = true,
			locator_color = function(state)
				return axidev_osk.read(state, { "std", "locator", node.id })
			end,
		})
		return axidev_osk.merge(reported, opts)
	end)
end

--- The handlers that color `nodes` from their reported geometry; pass them to `std.with_handlers`.
--
-- `opts` overrides fields of `PALETTE`.
function M.on(nodes, opts)
	local ids = tables.map(nodes, function(node)
		return node.id
	end)
	local members = {}
	for _, id in ipairs(ids) do
		members[id] = true
	end

	local function on_geometry_changed(_, event)
		if not members[event.node] then
			return {}
		end
		return { axidev_osk.timer.start(M.TIMER, 0) }
	end

	local function on_timer_fired(ctx, event)
		if event.id ~= M.TIMER then
			return {}
		end
		local placed, rects = {}, {}
		for _, id in ipairs(ids) do
			local position = axidev_osk.read(ctx.state, { "nodes", id, "position" })
			local size = axidev_osk.read(ctx.state, { "nodes", id, "size" })
			if position ~= nil and size ~= nil and size.width > 0 and size.height > 0 then
				placed[#placed + 1] = id
				rects[#rects + 1] = { x = position.x, y = position.y, width = size.width, height = size.height }
			end
		end
		local colors = {}
		for index, color in ipairs(M.palette(rects, opts)) do
			colors[placed[index]] = color
		end
		return { axidev_osk.state.set({ "std", "locator" }, colors) }
	end

	return { ["node.geometry_changed"] = on_geometry_changed, ["timer.fired"] = on_timer_fired }
end

local function center(box)
	return (2 * box.x + box.width - 1) // 2, (2 * box.y + box.height - 1) // 2
end

--- The median of each box's shorter side.
local function typical_size(boxes)
	local sizes = tables.map(boxes, function(box)
		return math.min(box.width, box.height)
	end)
	table.sort(sizes)
	local middle = #sizes // 2
	if #sizes % 2 == 1 then
		return sizes[middle + 1]
	end
	return (sizes[middle] + sizes[middle + 1]) / 2
end

--- For each box, the set of the boxes at most `distance` away.
local function nearby(boxes, distance)
	local neighbors = tables.map(boxes, function()
		return {}
	end)
	for index, box in ipairs(boxes) do
		for other_index = 1, index - 1 do
			local other = boxes[other_index]
			local horizontal = math.max(box.x - (other.x + other.width - 1), other.x - (box.x + box.width - 1), 0)
			local vertical = math.max(box.y - (other.y + other.height - 1), other.y - (box.y + box.height - 1), 0)
			if horizontal ^ 2 + vertical ^ 2 <= distance ^ 2 then
				neighbors[index][other_index] = true
				neighbors[other_index][index] = true
			end
		end
	end
	return neighbors
end

--- For each box, whether it is cool: boxes alternate along each row, and rows start alternately.
local function checkerboard(boxes, typical)
	local rows = {}
	for index, box in ipairs(boxes) do
		local row = rows[#rows]
		local _, y = center(box)
		local _, row_y = center(row and boxes[row[1]] or box)
		if row == nil or math.abs(y - row_y) > typical / 2 then
			rows[#rows + 1] = { index }
		else
			row[#row + 1] = index
		end
	end
	local cool = {}
	for row_index, row in ipairs(rows) do
		table.sort(row, function(a, b)
			local a_x, b_x = center(boxes[a]), center(boxes[b])
			if a_x ~= b_x then
				return a_x < b_x
			end
			return a < b
		end)
		for column_index, index in ipairs(row) do
			cool[index] = (row_index + column_index) % 2 == 1
		end
	end
	return cool
end

--- A hue number from 0 for each of `members`, different for neighbors, and how many there are.
--
-- Greedy coloring that picks the most constrained member first (DSATUR).
local function color_graph(members, neighbors)
	local hues, count = {}, 0
	local is_member = {}
	for _, member in ipairs(members) do
		is_member[member] = true
	end

	local function taken_around(member)
		local taken, distinct, degree = {}, 0, 0
		for other in pairs(neighbors[member]) do
			if is_member[other] then
				degree = degree + 1
				local hue = hues[other]
				if hue ~= nil and not taken[hue] then
					taken[hue] = true
					distinct = distinct + 1
				end
			end
		end
		return taken, distinct, degree
	end

	for _ = 1, #members do
		local chosen, chosen_taken, most_distinct, most_degree
		for _, member in ipairs(members) do
			if hues[member] == nil then
				local taken, distinct, degree = taken_around(member)
				if
					chosen == nil
					or distinct > most_distinct
					or (distinct == most_distinct and degree > most_degree)
				then
					chosen, chosen_taken, most_distinct, most_degree = member, taken, distinct, degree
				end
			end
		end
		local hue = 0
		while chosen_taken[hue] do
			hue = hue + 1
		end
		hues[chosen] = hue
		count = math.max(count, hue + 1)
	end
	return hues, count
end

--- The `#rrggbb` color of a fully saturated `hue`, in degrees, at brightness `value`.
local function color_name(hue, value)
	local sector = hue / 360 * 6
	local index = math.floor(sector)
	local fraction = sector - index
	local rising, falling = value * (1 - (1 - fraction)), value * (1 - fraction)
	local channels = ({
		[0] = { value, rising, 0 },
		{ falling, value, 0 },
		{ 0, value, rising },
		{ 0, falling, value },
		{ rising, 0, value },
		{ value, 0, falling },
	})[index % 6]
	local name = "#"
	for _, channel in ipairs(channels) do
		-- Halves round up, as Qt rounds a color channel.
		name = name .. ("%02x"):format(math.floor(channel * 255 + 0.5))
	end
	return name
end

--- One `#rrggbb` color for each rectangle (`x`, `y`, `width`, `height`, in whole pixels).
--
-- `opts` overrides fields of `PALETTE`.
--
-- Rectangles alternate between warm and cool hues by row and position in their
-- row; within each temperature, nearby rectangles get different hues. The same
-- rectangles always get the same colors, in whatever order they come. Edges
-- and centers follow whole-pixel rules: a rectangle's last pixel is
-- `x + width - 1`, and its center is rounded down.
function M.palette(rects, opts)
	if #rects == 0 then
		return {}
	end
	local options = axidev_osk.merge(M.PALETTE, opts)
	-- Colored from the top left, so the colors do not depend on the order the rectangles come in.
	local order = tables.map(rects, function(_, index)
		return index
	end)
	table.sort(order, function(a, b)
		local a_x, a_y = center(rects[a])
		local b_x, b_y = center(rects[b])
		if a_y ~= b_y then
			return a_y < b_y
		end
		if a_x ~= b_x then
			return a_x < b_x
		end
		return a < b
	end)
	local boxes = tables.map(order, function(index)
		return rects[index]
	end)
	local typical = typical_size(boxes)
	local neighbors = nearby(boxes, typical * options.nearby_sizes)
	local is_cool = checkerboard(boxes, typical)
	local colors = {}
	for _, cool in ipairs({ false, true }) do
		local start, span = table.unpack(cool and options.cool or options.warm)
		local members = {}
		for index = 1, #boxes do
			if is_cool[index] == cool then
				members[#members + 1] = index
			end
		end
		local hues, count = color_graph(members, neighbors)
		for _, member in ipairs(members) do
			local hue = hues[member]
			colors[order[member]] = color_name((start + span * hue / count) % 360, hue % 2 == 0 and 1.0 or 0.7)
		end
	end
	return colors
end

return M
