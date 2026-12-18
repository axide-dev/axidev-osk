--- Physical key positions, independent of what any layout puts on them.
--
-- A position is named the way XKB names keyboard positions: `AE01` is the
-- second key of the number row, `AD01` the first letter key of the row above
-- the home row, `AC01` the first home-row letter, `AB01` the first letter of
-- the bottom letter row, and named keys such as `ESC`, `LFSH` or `SPCE` for
-- the rest. A layout (`std.layouts`) says what each position is; a profile
-- places positions on screen however it likes.

local M = {}

--- The 80% board the bundled keyboard draws: one entry per position as
-- { position, row, column in quarter key units, width in key units }.
M.TKL = {}

local function put(position, row, column, width)
	M.TKL[#M.TKL + 1] = { position, row, column, width }
end

--- `count` keys one unit wide, side by side from `column`, named `prefix` and a two-digit number.
local function run(prefix, count, row, column)
	for number = 1, count do
		put(("%s%02d"):format(prefix, number), row, column + 4 * (number - 1), 1.0)
	end
end

put("ESC", 0, 0, 1.0)
for number, column in ipairs({ 8, 12, 16, 20, 28, 32, 36, 40, 48, 52, 56, 60 }) do
	put(("FK%02d"):format(number), 0, column, 1.0)
end
put("PRSC", 0, 68, 1.0)
put("SCLK", 0, 72, 1.0)
put("PAUS", 0, 76, 1.0)
put("TLDE", 1, 0, 1.0)
run("AE", 12, 1, 4)
put("BKSP", 1, 52, 2.0)
put("INS", 1, 68, 1.0)
put("HOME", 1, 72, 1.0)
put("PGUP", 1, 76, 1.0)
put("TAB", 2, 0, 1.5)
run("AD", 12, 2, 6)
put("DELE", 2, 68, 1.0)
put("END", 2, 72, 1.0)
put("PGDN", 2, 76, 1.0)
put("CAPS", 3, 0, 1.75)
run("AC", 11, 3, 7)
put("RTRN", 3, 51, 2.25)
put("LFSH", 4, 0, 1.25)
put("LSGT", 4, 5, 1.0)
run("AB", 10, 4, 9)
put("RTSH", 4, 49, 2.75)
put("UP", 4, 72, 1.0)
put("LCTL", 5, 0, 1.25)
put("LWIN", 5, 5, 1.25)
put("LALT", 5, 10, 1.25)
put("SPCE", 5, 15, 6.25)
put("RALT", 5, 40, 1.25)
put("RWIN", 5, 45, 1.25)
put("MENU", 5, 50, 1.25)
put("RCTL", 5, 55, 1.25)
put("LEFT", 5, 68, 1.0)
put("DOWN", 5, 72, 1.0)
put("RGHT", 5, 76, 1.0)

return M
