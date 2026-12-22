--- A wheel keyboard: board positions reached by picking slices of an ellipse.
--
-- The wheel is an `axidev_osk.canvas` that reports its size; every slice is a
-- button whose `shape` binding draws its wedge of the ellipse filling that
-- size, so the wheel stretches with its window. Slices are numbered clockwise
-- from 0, the one on top. A map is a list with one item per slice, from slice
-- 0. An item is a board position (`std.board`), which sends that position's
-- key from the active layout, a nested list, which opens as a menu of its own,
-- or `false` for an empty slice. Picking a key returns to the top unless the
-- wheel is set to stay in its menu.
--
-- The center is a ring of four segments: Back goes up one menu, Stay latches
-- the wheel to keep its menu open after a key, Top goes back to the top menu,
-- and Release lets go of every latched modifier.
--
-- Library state lives under `std`:
--
-- - `std.wheels.<wheel id>`: the menu path the wheel has open, a list of slice
--   numbers.
-- - `std.wheel_stays.<wheel id>`: whether picking a key keeps that menu open.

local axidev_osk = require("axidev_osk")
local keys = require("axidev_osk.std.keys")
local styles = require("axidev_osk.std.styles")
local tables = require("axidev_osk.std.tables")

local M = {}

M.SLICES = 10

--- The library's wheel variables, merged under `std` by `std.with_state`.
M.STATE = {
	wheels = axidev_osk.var(axidev_osk.map_of(axidev_osk.list_of("integer"))),
	wheel_stays = axidev_osk.var(axidev_osk.map_of("boolean")),
}

--- Corners along each outer arc; inner arcs and the center take fewer or more in proportion.
M.ARC_CORNERS = 24

--- The center's segments, clockwise from the top.
M.CENTER = { "back", "stay", "top", "release" }

