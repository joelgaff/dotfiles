#!/bin/bash
# Switches the default output away from the group, runs office-speakers, and
# checks the group is the default again with both Bluetooth pairs feeding it.
set -u
fail() { echo "FAIL: $*"; exit 1; }
cmd="$HOME/.local/bin/office-speakers"
[[ -x $cmd ]] || fail "$cmd missing"

other=$(pactl list short sinks | awk '$2 !~ /office_speakers|bluez/ {print $2; exit}')
pactl set-default-sink "$other"
[[ $(pactl get-default-sink) == "$other" ]] || fail "could not move default away for the test"

"$cmd" || fail "office-speakers exited non-zero"

[[ $(pactl get-default-sink) == office_speakers ]] || fail "default is $(pactl get-default-sink), not office_speakers"
streams=$(pw-dump | grep -c '"node.name": "output.office_speakers_bluez_output')
[[ $streams -eq 2 ]] || fail "group feeds $streams Bluetooth pairs, not 2"
echo PASS
