-- Scale, resolution and arrangement are set from the monitor panel in the top
-- bar, as are refresh rate and rotation, and saved for each monitor in
-- ~/.local/state/omarchy/monitors/settings. This file is for what the panel
-- doesn't cover, and it loads after Omarchy's defaults. A choice made in the
-- panel still wins for that monitor, unless the panel's choices are switched
-- off below.
--
-- See https://wiki.hypr.land/Configuring/Basics/Monitors/
-- List current monitors and supported resolutions with: hyprctl monitors all

-- Ignore the monitor panel's saved choices, so this file alone sets every
-- monitor, such as to keep the same setup in your dotfiles across machines.
-- The panel's changes then last only until Hyprland reloads. With the panel
-- off, match a monitor by its description rather than the port it's in:
-- hl.monitor({ output = "desc:Dell Inc. DELL U2723QE", mode = "preferred", position = "auto", scale = 1.5 })
-- omarchy_monitor_panel_settings = false

-- Scale every monitor without a choice of its own (Omarchy picks "auto").
-- hl.monitor({ output = "", mode = "preferred", position = "auto", scale = 1.6 })

-- GTK and XWayland scale, a whole number (Omarchy sets 2 until a scale is
-- chosen in the panel, then follows the lowest monitor scale).
-- hl.env("GDK_SCALE", "1")

-- Keep a monitor off, such as the phantom output an Apple 6K XDR can show.
-- hl.monitor({ output = "DP-3", disabled = true })

-- Run a mode the panel doesn't offer: a resolution below 1080p or of another
-- shape, a fast rate at a resolution other than the current one, or a scale
-- outside its presets.
-- hl.monitor({ output = "DP-2", mode = "2560x1440@144", position = "auto", scale = 1.5 })

-- 10-bit color.
-- hl.monitor({ output = "DP-2", mode = "preferred", position = "auto", scale = 1, bitdepth = 10 })

-- Variable refresh rate (0 = off, 1 = always, 2 = fullscreen only, 3 = fullscreen games/video).
-- hl.config({ misc = { vrr = 2 } })

-- Kept from your earlier monitors.lua, which is saved as monitors.lua.bak.1797442949.
-- Monitor and workspace layout is machine-specific, so it lives in
-- hosts/<hostname>.lua. This repo is shared by framework13, mbp-omarchy and
-- beelink (which also uses its host file for an auto-lock at login);
-- before Quattro both machines' monitors sat in one file with the inactive
-- one commented out, which broke on every upgrade.

local function hostname()
  local f = io.open("/etc/hostname")
  if not f then
    return nil
  end
  local name = f:read("l")
  f:close()
  return name
end

-- Fallback for any output the host file doesn't name.
hl.monitor({ output = "", mode = "preferred", position = "auto", scale = 2 })

-- Workspace placement is machine-specific for the same reason: a docked machine
-- puts 1-5 on the external and 6-10 on the internal panel, which only means
-- anything next to the monitors those rules name. So it lives in the host file
-- too, rather than being declared here and overridden there.

local host = hostname()
if host then
  local ok, err = pcall(require, "hypr.hosts." .. host)
  if not ok then
    -- Unknown machine: the fallback monitor rule above still gives a display.
    print("hypr: no host config for '" .. host .. "': " .. tostring(err))
  end
end

local scripts = os.getenv("HOME") .. "/.config/hypr/scripts"

-- Manual internal-display toggle. Wraps omarchy-hyprland-monitor-internal to
-- also move workspaces 1-5 to the external and mask fprintd.
o.bind("SUPER + CTRL + M", "Toggle internal monitor", scripts .. "/toggle-internal-monitor.sh")

-- Omarchy handles the lid itself now, but without fprintd coupling or the
-- suspend-then-hibernate fallback for an undocked lid close, so take it over.
hl.unbind("switch:on:Lid Switch")
hl.unbind("switch:off:Lid Switch")
o.bind("switch:on:Lid Switch", nil, scripts .. "/clamshell.sh close", { locked = true })
o.bind("switch:off:Lid Switch", nil, scripts .. "/clamshell.sh open", { locked = true })
