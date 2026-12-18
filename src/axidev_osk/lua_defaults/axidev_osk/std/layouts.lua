--- Layouts: what each physical position (`std.board`) is.
--
-- A layout is a plain table from position to entry. An entry is data, not a
-- widget: `std.keys` turns it into a key button, and `std.wheel` into a wheel
-- slice. Every entry holds its `kind`, its `label`, and the `output` it sends,
-- the literal key name the keyboard backend types whatever the system layout
-- is. Letters and symbols also hold the `shifted` legend shown while Shift is
-- active.
--
-- A profile keeps the active layout's name in a variable of its own choosing
-- and hands a binding that reads it to `keys.at` and `wheel.wheel`, so
-- switching layouts is one `state.set`.

local axidev_osk = require("axidev_osk")

local M = {}

--- A key that sends `output` and always shows `label`.
function M.key(label, output)
	return { kind = "key", label = label, output = output }
end

--- A letter whose legend follows Shift and Caps Lock.
function M.letter(char)
	return { kind = "letter", label = char:lower(), shifted = char:upper(), output = char:upper() }
end

--- A symbol whose legend follows Shift only.
function M.shifted(label, shifted_label, output)
	return { kind = "shifted", label = label, shifted = shifted_label, output = output }
end

function M.modifier(label, output)
	return { kind = "modifier", label = label, output = output }
end

--- A lock key such as Caps Lock, lit from the system's lock state.
function M.lock(label, output)
	return { kind = "lock", label = label, output = output }
end

local key, letter, shifted, modifier, lock = M.key, M.letter, M.shifted, M.modifier, M.lock

--- Letter entries for `chars`, on the positions `prefix` numbers from `start`.
local function letters(prefix, start, chars)
	local entries = {}
	for index = 1, #chars do
		entries[("%s%02d"):format(prefix, start + index - 1)] = letter(chars:sub(index, index))
	end
	return entries
end

--- One table holding the entries of every table given; a later one replaces an earlier one's positions.
local function join(...)
	local joined = {}
	for _, entries in ipairs({ ... }) do
		joined = axidev_osk.merge(joined, entries)
	end
	return joined
end

local function function_keys()
	local entries = {}
	for number = 1, 12 do
		entries[("FK%02d"):format(number)] = key("F" .. number, "F" .. number)
	end
	return entries
end

local function digits()
	local entries = {}
	local numbers, symbols = "1234567890", "!@#$%^&*()"
	for index = 1, #numbers do
		local digit = numbers:sub(index, index)
		entries[("AE%02d"):format(index)] = shifted(digit, symbols:sub(index, index), digit)
	end
	return entries
end

--- The bundled US layout on the `std.board.TKL` positions.
M.US = join(
	function_keys(),
	digits(),
	letters("AD", 1, "qwertyuiop"),
	letters("AC", 1, "asdfghjkl"),
	letters("AB", 1, "zxcvbnm"),
	{
		ESC = key("Esc", "Escape"),
		PRSC = key("PrtSc", "PrintScreen"),
		SCLK = key("ScrLk", "ScrollLock"),
		PAUS = key("Pause", "Pause"),
		TLDE = shifted("`", "~", "`"),
		AE11 = shifted("-", "_", "-"),
		AE12 = shifted("=", "+", "="),
		BKSP = key("Backspace", "Backspace"),
		INS = key("Ins", "Insert"),
		HOME = key("Home", "Home"),
		PGUP = key("PgUp", "PageUp"),
		TAB = key("Tab", "Tab"),
		AD11 = shifted("[", "{", "["),
		AD12 = shifted("]", "}", "]"),
		DELE = key("Del", "Delete"),
		END = key("End", "End"),
		PGDN = key("PgDn", "PageDown"),
		CAPS = lock("Caps", "CapsLock"),
		AC10 = shifted(";", ":", ";"),
		AC11 = shifted("'", '"', "'"),
		RTRN = key("Enter", "Enter"),
		LFSH = modifier("Shift", "ShiftLeft"),
		LSGT = shifted("\\", "|", "\\"),
		AB08 = shifted(",", "<", ","),
		AB09 = shifted(".", ">", "."),
		AB10 = shifted("/", "?", "/"),
		RTSH = modifier("Shift", "ShiftRight"),
		UP = key("↑", "Up"),
		LCTL = modifier("Ctrl", "CtrlLeft"),
		LWIN = modifier("Super", "SuperLeft"),
		LALT = modifier("Alt", "AltLeft"),
		SPCE = key("Space", "Space"),
		RALT = modifier("AltGr", "AltRight"),
		RWIN = modifier("Super", "SuperRight"),
		MENU = key("Menu", "Menu"),
		RCTL = modifier("Ctrl", "CtrlRight"),
		LEFT = key("←", "Left"),
		DOWN = key("↓", "Down"),
		RGHT = key("→", "Right"),
	}
)

--- The US Dvorak layout: the US table with the letters and the symbols around them moved.
M.DVORAK = join(M.US, letters("AD", 4, "pyfgcrl"), letters("AC", 1, "aoeuidhtns"), letters("AB", 2, "qjkxbmwvz"), {
	AE11 = shifted("[", "{", "["),
	AE12 = shifted("]", "}", "]"),
	AD01 = shifted("'", '"', "'"),
	AD02 = shifted(",", "<", ","),
	AD03 = shifted(".", ">", "."),
	AD11 = shifted("/", "?", "/"),
	AD12 = shifted("=", "+", "="),
	AC11 = shifted("-", "_", "-"),
	AB01 = shifted(";", ":", ";"),
})

--- Every bundled layout by name.
M.LAYOUTS = { us = M.US, dvorak = M.DVORAK }

return M
