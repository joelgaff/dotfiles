#!/bin/bash
# Tests for bin/.local/bin/meeting-analyze, with Claude, the clipboard and
# dialogs faked, so no transcript leaves the machine.
#   ~/dotfiles/setup/tests/meeting-analyze.test.sh [-v]
here="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$here/test_meeting_analyze.py" "$@"
