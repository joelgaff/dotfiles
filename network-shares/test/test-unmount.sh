#!/bin/bash
# Mounts the Beelink over SFTP, runs the before-sleep unmount, and checks that no
# network share is left mounted and no SFTP/SMB backend is left running.
set -u
script="$HOME/dotfiles/bin/.local/bin/network-shares-sleep-guard"
uri="sftp://joel@beelink/home/joel"

fail() { echo "FAIL: $*"; exit 1; }

timeout 20 gio mount "$uri" 2>/dev/null
gio mount -l | grep -q "sftp://joel@beelink" || fail "could not mount $uri for the test"

[[ -x $script ]] || fail "$script missing"
"$script" --unmount-now || fail "--unmount-now exited non-zero"

gio mount -l | grep -q -E -- "-> (sftp|smb)://" && fail "a network share is still mounted"
pgrep -x gvfsd-sftp >/dev/null && fail "gvfsd-sftp still running"
pgrep -x gvfsd-smb >/dev/null && fail "gvfsd-smb still running"
echo PASS
