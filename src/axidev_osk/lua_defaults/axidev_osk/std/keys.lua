--- Keyboard key builders built only from `axidev_osk` primitives.
--
-- Every key is built from a layout entry (`std.layouts`), and `behavior` says
-- how an entry acts as a key whatever widget shows it: `key`, `letter`,
-- `shifted`, `modifier`, and `lock` build a button for one fixed entry, `at`
-- one for the entry the active layout puts on a board position, and
-- `std.wheel` lends the same behavior to a wheel slice.
--
-- Library state lives under `std`:
--
-- - `std.latched.<latch>`: the output a latched modifier holds down.
-- - `std.one_shot.<latch>`: the output a one-shot modifier adds to the next
--   key press, which holds that real modifier key down around it.
-- - `std.held.<node>`: the one-shot modifiers a key's press held down, by
--   latch, so its release lets go of exactly those.
--
-- A modifier's latch is shared by the left and right keys of one modifier when
-- nothing else about them differs: `ShiftLeft` and `ShiftRight` both labelled
-- `Shift` share one latch, while `Alt` and `AltGr` keep their own. Latching
-- either key lights both, and tapping the other releases the original press.
-- The `latch` option names a latch explicitly to group or separate keys any
-- other way.
--
-- Profiles route `keyboard.reset` to `on_reset` (`std.with_handlers` does it)
-- so latches clear when the engine releases every held key, and declare these
-- variables with `std.with_state`.
--
-- Every builder's `opts` may also set `latched`, a boolean or a binding, to
-- light the key while it is true; the key is lit as `active` while its output
-- is down. Both reach the button through `styles.lit`, and a `style` in `opts`
-- adds to that style.

local axidev_osk = require("axidev_osk")
local layouts = require("axidev_osk.std.layouts")
local styles = require("axidev_osk.std.styles")
local tables = require("axidev_osk.std.tables")

local M = {}

local SHIFT_KEYS = { "ShiftLeft", "ShiftRight" }
local LOCK_NAMES = { CapsLock = "capslock", NumLock = "numlock" }
local SIDES = { "Left", "Right" }
local BEHAVIOR = { "repeat", "mode", "latch" }

--- The library's key variables, merged under `std` by `std.with_state`.
M.STATE = {
	latched = axidev_osk.var(axidev_osk.map_of("string")),
	one_shot = axidev_osk.var(axidev_osk.map_of("string")),
	held = axidev_osk.var(axidev_osk.map_of(axidev_osk.map_of("string"))),
}

--- Whether a key is observed down; `name` may contain dots, such as `.`.
function M.key_down(state, name)
	return axidev_osk.read(state, { "input", "keys", name }) or false
end

function M.caps_active(state)
	return axidev_osk.read(state, "input.locks.capslock") or false
end

