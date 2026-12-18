--- Prompt windows built only from `axidev_osk` primitives.
--
-- A prompt is an ordinary window that starts hidden. Profiles show it with
-- `axidev_osk.window.show` and give each button its own `on_release` callback.

local axidev_osk = require("axidev_osk")
local tables = require("axidev_osk.std.tables")

local M = {}

M.ACCEPT_QSS = [[

QPushButton#confirmAcceptButton {
    background-color: rgba(38, 132, 70, 0.25);
    border: 1px solid rgba(80, 200, 120, 0.85);
    color: palette(button-text);
}
QPushButton#confirmAcceptButton:hover {
    background-color: rgba(56, 168, 90, 0.45);
    border-color: rgba(120, 230, 150, 1.0);
}
QPushButton#confirmAcceptButton:pressed {
    background-color: rgba(30, 110, 58, 0.85);
}
]]

M.REJECT_QSS = [[

QPushButton#confirmRejectButton {
    background-color: rgba(160, 40, 50, 0.25);
    border: 1px solid rgba(220, 90, 100, 0.85);
    color: palette(button-text);
}
QPushButton#confirmRejectButton:hover {
    background-color: rgba(190, 60, 70, 0.45);
    border-color: rgba(240, 130, 140, 1.0);
}
QPushButton#confirmRejectButton:pressed {
    background-color: rgba(140, 30, 40, 0.85);
}
]]

local SPACING = 14

local HINT_QSS =
	"QLabel {  color: palette(placeholder-text);  font-size: 14px;  font-style: italic;  margin: 0px;  padding: 2px 2px;  border-left: 2px solid rgba(180, 180, 180, 0.35);}"

--- A prompt action button; the option `accept` styles it as accepting (`true`) or rejecting (`false`).
--
-- `opts` replaces any button field.
function M.prompt_button(id, label, on_release, options)
	options = tables.options("prompts.prompt_button", options, { "accept" }, { "opts" })
	local accept = options.accept
	local defaults = {
		id = id,
		label = ("%s  %s"):format(accept and "✔" or "✖", label),
		on_release = on_release,
		style = {
			object_name = accept and "confirmAcceptButton" or "confirmRejectButton",
			qss = accept and M.ACCEPT_QSS or M.REJECT_QSS,
		},
	}
	return axidev_osk.button(axidev_osk.merge(defaults, options.opts))
end

--- A hidden, fully opaque window with a glyph, a message, an optional hint, and buttons.
--
-- The options `title`, `message`, and `buttons` are required. `glyph` is `!`
-- by default, `hint` is smaller text under the message, and `danger` turns the
-- glyph red. `message` and `hint` may be bindings. `opts` replaces any window
-- field, such as `overlay`, `minimum_size`, or the whole `content`.
function M.prompt_window(id, options)
	options = tables.options(
		"prompts.prompt_window",
		options,
		{ "title", "message", "buttons" },
		{ "glyph", "hint", "danger", "opts" }
	)
	local badge_background = options.danger and "#d83a3a" or "#ffd866"
	local badge_foreground = options.danger and "#fff5f5" or "#1a1a1a"
	local rows = {
		axidev_osk.box({
			id = id .. ":message-row",
			direction = "horizontal",
			spacing = SPACING,
			children = {
				axidev_osk.label({
					id = id .. ":glyph",
					text = options.glyph or "!",
					align = "center",
					min_width = 40,
					min_height = 40,
					max_width = 40,
					max_height = 40,
					style = {
						qss = "QLabel {"
							.. ("  background-color: %s;"):format(badge_background)
							.. ("  color: %s;"):format(badge_foreground)
							.. "  border-radius: 20px;"
							.. "  font-size: 22px;"
							.. "  font-weight: 900;"
							.. "}",
					},
				}),
				axidev_osk.label({
					id = id .. ":message",
					text = options.message,
					word_wrap = true,
					stretch = 1,
					style = { qss = "QLabel { margin: 0px; padding: 0px; }" },
				}),
			},
		}),
	}
	if options.hint ~= nil then
		rows[#rows + 1] = axidev_osk.label({
			id = id .. ":hint",
			text = options.hint,
			word_wrap = true,
			align = "top_left",
			style = { qss = HINT_QSS },
		})
	end
	rows[#rows + 1] =
		axidev_osk.box({ id = id .. ":buttons", direction = "horizontal", spacing = 8, children = options.buttons })
	local defaults = {
		id = id,
		title = options.title,
		opacity = 1.0,
		show_on_start = false,
		chrome = { enabled = false },
		minimum_size = { 460, 120 },
		content = axidev_osk.box({
			id = id .. ":content",
			margins = { 18, 18, 18, 16 },
			spacing = SPACING,
			children = rows,
		}),
	}
	return axidev_osk.window(axidev_osk.merge(defaults, options.opts))
end

return M
