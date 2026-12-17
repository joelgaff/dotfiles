-- Personal keybinding overrides only.
--
-- Quattro's defaults now cover what used to be listed here by hand: terminal,
-- browser, nautilus, editor, tmux, spotify, cliamp, lazydocker, signal,
-- obsidian, 1password, grok, hey.com calendar/email, youtube, whatsapp,
-- google messages and x. See:
--   omarchy menu keybindings --print

-- Claude, in place of Omarchy's ChatGPT default.
hl.unbind("SUPER + SHIFT + A")
o.bind("SUPER + SHIFT + A", "Claude", { webapp = "https://claude.ai/" })

o.bind("SUPER + SHIFT + T", "Activity", { tui = "btop" })
o.bind("SUPER + SHIFT + L", "LazyVPN", os.getenv("HOME") .. "/.local/share/lazyvpn/bin/lazyvpn-menu")

-- Browser-style shortcuts forwarded to the focused window, so SUPER behaves
-- like Command does on macOS.
--
-- The down/up split and 50ms gap follow Omarchy's own clipboard bindings:
-- send_shortcut alone can leave synthetic key state stuck or repeating.
-- https://github.com/hyprwm/Hyprland/discussions/14099
local function send_shortcut(mods, key)
  return function()
    hl.dispatch(hl.dsp.send_key_state({ mods = mods, key = key, state = "down" }))

    hl.timer(function()
      hl.dispatch(hl.dsp.send_key_state({ mods = mods, key = key, state = "up" }))
    end, { timeout = 50, type = "oneshot" })
  end
end

-- SUPER+T becomes "new tab", so Omarchy's float toggle moves to SUPER+[.
hl.unbind("SUPER + T")
o.bind("SUPER + T", "Browser new tab", send_shortcut("CTRL", "T"))
o.bind("SUPER + bracketleft", "Toggle window floating", hl.dsp.window.float({ action = "toggle" }))

o.bind("SUPER + R", "Browser refresh", send_shortcut("CTRL", "R"))
o.bind("SUPER + A", "Select all", send_shortcut("CTRL", "A"))
o.bind("SUPER + Z", "Undo", send_shortcut("CTRL", "Z"), { repeating = true })
o.bind("SUPER + SHIFT + Z", "Redo", send_shortcut("CTRL SHIFT", "Z"), { repeating = true })

-- omacapture:begin (managed by `omacapture keybinds`; edit or remove freely)
o.bind("SUPER + I", "Screenshot (Omacapture)", "omarchy-shell omacapture area")
o.bind("SUPER + SHIFT + I", "Screenshot and annotate (Omacapture)", "omarchy-shell omacapture annotate")
-- omacapture:end

-- Apple globe/Fn key as an extra VoxType push-to-talk key, alongside CapsLock
-- and F9. Only Apple keyboards report Fn to the system (hid_apple sends it as
-- XF86Fn); other keyboards handle Fn internally, so this is a no-op on them.
o.bind("XF86Fn", "Start dictation (push-to-talk, globe key)", "voxtype record start")
o.bind("XF86Fn", "Stop dictation (push-to-talk, globe key)", "voxtype record stop", { release = true })

-- Dictation keys from before Alt + Space and Right Alt became the defaults.
-- Remove these lines to give the keys back to applications.
if o.dictation_installed and o.dictation_installed() then
  o.rebind("SUPER + CTRL + X", "Toggle dictation", "omarchy-dictation toggle")
  o.bind_hold("F9", "Start dictation (push-to-talk)", "omarchy-dictation start", "Stop dictation (push-to-talk)", "omarchy-dictation stop")
end

-- Timebox daily planner (plugin hawzhin.timebox, from joelgaff/timebox fork).
o.bind("SUPER + D", "Timebox planner", "omarchy-shell shell toggle hawzhin.timebox")

-- Meeting Recorder: highlight this moment of the running recording (Ctrl+B in
-- the app; does nothing when nothing is being recorded).
o.bind("SUPER + ALT + B", "Highlight this moment in the meeting", "omarchy-meeting-recorder highlight")

-- Office speakers: both Edifier pairs as one output (connects them over
-- Bluetooth if needed). See ~/.local/bin/office-speakers.
o.bind("SUPER + ALT + O", "Office speakers (all 4)", "office-speakers")