--- Slices clockwise from the one on the left, so a row of keys reads left to right.
local function row_order(slices)
	local order = {}
	for step = 0, slices - 1 do
		order[step + 1] = (slices * 3 // 4 + step) % slices
	end
	return order
end

--- A menu of `slices` slices, 10 by default, with `items` by slice number; other slices stay empty.
function M.menu(items, slices)
	local tree = {}
	for index = 0, (slices or M.SLICES) - 1 do
		tree[index + 1] = items[index] or false
	end
	return tree
end

--- A menu holding a row of keys left to right, clockwise from the slice on the left.
function M.row(positions, slices)
	local items = {}
	for index, slice in ipairs(row_order(slices or M.SLICES)) do
		items[slice] = positions[index]
	end
	return M.menu(items, slices)
end

--- The first `count` positions `prefix` numbers with two digits, as a row.
local function numbered_row(prefix, count)
	local positions = {}
	for number = 1, count do
		positions[number] = ("%s%02d"):format(prefix, number)
	end
	return M.row(positions)
end

--- The bundled map of the `std.board.TKL` positions on a 10-slice wheel.
M.TKL = M.menu({
	-- Up: the digits.
	[0] = numbered_row("AE", 10),
	-- Upper right: the other symbols, Tab, and Enter.
	[1] = M.row({ "TLDE", "AE11", "AE12", "AD11", "AD12", "LSGT", "AC11", "TAB", "RTRN" }),
	-- Right: arrows point their own way; Ins, Home, and PgUp run across the top.
	[2] = M.menu({
		[0] = "UP",
		[1] = "PGUP",
		[2] = "DELE",
		[3] = "RGHT",
		[4] = "PGDN",
		[5] = "DOWN",
		[6] = "END",
		[7] = "LEFT",
		[8] = "INS",
		[9] = "HOME",
	}),
	-- Escape, the function keys in fours, and the rare keys.
	[3] = M.menu({
		[7] = "ESC",
		[8] = M.row({ "FK01", "FK02", "FK03", "FK04" }),
		[9] = M.row({ "FK05", "FK06", "FK07", "FK08" }),
		[0] = M.row({ "FK09", "FK10", "FK11", "FK12" }),
		[1] = M.row({ "PRSC", "SCLK", "PAUS" }),
		[2] = "CAPS",
		[3] = "MENU",
	}),
	[4] = "BKSP",
	-- Down: Space, like the bar under the board.
	[5] = "SPCE",
	[6] = M.row({ "LFSH", "LCTL", "LWIN", "LALT", "RALT", "RWIN", "RCTL", "RTSH" }),
	-- Left, top to bottom: the board's three letter rows.
	[7] = numbered_row("AB", 10),
	[8] = numbered_row("AC", 10),
	[9] = numbered_row("AD", 10),
})

--- Reject a menu with another slice count than the top level, or an item no slice can show.
local function check_tree(tree, slices, path)
	local where = #path > 0 and ("wheel menu {%s}"):format(table.concat(path, ", ")) or "wheel tree"
	if #tree ~= slices then
		error(("%s has %d slices; every menu needs %d, like the top level"):format(where, #tree, slices), 0)
	end
	for index, item in ipairs(tree) do
		if type(item) == "table" then
			check_tree(item, slices, tables.extend({}, path, { index - 1 }))
		elseif item and type(item) ~= "string" then
			error(
				("%s slice %d must be a position, a menu, or false, not a %s"):format(where, index - 1, type(item)),
				0
			)
		end
	end
end

--- Every position under a menu, in the left-to-right order `row` places them.
local function positions_in(tree)
	local found = {}
	for _, slice in ipairs(row_order(#tree)) do
		local item = tree[slice + 1]
		if type(item) == "string" then
			found[#found + 1] = item
		elseif type(item) == "table" then
			tables.extend(found, positions_in(item))
		end
	end
	return found
end

--- A button from `defaults` with `opts` merged last and its `style` added to `style`.
local function styled_button(defaults, style, opts)
	local fields = axidev_osk.merge(defaults, tables.without(opts, { "style" }))
	fields.style = styles.merge_style(style, opts and opts.style)
	return axidev_osk.button(fields)
end

--- An `axidev_osk.canvas` whose slices walk `tree`; `opts` overrides any canvas field.
--
-- `layouts` and the `layout` binding give each position its entry, as for
-- `keys.at`. A key slice behaves exactly like that key's button
-- (`keys.behavior`): pressing sends it down and holding repeats it, and a
-- modifier latches until it is picked again. Releasing a key slice returns to
-- the top unless Stay is on; releasing a menu slice opens it.
--
-- Every option may be left out. The center's radii are `inner` times the
-- wheel's (0.25), and `spacing` pixels separate every part (0). Until the
-- canvas first reports its size, the shapes fit its minimum size. `center`
-- maps a segment name of `CENTER` to fields that override that segment's
-- button, such as its `label`; `slice_opts` overrides fields of every slice's
-- button; and `key_opts` is the `opts` every key's behavior is built with, such
-- as a modifier's `mode` (`keys.behavior`). A `style` in `center` or
-- `slice_opts` adds to the wheel's own (`styles.merge_style`).
--
-- Fails when a menu of `tree` has another number of slices than its top level,
-- or an item that is not a position, a menu, or `false`; when `center` names
-- no segment of `CENTER`; or when `opts` turns `report_geometry` off, since
-- the wheel fits its shapes to the size the canvas reports.
function M.wheel(wheel_id, tree, layouts, layout, opts, options)
	options = tables.options("wheel.wheel", options, {}, { "inner", "spacing", "center", "slice_opts", "key_opts" })
	local inner, spacing = options.inner or 0.25, options.spacing or 0
	local center = options.center or {}
	local path_var = { "std", "wheels", wheel_id }
	local stay_var = { "std", "wheel_stays", wheel_id }
	local fields = axidev_osk.merge({ id = wheel_id, report_geometry = true }, opts)
	if fields.report_geometry ~= true then
		error(("wheel '%s' needs report_geometry: its shapes follow the canvas's reported size"):format(wheel_id), 2)
	end
	local given = tables.given(fields)
	local size_var = { "nodes", fields.id, "size" }
	local slices = #tree
	check_tree(tree, slices, {})

	--- The wheel's radii, from its reported size or its minimum size before the first report.
	local function ellipse(state)
		local size = axidev_osk.read(state, size_var)
		if size ~= nil then
			return math.max(size.width, 1) / 2, math.max(size.height, 1) / 2
		end
		return math.max(styles.resolve(given.min_width or 0, state), 1) / 2,
			math.max(styles.resolve(given.min_height or 0, state), 1) / 2
	end

	local function path(state)
		return axidev_osk.read(state, path_var) or {}
	end

	local function stays(state)
		return axidev_osk.read(state, stay_var) or false
	end

	--- What slice `index` of the open menu holds: a position, a menu, or `false`.
	local function item(state, index)
		local node = tree
		for _, step in ipairs(tables.extend({}, path(state), { index })) do
			node = type(node) == "table" and node[step + 1] or false
		end
		return node
	end

	local value, run = keys.on_layout(positions_in(tree), layouts, layout, options.key_opts)

	local function slice_button(index)
		local function field(name, default)
			return function(state)
				local found = item(state, index)
				if type(found) == "string" then
					return value(state, found, name, default)
				end
				if found and name == "label" then
					-- A menu shows every key inside it, spread over its wedge.
					return tables.map(positions_in(found), function(position)
						return value(state, position, "label", "")
					end)
				end
				return default
			end
		end

		local lit = styles.lit({ active = field("active", false), latched = field("latched", false) })
		local style = {
			properties = function(state)
				local found = item(state, index)
				local kind = type(found) == "string" and "key" or found and "menu" or "empty"
				return axidev_osk.merge(lit.properties(state), { wheelItem = kind })
			end,
		}
		return styled_button({
			id = ("%s:slice:%d"):format(wheel_id, index),
			shape = function(state)
				local radius_x, radius_y = ellipse(state)
				return M.wedge(radius_x, radius_y, 1.0, inner, spacing, index, slices)
			end,
			anchor = function(state)
				local radius_x, radius_y = ellipse(state)
				return M.middle(radius_x, radius_y, 1.0, inner, index, slices)
			end,
			label = field("label", ""),
			on_press = function(ctx, event)
				local found = item(ctx.state, index)
				return type(found) == "string" and run(ctx, event, found, "on_press") or {}
			end,
			on_release = function(ctx, event)
				local found = item(ctx.state, index)
				if type(found) == "table" then
					return { axidev_osk.state.set(path_var, tables.extend({}, path(ctx.state), { index })) }
				end
				if not found then
					return {}
				end
				local actions = tables.extend({}, run(ctx, event, found, "on_release"))
				if not stays(ctx.state) then
					actions[#actions + 1] = axidev_osk.state.set(path_var, nil)
				end
				return actions
			end,
		}, style, options.slice_opts)
	end

	local function in_menu(state)
		return #path(state) > 0
	end

	local segments = {
		back = {
			label = "Back",
			enabled = in_menu,
			on_release = function(ctx)
				local up = tables.extend({}, path(ctx.state))
				up[#up] = nil
				if #up == 0 then
					up = nil
				end
				return { axidev_osk.state.set(path_var, up) }
			end,
		},
		stay = {
			label = "Stay",
			latched = stays,
			on_release = function(ctx)
				return { axidev_osk.state.set(stay_var, not stays(ctx.state)) }
			end,
		},
		top = {
			label = "Top",
			enabled = in_menu,
			on_release = function()
				return { axidev_osk.state.set(path_var, nil) }
			end,
		},
		release = {
			label = "Release",
			enabled = keys.any_modifier_latched,
			on_release = function(ctx)
				return keys.release_modifiers(ctx.state)
			end,
		},
	}
	for _, name in ipairs(tables.sorted_keys(center)) do
		if segments[name] == nil then
			error(("wheel center has no segment %s; its segments are %s"):format(name, table.concat(M.CENTER, ", ")), 2)
		end
	end

	local function center_button(name, number)
		local index = number - 1
		local segment = segments[name]
		local lit = styles.lit({ latched = segment.latched })
		local defaults = axidev_osk.merge(tables.without(segment, { "latched" }), {
			id = ("%s:center:%s"):format(wheel_id, name),
			shape = function(state)
				local radius_x, radius_y = ellipse(state)
				return M.wedge(radius_x, radius_y, inner, 0.0, spacing, index, #M.CENTER)
			end,
			anchor = function(state)
				local radius_x, radius_y = ellipse(state)
				return M.middle(radius_x, radius_y, inner, 0.0, index, #M.CENTER)
			end,
		})
		local style = {
			properties = function(state)
				return axidev_osk.merge(lit.properties(state), { wheelItem = "center", wheelCenter = name })
			end,
		}
		return styled_button(defaults, style, center[name])
	end

	local children = {}
	for index = 0, slices - 1 do
		children[index + 1] = slice_button(index)
	end
	tables.extend(children, tables.map(M.CENTER, center_button))
	return axidev_osk.canvas(axidev_osk.merge(fields, { children = children }))
end

--- A slice side: the line from the center toward `edge` on the ellipse, moved `gap` toward `mid_angle`.
--
-- Returns a point on the line and its direction, both relative to the center.
-- Angles run clockwise from the top, and y grows downward as on screen.
local function side(radius_x, radius_y, mid_angle, edge, gap)
	local along_x, along_y = radius_x * math.sin(edge), -radius_y * math.cos(edge)
	local length = math.sqrt(along_x * along_x + along_y * along_y)
	along_x, along_y = along_x / length, along_y / length
	local normal_x, normal_y = -along_y, along_x
	if normal_x * math.sin(mid_angle) * radius_x - normal_y * math.cos(mid_angle) * radius_y < 0 then
		normal_x, normal_y = -normal_x, -normal_y
	end
	return { x = normal_x * gap, y = normal_y * gap, along_x = along_x, along_y = along_y }
end

--- Where the ray `from` leaves the ellipse with `radii` around the center.
local function meet(radii, from)
	local a = (from.along_x / radii.x) ^ 2 + (from.along_y / radii.y) ^ 2
	local b = 2 * (from.x * from.along_x / radii.x ^ 2 + from.y * from.along_y / radii.y ^ 2)
	local c = (from.x / radii.x) ^ 2 + (from.y / radii.y) ^ 2 - 1
	local distance = (-b + math.sqrt(math.max(0.0, b * b - 4 * a * c))) / (2 * a)
	return { x = from.x + from.along_x * distance, y = from.y + from.along_y * distance }
end

--- Corners along the ellipse with `radii` clockwise from the point `first` to `last`.
local function arc(radii, first, last, steps)
	local start = math.atan(first.x / radii.x, -first.y / radii.y)
	local finish = math.atan(last.x / radii.x, -last.y / radii.y)
	while finish < start do
		finish = finish + 2 * math.pi
	end
	local corners = {}
	for step = 0, steps do
		local turn = start + (finish - start) * step / steps
		corners[step + 1] = { radii.x * math.sin(turn), -radii.y * math.cos(turn) }
	end
	return corners
end

--- Slice `index` of `slices` of the ring between `inner` and `outer` times the ellipse with radii `radius_x` and `radius_y`.
--
-- Slice 0 is on top and they are numbered clockwise; the corners are canvas
-- pixels. Each side sits `spacing / 2` pixels inside the line between the
-- slice and its neighbour, so neighbours stay `spacing` apart. A ring inside
-- another (`outer` below 1) stays `spacing / 2` pixels inside it, and one
-- reaching the middle (`inner` of 0) keeps a hole just large enough for its
-- sides to meet its inner arc.
function M.wedge(radius_x, radius_y, outer, inner, spacing, index, slices)
	local gap = spacing / 2
	local mid_angle = index * 2 * math.pi / slices
	local half = math.pi / slices
	local rim_gap = outer < 1 and gap or 0.0
	-- Kept above zero, since a rim is divided by; only a wheel narrower than its gaps comes near.
	local rim = { x = math.max(radius_x * outer - rim_gap, 0.01), y = math.max(radius_y * outer - rim_gap, 0.01) }
	-- Two sides `gap` inside their lines cross `gap / sin(half)` from the middle.
	local least = half < math.pi / 2 and gap / math.sin(half) + 1 or gap + 1
	-- A wheel only a few pixels across leaves no room for the gaps; the hole then takes half the rim, so the slice stays whole.
	local hole = {
		x = math.min(math.max(radius_x * inner + gap, least), rim.x / 2),
		y = math.min(math.max(radius_y * inner + gap, least), rim.y / 2),
	}
	local before = side(radius_x, radius_y, mid_angle, mid_angle - half, gap)
	local after = side(radius_x, radius_y, mid_angle, mid_angle + half, gap)
	local reach = M.ARC_CORNERS * M.SLICES / slices
	local corners = arc(rim, meet(rim, before), meet(rim, after), math.max(2, tables.round(reach * outer)))
	local inside = arc(hole, meet(hole, before), meet(hole, after), math.max(2, tables.round(reach * inner)))
	for step = #inside, 1, -1 do
		corners[#corners + 1] = inside[step]
	end
	return tables.map(corners, function(corner)
		return { radius_x + corner[1], radius_y + corner[2] }
	end)
end

--- The point halfway across the ring between `inner` and `outer` along slice `index`'s middle.
function M.middle(radius_x, radius_y, outer, inner, index, slices)
	local turn = index * 2 * math.pi / slices
	local reach = (outer + inner) / 2
	return { radius_x + radius_x * reach * math.sin(turn), radius_y - radius_y * reach * math.cos(turn) }
end

return M
