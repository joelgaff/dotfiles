#!/bin/bash
# Tests for bin/.local/bin/meeting-recorder-local, with GitHub, pacman and cargo faked.
#   ~/dotfiles/setup/tests/meeting-recorder-local.test.sh [-v]
here="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$here/test_meeting_recorder_local.py" "$@"