--- Modifier keys waiting for the next key press.
function M.one_shot_keys(state)
	local names = {}
	for _, name in pairs(axidev_osk.read(state, "std.one_shot") or {}) do
		names[#names + 1] = name
	end
	table.sort(names)
	return names
end

--- Whether Shift is held, physically or by a pending one-shot Shift.
function M.shift_active(state)
	for _, name in ipairs(SHIFT_KEYS) do
		if M.key_down(state, name) then
			return true
		end
	end
	for _, name in ipairs(M.one_shot_keys(state)) do
		if tables.contains(SHIFT_KEYS, name) then
			return true
		end
	end
	return false
end

--- What a layout entry shows: its shifted legend while Shift (and, for letters, not Caps Lock) is on.
function M.legend(state, entry)
	if entry.shifted == nil then
		return entry.label
	end
	local shift = M.shift_active(state)
	if entry.kind == "letter" then
		shift = shift ~= M.caps_active(state)
	end
	return shift and entry.shifted or entry.label
end

--- A button from `defaults` and `opts`, lit through `styles.lit` by `active` and `latched`.
--
-- A `latched` in `opts` replaces the behavior's own, and a `style` in `opts`
-- adds to the lit style (`styles.merge_style`).
local function lit_button(defaults, opts, active, latched)
	opts = tables.without(opts, BEHAVIOR)
	local given = tables.given(opts)
	if given.latched ~= nil then
		latched = given.latched
	end
	local fields = axidev_osk.merge(defaults, tables.without(opts, { "latched", "style" }))
	fields.style = styles.merge_style(styles.lit({ active = active, latched = latched }), given.style)
	return axidev_osk.button(fields)
end

--- A key button for one layout entry; `opts` overrides any button field.
function M.from_entry(entry, opts)
	local fields = M.behavior(entry, opts)
	local defaults = axidev_osk.merge({ id = "key:" .. entry.output }, tables.without(fields, { "active", "latched" }))
	return lit_button(defaults, opts, fields.active, fields.latched)
end

--- A key for a board position whose meaning follows the active layout.
--
-- `tables_by_layout` maps layout names to tables of entries by position, and
-- the `layout` binding names the active one. Its legend, lit state, and what a
-- press sends all come from the active layout's entry for `position`.
function M.at(position, tables_by_layout, layout, opts)
	local value, run = M.on_layout({ position }, tables_by_layout, layout, opts)
	local defaults = {
		id = "key:" .. position,
		label = function(state)
			return value(state, position, "label", "")
		end,
		on_press = function(ctx, event)
			return run(ctx, event, position, "on_press")
		end,
		on_release = function(ctx, event)
			return run(ctx, event, position, "on_release")
		end,
	}
	return lit_button(defaults, opts, function(state)
		return value(state, position, "active", false)
	end, function(state)
		return value(state, position, "latched", false)
	end)
end

--- How `positions` behave under whichever layout the `layout` binding names.
--
-- Builds every position's `behavior` in every layout up front and returns two
-- functions: `value(state, position, field, default)` reads one of a
-- behavior's fields in the active layout, and `run(ctx, event, position,
-- field)` runs one of its callbacks there.
--
-- Fails when a layout in `tables_by_layout` has no entry for one of
-- `positions`, so a missing key is found when the config is built.
function M.on_layout(positions, tables_by_layout, layout, opts)
	local behaviors = {}
	for _, name in ipairs(tables.sorted_keys(tables_by_layout)) do
		local entries, missing = tables_by_layout[name], {}
		behaviors[name] = {}
		for _, position in ipairs(positions) do
			if entries[position] == nil then
				missing[position] = true
			else
				behaviors[name][position] = M.behavior(entries[position], opts)
			end
		end
		if not tables.is_empty(missing) then
			error(("Layout '%s' has no entry for %s"):format(name, table.concat(tables.sorted_keys(missing), ", ")), 2)
		end
	end

	local function behavior(state, position)
		local name = layout(state)
		if behaviors[name] == nil then
			error(("No layout is named '%s'"):format(name), 0)
		end
		return behaviors[name][position]
	end

	local function value(state, position, field, default)
		local found = behavior(state, position)[field]
		if found == nil then
			return default
		end
		return styles.resolve(found, state)
	end

	local function run(ctx, event, position, field)
		local handler = behavior(ctx.state, position)[field]
		return handler and handler(ctx, event) or {}
	end

	return value, run
end

--- A momentary key: press sends `output` down, release sends it up.
function M.key(label, output, opts)
	return M.from_entry(layouts.key(label, output), opts)
end

--- A letter key whose legend follows Shift and Caps Lock.
function M.letter(char, opts)
	return M.from_entry(layouts.letter(char), opts)
end

--- A symbol key whose legend switches with Shift only.
function M.shifted(label, shifted_label, output, opts)
	return M.from_entry(layouts.shifted(label, shifted_label, output), opts)
end

--- A latching modifier.
--
-- `mode = "held"` (default) holds the real key down from the first tap until
-- the second. `mode = "one_shot"` sends nothing itself; the next key press
-- holds the real modifier key down around it. See the top of this file for how
-- keys share a latch.
function M.modifier(label, output, opts)
	return M.from_entry(layouts.modifier(label, output), opts)
end

--- A lock key such as Caps Lock, lit from the system's observed lock state.
function M.lock(label, output, opts)
	return M.from_entry(layouts.lock(label, output), opts)
end

--- Name the latch a key shares with its other-side twin only when everything else matches.
local function default_latch(label, output, mode, repeats)
	local base = output
	for _, side in ipairs(SIDES) do
		if #output > #side and output:sub(-#side) == side then
			base = output:sub(1, #output - #side)
			break
		end
	end
	return ("%s|%s|%s|%s"):format(base, label, mode, repeats)
end

local function repeats_by_default(opts)
	return not (opts and opts["repeat"] == false)
end

local function key_fields(output, repeats)
	local function on_press(ctx, event)
		local one_shot = axidev_osk.read(ctx.state, "std.one_shot")
		local held, actions = {}, {}
		for _, latch in ipairs(tables.sorted_keys(one_shot)) do
			held[latch] = one_shot[latch]
			actions[#actions + 1] = axidev_osk.keyboard.down(held[latch], nil, false)
		end
		actions[#actions + 1] = axidev_osk.keyboard.down(output, nil, repeats)
		if not tables.is_empty(held) then
			actions[#actions + 1] = axidev_osk.state.set({ "std", "held", event.node }, held)
		end
		return actions
	end

	local function on_release(ctx, event)
		local actions = { axidev_osk.keyboard.up(output) }
		local held = axidev_osk.read(ctx.state, { "std", "held", event.node })
		if held == nil then
			return actions
		end
		for _, latch in ipairs(tables.sorted_keys(held)) do
			actions[#actions + 1] = axidev_osk.keyboard.up(held[latch])
			actions[#actions + 1] = axidev_osk.state.set({ "std", "one_shot", latch }, nil)
		end
		actions[#actions + 1] = axidev_osk.state.set({ "std", "held", event.node }, nil)
		return actions
	end

	return {
		active = function(state)
			return M.key_down(state, output)
		end,
		on_press = on_press,
		on_release = on_release,
	}
end

local function modifier_fields(label, output, opts)
	opts = tables.given(opts)
	local repeats = repeats_by_default(opts)
	local mode = opts.mode or "held"
	local latch = opts.latch or default_latch(label, output, mode, repeats)
	if mode ~= "held" and mode ~= "one_shot" then
		error(("Unknown modifier mode '%s'"):format(mode), 0)
	end
	local latch_path = { "std", mode == "one_shot" and "one_shot" or "latched", latch }

	local function latched(state)
		return axidev_osk.read(state, latch_path) ~= nil
	end

	if mode == "one_shot" then
		return {
			label = label,
			latched = latched,
			on_release = function(ctx)
				local pending = nil
				if not latched(ctx.state) then
					pending = output
				end
				return { axidev_osk.state.set(latch_path, pending) }
			end,
		}
	end

	return {
		label = label,
		latched = latched,
		active = function(state)
			return M.key_down(state, output)
		end,
		on_press = function(ctx)
			if latched(ctx.state) then
				return {}
			end
			return { axidev_osk.keyboard.down(output, nil, repeats) }
		end,
		on_release = function(ctx)
			local held = axidev_osk.read(ctx.state, latch_path)
			if held ~= nil then
				return { axidev_osk.state.set(latch_path, nil), axidev_osk.keyboard.up(held) }
			end
			return { axidev_osk.state.set(latch_path, output) }
		end,
	}
end

--- How a layout entry behaves as a key, whatever widget shows it.
--
-- Returns its `label`, `active` while its key is down, `latched` while a
-- modifier or lock holds, and the `on_press` and `on_release` callbacks.
-- `label` and the callbacks are button fields; `active` and `latched` light
-- the widget through `styles.lit`. Pressing sends the key down, repeating
-- while it is held, and releasing lets it go; a modifier latches instead.
--
-- `opts` may set `["repeat"]` for any key, and `mode` and `latch` for a
-- modifier.
function M.behavior(entry, opts)
	local kind, output = entry.kind, entry.output
	if kind == "modifier" then
		return modifier_fields(entry.label, output, opts)
	end
	local fields = key_fields(output, kind ~= "lock" and repeats_by_default(opts))
	if kind == "key" then
		fields.label = entry.label
	elseif kind == "lock" then
		local lock_name = LOCK_NAMES[output]
		if lock_name == nil then
			error(("'%s' is not an observed lock key"):format(output), 0)
		end
		fields.label = entry.label
		fields.latched = function(state)
			return axidev_osk.read(state, { "input", "locks", lock_name }) or false
		end
	elseif kind == "letter" or kind == "shifted" then
		fields.label = function(state)
			return M.legend(state, entry)
		end
	else
		error(("Unknown layout entry kind '%s'"):format(kind), 0)
	end
	return fields
end

--- Clear library latches after the engine released every held key.
function M.on_reset()
	return {
		axidev_osk.state.set("std.latched", nil),
		axidev_osk.state.set("std.one_shot", nil),
		axidev_osk.state.set("std.held", nil),
	}
end

--- Whether a modifier is latched down or waiting for the next key press.
function M.any_modifier_latched(state)
	return not tables.is_empty(axidev_osk.read(state, "std.latched"))
		or not tables.is_empty(axidev_osk.read(state, "std.one_shot"))
end

--- Let go of every latched modifier and drop every pending one-shot modifier.
function M.release_modifiers(state)
	local held = {}
	for _, output in pairs(axidev_osk.read(state, "std.latched") or {}) do
		held[#held + 1] = output
	end
	table.sort(held)
	return tables.extend(tables.map(held, axidev_osk.keyboard.up), {
		axidev_osk.state.set("std.latched", nil),
		axidev_osk.state.set("std.one_shot", nil),
	})
end

return M
