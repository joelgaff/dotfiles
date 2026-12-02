#!/bin/bash
# Tests for bin/.local/bin/meeting-analyze, run against a fake
# `omarchy-meeting-recorder` (so no transcript leaves the machine) and a fake
# `wl-copy`.
#   ~/dotfiles/setup/tests/meeting-analyze.test.sh

set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
script="$here/../../bin/.local/bin/meeting-analyze"
real_prompts="$here/../../meeting-recorder/.config/omarchy-meeting-recorder/prompts"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
fails=0

check() { # description, then a command that must succeed
  local what="$1"; shift
  if "$@"; then echo "ok   $what"; else echo "FAIL $what"; fails=$((fails + 1)); fi
}

# Fake recorder: `ask <prompt>` saves the prompt and stdin, then prints
# $FAKE_ANSWER (or fails when FAKE_FAIL is set).
mkdir -p "$work/bin"
cat > "$work/bin/omarchy-meeting-recorder" <<'EOF'
#!/bin/bash
[ "$1" = ask ] || exit 2
printf '%s' "$2" > "$FAKE_LOG.prompt"
cat > "$FAKE_LOG.stdin"
if [ -n "${FAKE_FAIL:-}" ]; then echo "Claude is not logged in" >&2; exit 1; fi
printf '%s\n' "$FAKE_ANSWER"
EOF
cat > "$work/bin/wl-copy" <<'EOF'
#!/bin/bash
cat > "$FAKE_LOG.clipboard"
EOF
chmod +x "$work/bin/"*

# A meeting folder, as the app hands it to an action.
meeting="$work/202612020959 Weekly sync"
mkdir -p "$meeting"
cat > "$meeting/transcript.md" <<'EOF'
# Weekly sync

## Transcript

**[00:01] Maya:** Joel, can you send the invoice by Friday?

**[00:05] Joel:** Yes, I will.
EOF

prompts="$work/prompts"
mkdir -p "$prompts"
printf 'List the action items.\n' > "$prompts/action-items.md"

run() { # kind; the meeting variables are set as the app sets them
  (cd "$meeting" && PATH="$work/bin:$PATH" FAKE_LOG="$work/fake" \
    MEETING_ANALYZE_PROMPTS="$prompts" MEETING_ANALYZE_OPEN=0 \
    MEETING_DIR="$meeting" MEETING_TRANSCRIPT="$meeting/transcript.md" \
    MEETING_TITLE="Weekly sync" MEETING_DATE="2026-12-02 09:59" MEETING_DURATION=754 \
    MEETING_SPEAKERS=$'Maya\nJoel' \
    "$script" "$@" "$meeting") >"$work/out" 2>"$work/err"
}

# --- a good run -----------------------------------------------------------
FAKE_ANSWER=$'- [ ] **Joel**: send the invoice (by Friday)' run action-items
status=$?
saved="$meeting/analysis/action-items.md"
check "succeeds" test "$status" -eq 0
check "saves the answer in the meeting folder" grep -qF -- '- [ ] **Joel**: send the invoice' "$saved"
check "saved file has the meeting title and date" grep -qF 'Weekly sync' "$saved"
check "saved file has the date" grep -qF '2026-12-02 09:59' "$saved"
check "sends the transcript to the agent" cmp -s "$work/fake.stdin" "$meeting/transcript.md"
check "the prompt file is in the prompt" grep -qF 'List the action items.' "$work/fake.prompt"
check "the prompt names the speakers" grep -qF 'Maya' "$work/fake.prompt"
check "the prompt has the title" grep -qF 'Weekly sync' "$work/fake.prompt"
check "copies the answer to the clipboard" grep -qF 'send the invoice' "$work/fake.clipboard"
check "prints one short last line naming the file" \
  grep -qF 'analysis/action-items.md' <(tail -n1 "$work/out")

# --- a second run replaces, not appends -----------------------------------
FAKE_ANSWER='- [ ] **Maya**: book the room' run action-items
check "a second run replaces the file" bash -c "! grep -qF invoice '$saved' && grep -qF 'book the room' '$saved'"

# --- failures -------------------------------------------------------------
before=$(cat "$saved")
FAKE_FAIL=1 FAKE_ANSWER=x run action-items
status=$?
check "agent failure exits non-zero" test "$status" -ne 0
check "agent failure reason is the last stderr line" grep -qF 'Claude is not logged in' <(tail -n1 "$work/err")
check "agent failure keeps the earlier analysis" test "$before" = "$(cat "$saved")"

FAKE_ANSWER='' run action-items
check "an empty answer is a failure" test $? -ne 0

FAKE_ANSWER=x run no-such-kind
status=$?
check "an unknown kind fails" test "$status" -ne 0
check "an unknown kind lists the known ones" grep -qF 'action-items' "$work/err"

(cd "$meeting" && PATH="$work/bin:$PATH" "$script" action-items) >/dev/null 2>"$work/err"
check "outside the app it explains itself" test $? -ne 0

# --- the shipped prompts --------------------------------------------------
for kind in notes action-items takeaways; do
  check "ships a $kind prompt" test -s "$real_prompts/$kind.md"
done

echo
[ "$fails" -eq 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
