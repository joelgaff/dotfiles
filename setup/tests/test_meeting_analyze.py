"""Tests for bin/.local/bin/meeting-analyze.

Run with ~/dotfiles/setup/tests/meeting-analyze.test.sh. Claude, the
clipboard and dialogs are faked, so no transcript leaves the machine.
"""
import json
import re
import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent.parent / "bin/.local/bin/meeting-analyze"
SHIPPED_PROMPTS = HERE.parent.parent / "meeting-recorder/.config/omarchy-meeting-recorder/prompts"

FAKE_RECORDER = """#!/bin/bash
case "$1" in
  ask)
    printf '%s' "$2" > "$FAKE_LOG/prompt"
    printf '%s\\n=====\\n' "$2" >> "$FAKE_LOG/prompts"
    cat > "$FAKE_LOG/stdin"
    if [ -n "${FAKE_FAIL:-}" ]; then echo "Claude is not logged in" >&2; exit 1; fi
    printf '%s\\n' "$FAKE_ANSWER" ;;
  transcribe-file)
    echo "$2" >> "$FAKE_LOG/transcribed"
    case "$2" in *broken*) echo "no speech" >&2; exit 1 ;; esac
    printf '# Transcript\\n\\n- **Date:** 2030-01-01 00:00\\n- **Duration:** 01:05\\n- **Language:** English\\n\\n## Transcript\\n\\n**[00:00] Speaker 1:** Hello there.\\n\\n**[00:04] Speaker 2:** Hi Grandma.\\n\\n**[00:09] Speaker 1:** How was school?\\n\\n' ;;
  watch) [ -n "${FAKE_WATCH:-}" ] && printf '%s\\n' "$FAKE_WATCH"; sleep 0.1 ;;
  *) echo "open $*" >> "$FAKE_LOG/opened" ;;
esac
"""
# ffprobe gives the memo's creation time; ffmpeg writes its last argument.
FAKE_FFPROBE = """#!/bin/bash
echo "${FAKE_CREATED:-2026-02-10T19:58:42.000000Z}"
"""
FAKE_FFMPEG = """#!/bin/bash
echo "$*" >> "$FAKE_LOG/ffmpeg"
for last; do :; done
printf 'ogg' > "$last"
"""
FAKE_NOTIFY = """#!/bin/bash
echo "$*" >> "$FAKE_LOG/notified"
"""
# The Omarchy picker: options on stdin, prints $FAKE_MENU, or exits 1 (Escape).
# The second call answers $FAKE_MENU_2 when set, and so on.
FAKE_MENU_SELECT = """#!/bin/bash
n=$(( $(cat "$FAKE_LOG/menu-count" 2>/dev/null || echo 0) + 1 )); echo $n > "$FAKE_LOG/menu-count"
printf '%s\\n' "$*" >> "$FAKE_LOG/menu-args"
cat > "$FAKE_LOG/menu-options"
cat "$FAKE_LOG/menu-options" >> "$FAKE_LOG/menu-options-all"
var=FAKE_MENU; [ $n -gt 1 ] && [ -n "$(eval echo \\${FAKE_MENU_$n+x})" ] && var=FAKE_MENU_$n
[ -n "$(eval echo \\${$var+x})" ] || exit 1
eval printf '%s' "\\"\\$$var\\""
"""
# Omarchy's text prompt: prints $FAKE_INPUT, or exits 1 (Escape) when it is unset.
FAKE_MENU_INPUT = """#!/bin/bash
printf '%s\\n' "$*" >> "$FAKE_LOG/input-args"
[ -n "${FAKE_INPUT+x}" ] || exit 1
printf '%s' "$FAKE_INPUT"
"""
FAKE_WL_COPY = """#!/bin/bash
cat > "$FAKE_LOG/clipboard"
"""
# zenity prints $FAKE_ZENITY, or exits 1 (Cancel) when it is unset.
FAKE_ZENITY = """#!/bin/bash
printf '%s\\n' "$*" >> "$FAKE_LOG/zenity-args"
for a in "$@"; do case "$a" in --filename=*) cat "${a#--filename=}" >> "$FAKE_LOG/zenity-shown" ;; esac; done
[ -n "${FAKE_ZENITY+x}" ] || exit 1
printf '%s\\n' "$FAKE_ZENITY"
"""

TRANSCRIPT = textwrap.dedent("""\
    # Weekly sync

    - **Date:** 2026-12-02 09:59
    - **Duration:** 12:34

    ## Chapters

    - [00:01] Invoices

    ## Transcript

    **[00:01] Maya Lee:** Joel, can you send the invoice by Friday?

    **[00:05] Joel:** Yes, I will.

    **[00:09] Remote 2:** Sounds good.
    """)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "home"
        self.config = self.home / ".config"
        self.state = self.home / ".local/state"
        self.log = self.tmp / "log"
        self.bin = self.tmp / "bin"
        for d in (self.home, self.config, self.state, self.log, self.bin):
            d.mkdir(parents=True)
        for name, body in [("omarchy-meeting-recorder", FAKE_RECORDER),
                           ("wl-copy", FAKE_WL_COPY), ("zenity", FAKE_ZENITY),
                           ("ffprobe", FAKE_FFPROBE), ("ffmpeg", FAKE_FFMPEG),
                           ("notify-send", FAKE_NOTIFY), ("omarchy-menu-select", FAKE_MENU_SELECT),
                           ("omarchy-menu-input", FAKE_MENU_INPUT)]:
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)

        self.vault = self.tmp / "My Vault"
        self.vault.mkdir()
        self.prompts = self.tmp / "prompts"
        self.prompts.mkdir()
        (self.prompts / "action-items.md").write_text("# Action items\n\nList the action items.\n")
        (self.prompts / "notes.md").write_text("# Meeting notes\n\nWrite notes.\n")
        for special in ("ask", "speakers", "since-last-time", "notes.family", "notes.voice-note"):
            shipped = SHIPPED_PROMPTS / f"{special}.md"
            if shipped.exists():
                (self.prompts / shipped.name).write_text(shipped.read_text())

        self.meeting = self.tmp / "meetings/202612020959 Weekly sync"
        self.meeting.mkdir(parents=True)
        (self.meeting / "transcript.md").write_text(TRANSCRIPT)
        (self.meeting / "Weekly sync.meeting-recorder").write_text(json.dumps(
            {"title": "Weekly sync", "speakers": ["Maya Lee", "Joel", "Remote 2"]}))

    def env(self, **extra):
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.config),
            "XDG_STATE_HOME": str(self.state),
            "FAKE_LOG": str(self.log),
            "MEETING_ANALYZE_PROMPTS": str(self.prompts),
            "MEETING_ANALYZE_ME": "Joel",
            "MEETING_ANALYZE_FOREGROUND": "1",
            "TZ": "UTC",
            "OBSIDIAN_VAULT": str(self.vault),
            "MEETING_DIR": str(self.meeting),
            "MEETING_TRANSCRIPT": str(self.meeting / "transcript.md"),
            "MEETING_MANIFEST": str(self.meeting / "Weekly sync.meeting-recorder"),
            "MEETING_TITLE": "Weekly sync",
            "MEETING_DATE": "2026-12-02 09:59",
            "MEETING_DURATION": "754",
            "MEETING_SPEAKERS": "Maya Lee\nJoel\nRemote 2",
        }
        env.update({k: v for k, v in extra.items() if v is not None})
        for k, v in extra.items():
            if v is None:
                env.pop(k, None)
        return env

    def run_script(self, *args, **env):
        return subprocess.run([str(SCRIPT), *args], cwd=self.meeting, env=self.env(**env),
                              capture_output=True, text=True)

    def notes_dir(self):
        return self.vault / "voice/Omarchy Meeting Recorder"

    def the_note(self):
        notes = list(self.notes_dir().glob("*.md"))
        self.assertEqual(len(notes), 1, notes)
        return notes[0]

    def last_line(self, text):
        return text.strip().splitlines()[-1]


class WritesTheNote(Base):
    def test_a_first_run_writes_one_note_in_the_vault(self):
        r = self.run_script("action-items", FAKE_ANSWER="- [ ] **Joel**: send the invoice")
        self.assertEqual(r.returncode, 0, r.stderr)
        note = self.the_note()
        self.assertEqual(note.name, "2026-12-02 Weekly sync.md")
        text = note.read_text()
        self.assertIn("source: omarchy-meeting-recorder", text)
        self.assertIn('recording: "202612020959 Weekly sync"', text)
        self.assertIn("date: 2026-12-02", text)
        self.assertIn('  - "[[Maya Lee]]"', text)
        self.assertNotIn("[[Joel]]", text)       # you are not a link
        self.assertNotIn("[[Remote 2]]", text)   # unnamed speakers are not people
        self.assertIn("## Action items", text)
        self.assertIn("- [ ] **Joel**: send the invoice", text)
        self.assertIn("## Transcript", text)
        self.assertIn("**[00:05] Joel:** Yes, I will.", text)
        self.assertIn("- [00:01] Invoices", text)
        self.assertFalse((self.meeting / "analysis").exists())

    def test_the_last_line_is_an_obsidian_link_to_the_note(self):
        r = self.run_script("action-items", FAKE_ANSWER="- [ ] x")
        line = self.last_line(r.stdout)
        url = next(w for w in line.split() if w.startswith("obsidian://"))
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        self.assertEqual(query["vault"], ["My Vault"])
        self.assertEqual(query["file"], ["voice/Omarchy Meeting Recorder/2026-12-02 Weekly sync"])

    def test_a_long_title_still_fits_the_apps_200_character_line(self):
        title = "Quarterly planning with the whole regional operations team " * 3
        r = self.run_script("action-items", FAKE_ANSWER="x", MEETING_TITLE=title)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertLessEqual(len(self.the_note().stem), 80)
        line = self.last_line(r.stdout)
        url = next(w for w in line.split() if w.startswith("obsidian://"))
        self.assertIn(url, line[:200])

    def test_the_answer_is_copied(self):
        self.run_script("action-items", FAKE_ANSWER="- [ ] send it")
        self.assertIn("send it", (self.log / "clipboard").read_text())

    def test_the_prompt_has_the_meeting_and_the_transcript_goes_on_stdin(self):
        self.run_script("action-items", FAKE_ANSWER="x")
        prompt = (self.log / "prompt").read_text()
        self.assertIn("List the action items.", prompt)
        self.assertIn("Weekly sync", prompt)
        self.assertIn("Maya Lee", prompt)
        self.assertEqual((self.log / "stdin").read_text(), TRANSCRIPT)

    def test_context_and_people_files_in_the_vault_go_into_the_prompt(self):
        ctx = self.vault / "Z/meeting-recorder"
        ctx.mkdir(parents=True)
        (ctx / "context.md").write_text("Joel is a race director.")
        (ctx / "people.md").write_text("Maya Lee: accountant")
        self.run_script("action-items", FAKE_ANSWER="x")
        prompt = (self.log / "prompt").read_text()
        self.assertIn("Joel is a race director.", prompt)
        self.assertIn("Maya Lee: accountant", prompt)


class UpdatesTheNote(Base):
    def test_a_rerun_replaces_its_section_and_keeps_your_edits(self):
        self.run_script("action-items", FAKE_ANSWER="- [ ] old task")
        note = self.the_note()
        note.write_text(note.read_text().replace("<!-- claude:transcript -->", "My own thoughts.\n\n<!-- claude:transcript -->", 1)
                        + "\nA line I added at the end.\n")
        r = self.run_script("action-items", FAKE_ANSWER="- [ ] new task")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.the_note().read_text()
        self.assertNotIn("old task", text)
        self.assertIn("new task", text)
        self.assertIn("My own thoughts.", text)
        self.assertIn("A line I added at the end.", text)
        self.assertEqual(text.count("## Action items"), 1)
        self.assertEqual(text.count("**[00:05] Joel:**"), 1)

    def test_a_renamed_note_is_still_found(self):
        self.run_script("action-items", FAKE_ANSWER="- [ ] a")
        self.the_note().rename(self.notes_dir() / "Renamed by hand.md")
        r = self.run_script("action-items", FAKE_ANSWER="- [ ] b")
        note = self.the_note()
        self.assertEqual(note.name, "Renamed by hand.md")
        self.assertIn("Renamed%20by%20hand", r.stdout)

    def test_sections_keep_their_order_whatever_runs_first(self):
        self.run_script("action-items", FAKE_ANSWER="ACTIONS")
        self.run_script("notes", FAKE_ANSWER="NOTES")
        text = self.the_note().read_text()
        self.assertLess(text.index("NOTES"), text.index("ACTIONS"))
        self.assertLess(text.index("ACTIONS"), text.index("## Transcript"))

    def test_a_renamed_speaker_shows_up_in_the_transcript_and_people(self):
        self.run_script("action-items", FAKE_ANSWER="x")
        (self.meeting / "transcript.md").write_text(TRANSCRIPT.replace("Remote 2", "Sam Ortiz"))
        self.run_script("action-items", FAKE_ANSWER="x", MEETING_SPEAKERS="Maya Lee\nJoel\nSam Ortiz")
        text = self.the_note().read_text()
        self.assertIn("**[00:09] Sam Ortiz:**", text)
        self.assertNotIn("Remote 2", text)
        self.assertIn('  - "[[Sam Ortiz]]"', text)

    def with_highlights(self):
        highlighted = TRANSCRIPT.replace("## Transcript", "## Highlights\n\n"
                                    "- [00:03] Maya Lee: Joel, can you send the invoice by Friday?\n\n"
                                    "## Transcript")
        (self.meeting / "transcript.md").write_text(highlighted)

    def with_screenshot(self):
        shots = self.meeting / "screenshots"
        shots.mkdir()
        (shots / "chart.png").write_bytes(b"png")
        (self.meeting / "transcript.md").write_text(TRANSCRIPT.replace(
            "**[00:05] Joel:**",
            "![Screenshot 00:03](screenshots/chart.png)\n\n**[00:05] Joel:**"))

    def test_screenshots_show_in_the_note_where_they_were_taken(self):
        self.with_screenshot()
        r = self.run_script("action-items", FAKE_ANSWER="- [ ] x")
        self.assertEqual(r.returncode, 0, r.stderr)
        stored = self.notes_dir() / "screenshots/202612020959 Weekly sync/chart.png"
        self.assertEqual(stored.read_bytes(), b"png")
        text = self.the_note().read_text()
        self.assertIn("**[00:01] Maya Lee:** Joel, can you send the invoice by Friday?\n\n"
                      "![[voice/Omarchy Meeting Recorder/screenshots/202612020959 Weekly sync/chart.png]]\n\n"
                      "**[00:05] Joel:**", text)
        self.assertNotIn("](screenshots/", text)
        # A rerun neither doubles nor breaks it.
        self.run_script("action-items", FAKE_ANSWER="- [ ] again")
        self.assertEqual(self.the_note().read_text().count("chart.png"), 1)

    def test_a_screenshot_that_is_gone_stays_as_it_was(self):
        self.with_screenshot()
        (self.meeting / "screenshots/chart.png").unlink()
        r = self.run_script("action-items", FAKE_ANSWER="- [ ] x")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("![Screenshot 00:03](screenshots/chart.png)", self.the_note().read_text())
        self.assertFalse((self.notes_dir() / "screenshots").exists())

    def test_highlights_go_into_the_note_near_the_top(self):
        self.with_highlights()
        r = self.run_script("action-items", FAKE_ANSWER="- [ ] send the invoice")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.the_note().read_text()
        self.assertIn("## Highlights\n\n- [00:03] Maya Lee: Joel, can you send the invoice by Friday?",
                      text)
        self.assertLess(text.index("## Highlights"), text.index("## Action items"))
        self.assertEqual(text.count("## Highlights"), 1)
        self.run_script("action-items", FAKE_ANSWER="- [ ] again")
        self.assertEqual(self.the_note().read_text().count("## Highlights"), 1)

    def test_highlights_are_pointed_out_to_claude(self):
        self.with_highlights()
        self.run_script("notes", FAKE_ANSWER="Notes.")
        prompt = (self.log / "prompt").read_text()
        self.assertIn("I highlighted these moments while recording", prompt)
        self.assertIn("- [00:03] Maya Lee: Joel, can you send", prompt)

    def test_without_highlights_there_is_no_section_or_mention(self):
        self.run_script("notes", FAKE_ANSWER="Notes.")
        self.assertNotIn("## Highlights", self.the_note().read_text())
        self.assertNotIn("I highlighted", (self.log / "prompt").read_text())

    def test_a_failure_leaves_the_note_alone(self):
        self.run_script("action-items", FAKE_ANSWER="- [ ] keep me")
        before = self.the_note().read_text()
        r = self.run_script("action-items", FAKE_ANSWER="x", FAKE_FAIL="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.last_line(r.stderr), "Claude is not logged in")
        self.assertEqual(self.the_note().read_text(), before)

    def test_an_empty_answer_is_a_failure(self):
        r = self.run_script("action-items", FAKE_ANSWER="  ")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(self.notes_dir().exists() and list(self.notes_dir().glob("*.md")))


class FindsTheVault(Base):
    def saved(self):
        return self.config / "meeting-analyze/vault"

    def obsidian_json(self, *paths):
        d = self.config / "obsidian"
        d.mkdir(parents=True, exist_ok=True)
        (d / "obsidian.json").write_text(json.dumps(
            {"vaults": {str(i): {"path": str(p)} for i, p in enumerate(paths)}}))

    def test_the_saved_vault_for_this_machine(self):
        self.saved().parent.mkdir(parents=True)
        self.saved().write_text(f"{self.vault}\n")
        r = self.run_script("action-items", FAKE_ANSWER="x", OBSIDIAN_VAULT=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.the_note()

    def test_the_only_vault_obsidian_knows_is_used_and_saved(self):
        self.obsidian_json(self.vault)
        r = self.run_script("action-items", FAKE_ANSWER="x", OBSIDIAN_VAULT=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.the_note()
        self.assertEqual(self.saved().read_text().strip(), str(self.vault))

    def test_several_vaults_ask_you_to_pick_one(self):
        other = self.tmp / "Other"
        other.mkdir()
        self.obsidian_json(self.vault, other)
        r = self.run_script("action-items", FAKE_ANSWER="x", OBSIDIAN_VAULT=None)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Set Obsidian vault for this machine", self.last_line(r.stderr))

    def test_no_vault_at_all(self):
        r = self.run_script("action-items", FAKE_ANSWER="x", OBSIDIAN_VAULT=None)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Set Obsidian vault for this machine", self.last_line(r.stderr))

    def test_a_saved_vault_that_is_gone_is_an_error(self):
        self.saved().parent.mkdir(parents=True)
        self.saved().write_text(f"{self.tmp / 'gone'}\n")
        r = self.run_script("action-items", FAKE_ANSWER="x", OBSIDIAN_VAULT=None)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Set Obsidian vault for this machine", self.last_line(r.stderr))

    def test_set_vault_picks_from_obsidians_list(self):
        other = self.tmp / "Other"
        other.mkdir()
        self.obsidian_json(self.vault, other)
        r = self.run_script("set-vault", FAKE_MENU=str(other), OBSIDIAN_VAULT=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.saved().read_text().strip(), str(other))
        self.assertIn(str(self.vault), (self.log / "menu-options").read_text())
        self.assertIn("Other", self.last_line(r.stdout))
        self.assertFalse((self.log / "zenity-args").exists())

    def test_set_vault_to_a_folder_obsidian_does_not_list(self):
        other = self.tmp / "Elsewhere"
        other.mkdir()
        self.obsidian_json(self.vault)
        r = self.run_script("set-vault", FAKE_MENU="Another folder…", FAKE_INPUT=str(other),
                            OBSIDIAN_VAULT=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.saved().read_text().strip(), str(other))

    def test_set_vault_cancelled(self):
        self.obsidian_json(self.vault)
        r = self.run_script("set-vault", OBSIDIAN_VAULT=None)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(self.saved().exists())


class Errors(Base):
    def test_an_unknown_kind_lists_the_known_ones(self):
        r = self.run_script("no-such-kind", FAKE_ANSWER="x")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("action-items", r.stderr)

    def test_outside_the_app_it_explains_itself(self):
        r = self.run_script("action-items", MEETING_TRANSCRIPT=None)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Meeting Recorder action", r.stderr)

    def test_shipped_prompts_exist(self):
        for kind in ("notes", "action-items", "takeaways", "follow-up-email", "ask",
                     "speakers", "since-last-time", "notes.family", "notes.voice-note"):
            self.assertTrue((SHIPPED_PROMPTS / f"{kind}.md").read_text().startswith("# "), kind)

    def test_every_action_in_the_config_has_a_command_that_exists(self):
        config = (SHIPPED_PROMPTS.parent / "config.toml").read_text()
        for arg in ("notes", "action-items", "takeaways", "follow-up-email", "ask",
                    "speakers", "set-vault", "type", "preview", "import", "recordings"):
            self.assertIn(f'"~/.local/bin/meeting-analyze {arg}"', config)


class NamesSpeakers(Base):
    def manifest(self):
        return json.loads((self.meeting / "Weekly sync.meeting-recorder").read_text())

    def test_confirmed_names_go_into_the_transcript_and_the_manifest(self):
        r = self.run_script("speakers", FAKE_ANSWER='{"Remote 2": "Sam Ortiz"}',
                            FAKE_MENU='["Remote 2 → Sam Ortiz"]')
        self.assertEqual(r.returncode, 0, r.stderr)
        transcript = (self.meeting / "transcript.md").read_text()
        self.assertIn("**[00:09] Sam Ortiz:** Sounds good.", transcript)
        self.assertNotIn("Remote 2", transcript)
        self.assertEqual(self.manifest()["speakers"], ["Maya Lee", "Joel", "Sam Ortiz"])
        self.assertIn("Remote 2 → Sam Ortiz", (self.log / "menu-options").read_text())
        args = (self.log / "menu-args").read_text()
        self.assertIn("--multiple", args)
        self.assertIn("--selected Remote 2 → Sam Ortiz", args)
        self.assertIn("Sam Ortiz", self.last_line(r.stdout))
        self.assertFalse((self.log / "zenity-args").exists())

    def test_an_unticked_name_keeps_the_label(self):
        r = self.run_script("speakers", FAKE_ANSWER='{"Remote 2": "Sam Ortiz"}', FAKE_MENU="[]")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("**[00:09] Remote 2:**", (self.meeting / "transcript.md").read_text())
        self.assertIn("No names changed", self.last_line(r.stdout))

    def test_cancel_changes_nothing(self):
        r = self.run_script("speakers", FAKE_ANSWER='{"Remote 2": "Sam Ortiz"}')
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual((self.meeting / "transcript.md").read_text(), TRANSCRIPT)
        self.assertEqual(self.last_line(r.stderr), "Cancelled")

    def test_an_answer_in_a_code_block_and_unknown_labels(self):
        answer = '```json\n{"Remote 2": "Sam Ortiz", "Maya Lee": "Someone", "Speaker 9": "X"}\n```'
        self.run_script("speakers", FAKE_ANSWER=answer, FAKE_MENU='["Remote 2 → Sam Ortiz"]')
        shown = (self.log / "menu-options").read_text()
        self.assertIn("Remote 2 → Sam Ortiz", shown)
        self.assertNotIn("Maya Lee →", shown)
        self.assertNotIn("Speaker 9", shown)

    def test_when_claude_cannot_tell_there_is_no_dialog(self):
        r = self.run_script("speakers", FAKE_ANSWER="{}", FAKE_MENU='["x"]')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.log / "menu-args").exists())
        self.assertIn("Remote 2", self.last_line(r.stdout))

    def test_everyone_named_already_does_not_ask_claude(self):
        r = self.run_script("speakers", FAKE_ANSWER="{}", MEETING_SPEAKERS="Maya Lee\nJoel")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.log / "prompt").exists())

    def test_the_prompt_has_the_unnamed_labels_and_the_people_file(self):
        ctx = self.vault / "Z/meeting-recorder"
        ctx.mkdir(parents=True)
        (ctx / "people.md").write_text("Sam Ortiz: designer")
        self.run_script("speakers", FAKE_ANSWER="{}")
        prompt = (self.log / "prompt").read_text()
        self.assertIn("Remote 2", prompt)
        self.assertIn("Sam Ortiz: designer", prompt)

    def test_the_vault_note_follows_the_rename(self):
        self.run_script("action-items", FAKE_ANSWER="x")
        self.run_script("speakers", FAKE_ANSWER='{"Remote 2": "Sam Ortiz"}',
                        FAKE_MENU='["Remote 2 → Sam Ortiz"]')
        text = self.the_note().read_text()
        self.assertIn("**[00:09] Sam Ortiz:**", text)
        self.assertIn('"[[Sam Ortiz]]"', text)


class AsksAnything(Base):
    def test_your_question_goes_to_claude_and_the_answer_into_the_note(self):
        r = self.run_script("ask", FAKE_INPUT="What did Maya want?", FAKE_ANSWER="The invoice.")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("What did Maya want?", (self.log / "prompt").read_text())
        text = self.the_note().read_text()
        self.assertIn("## Ask: What did Maya want?", text)
        self.assertIn("The invoice.", text)
        self.assertLess(text.index("The invoice."), text.index("## Transcript"))
        self.assertFalse((self.log / "menu-args").exists())  # nothing asked before: straight to typing
        self.assertFalse((self.log / "zenity-args").exists())

    def test_the_same_question_replaces_a_new_one_adds(self):
        self.run_script("ask", FAKE_INPUT="Q one", FAKE_ANSWER="A1")
        self.run_script("ask", FAKE_MENU="New question…", FAKE_INPUT="Q two", FAKE_ANSWER="A2")
        self.run_script("ask", FAKE_MENU="Q one", FAKE_ANSWER="A1 again")  # picked from the list
        text = self.the_note().read_text()
        self.assertEqual(text.count("## Ask: Q one"), 1)
        self.assertIn("A1 again", text)
        self.assertNotIn("A1\n", text)
        self.assertIn("A2", text)

    def test_recent_questions_are_offered_newest_first(self):
        self.run_script("ask", FAKE_INPUT="Earlier question", FAKE_ANSWER="x")
        self.run_script("ask", FAKE_MENU="New question…", FAKE_INPUT="Later", FAKE_ANSWER="x")
        self.run_script("ask", FAKE_ANSWER="x")  # cancelled at the list
        offered = (self.log / "menu-options").read_text().splitlines()
        self.assertEqual(offered[:3], ["New question…", "Later", "Earlier question"])

    def test_cancel_or_empty_asks_nothing(self):
        for typed in (None, "", "   "):
            env = {"FAKE_ANSWER": "x"}
            if typed is not None:
                env["FAKE_INPUT"] = typed
            r = self.run_script("ask", **env)
            self.assertNotEqual(r.returncode, 0)
            self.assertFalse((self.log / "prompt").exists())


class ChecksQuotes(Base):
    ANSWER = "\n".join([
        '- "can you send the invoice by friday" (Maya Lee) [00:01]',
        '- "We will double the budget next year" (Maya Lee) [00:03]',
        '- Maya said it was "a total disaster for everyone" overall.',
        '- "Yes, I will" (Joel) [00:01]',
        '- Joel agreed [00:06].',
        '- Something at [45:00].',
        '- It "sounds good" to them.',
    ])

    def text(self):
        r = self.run_script("action-items", FAKE_ANSWER=self.ANSWER)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.output = r.stdout
        body = self.the_note().read_text()
        return body.split("<!-- claude:action-items -->")[1].split("<!-- /claude:action-items -->")[0]

    def test_quotes_and_timestamps(self):
        text = self.text()
        self.assertIn('"can you send the invoice by friday" (Maya Lee) [00:01]', text)
        self.assertNotIn("double the budget", text)
        self.assertIn("it was *a total disaster for everyone* overall", text)
        self.assertIn('"Yes, I will" (Joel) [00:05]', text)
        self.assertIn("Joel agreed [00:05].", text)
        self.assertNotIn("45:00", text)
        self.assertIn("- Something at.", text)
        self.assertIn('It "sounds good" to them.', text)  # too short to check
        self.assertIn("quote", self.last_line(self.output))


class FollowsUp(Base):
    def other_meeting(self, id, title, date, speakers):
        d = self.tmp / "meetings" / id
        d.mkdir(parents=True)
        (d / "transcript.md").write_text(TRANSCRIPT)
        return {"MEETING_DIR": str(d), "MEETING_TRANSCRIPT": str(d / "transcript.md"),
                "MEETING_MANIFEST": None, "MEETING_TITLE": title, "MEETING_DATE": date,
                "MEETING_SPEAKERS": speakers}

    def test_notes_say_what_happened_since_the_last_meeting_with_them(self):
        before = self.other_meeting("202611251000 Weekly sync", "Weekly sync", "2026-11-25 10:00",
                                    "Maya Lee\nJoel")
        self.run_script("notes", FAKE_ANSWER="OLD NOTES", **before)
        old = self.the_note()
        (self.log / "prompts").unlink()
        self.run_script("notes", FAKE_ANSWER="NEW")
        prompts = (self.log / "prompts").read_text()
        self.assertIn("OLD NOTES", prompts)
        new = next(f for f in self.notes_dir().glob("*.md") if f != old)
        text = new.read_text()
        self.assertIn("## Since last time", text)
        self.assertIn(f"[[{old.stem}]]", text)
        self.assertLess(text.index("## Since last time"), text.index("## Meeting notes"))
        self.assertIn(f"[[{new.stem}]]", old.read_text())

    def test_no_earlier_meeting_with_them_means_one_call(self):
        before = self.other_meeting("202611251000 Other", "Other", "2026-11-25 10:00",
                                    "Pat Doe\nJoel")
        self.run_script("notes", FAKE_ANSWER="OLD", **before)
        (self.log / "prompts").unlink()
        self.run_script("notes", FAKE_ANSWER="NEW")
        self.assertEqual((self.log / "prompts").read_text().count("====="), 1)

    def test_a_later_meeting_is_not_last_time(self):
        after = self.other_meeting("202612091000 Weekly sync", "Weekly sync", "2026-12-09 10:00",
                                   "Maya Lee\nJoel")
        self.run_script("notes", FAKE_ANSWER="LATER", **after)
        (self.log / "prompts").unlink()
        self.run_script("notes", FAKE_ANSWER="NEW")
        self.assertEqual((self.log / "prompts").read_text().count("====="), 1)


class RecordingTypes(Base):
    def type_file(self):
        return self.meeting / ".meeting-analyze.json"

    def test_a_meeting_uses_the_plain_notes_prompt(self):
        self.run_script("notes", FAKE_ANSWER="x")
        self.assertIn("Write notes.", (self.log / "prompt").read_text())

    def test_set_type_then_notes_are_written_for_that_type(self):
        self.run_script("notes", FAKE_ANSWER="MEETING NOTES")
        r = self.run_script("type", FAKE_MENU="Family conversation")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(self.type_file().read_text())["type"], "family")
        self.assertIn("Family conversation", self.last_line(r.stdout))
        self.run_script("notes", FAKE_ANSWER="FAMILY NOTES")
        prompt = (self.log / "prompt").read_text()
        shipped = (SHIPPED_PROMPTS / "notes.family.md").read_text().splitlines()[2]
        self.assertIn(shipped, prompt)
        text = self.the_note().read_text()
        self.assertEqual(text.count("<!-- claude:notes -->"), 1)
        self.assertIn("FAMILY NOTES", text)
        self.assertNotIn("MEETING NOTES", text)

    def test_the_type_menu_marks_the_current_type(self):
        self.type_file().write_text('{"type": "voice-note"}')
        self.run_script("type", FAKE_MENU="Meeting")
        self.assertIn("--selected Personal voice note", (self.log / "menu-args").read_text())
        self.assertEqual((self.log / "menu-options").read_text().splitlines(),
                         ["Meeting", "Family conversation", "Personal voice note"])
        self.assertEqual(json.loads(self.type_file().read_text())["type"], "meeting")
        self.assertFalse((self.log / "zenity-args").exists())

    def test_cancel_keeps_the_type(self):
        r = self.run_script("type")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(self.type_file().exists())

    def test_type_variants_are_not_analyses_of_their_own(self):
        r = self.run_script("nope", FAKE_ANSWER="x")
        self.assertNotIn("notes.family", r.stderr)


class Imports(Base):
    def memo(self, name="2026-02-10 11-32.m4a"):
        d = self.tmp / "Voice Memos"
        d.mkdir(exist_ok=True)
        f = d / name
        f.write_bytes(b"m4a")
        return f

    def meetings(self):
        return sorted((self.home / "Documents/Meetings").glob("*"))

    def test_an_imported_memo_becomes_a_meeting(self):
        memo = self.memo()
        r = self.run_script("import", "--type", "family", str(memo))
        self.assertEqual(r.returncode, 0, r.stderr)
        [m] = self.meetings()
        self.assertEqual(m.name, "202602101958 2026-02-10 11-32")
        self.assertTrue((m / "audio.ogg").exists())
        self.assertTrue((m / ".tracks/source.ogg").exists())
        transcript = (m / "transcript.md").read_text()
        self.assertTrue(transcript.startswith("# 2026-02-10 11-32\n"))
        self.assertIn("- **Date:** 2026-02-10 19:58", transcript)
        self.assertIn("**[00:04] Speaker 2:** Hi Grandma.", transcript)
        manifest = json.loads(next(m.glob("*.meeting-recorder")).read_text())
        self.assertEqual(manifest["imported"], "2026-02-10 11-32.m4a")
        self.assertEqual(manifest["speakers"], ["Speaker 1", "Speaker 2"])
        self.assertEqual(manifest["labels"], ["Speaker 1", "Speaker 2"])
        self.assertEqual(manifest["format"], "mono")
        self.assertEqual(manifest["language"], "en")
        self.assertEqual(manifest["duration_secs"], 65)
        self.assertEqual(manifest["started_at"], 1770753522)
        self.assertEqual(manifest["title"], "2026-02-10 11-32")
        self.assertEqual(json.loads((m / ".meeting-analyze.json").read_text())["type"], "family")
        self.assertFalse((self.log / "prompt").exists())  # no Claude on import

    def test_files_get_normal_permissions(self):
        self.run_script("import", str(self.memo()))
        [m] = self.meetings()
        self.assertEqual((m / "transcript.md").stat().st_mode & 0o777, 0o644)
        self.run_script("action-items", FAKE_ANSWER="x")
        self.assertEqual(self.the_note().stat().st_mode & 0o777, 0o644)

    def test_importing_the_same_memo_again_is_skipped(self):
        memo = self.memo()
        self.run_script("import", str(memo))
        r = self.run_script("import", str(memo))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.meetings()), 1)
        self.assertEqual((self.log / "transcribed").read_text().count("\n"), 1)
        self.assertIn("skipped", r.stdout.lower())

    def test_a_failed_memo_leaves_no_folder_and_the_rest_still_import(self):
        bad, good = self.memo("broken.m4a"), self.memo("good.m4a")
        self.run_script("import", str(bad), str(good))
        names = [m.name for m in self.meetings()]
        self.assertEqual(len(names), 1)
        self.assertTrue(names[0].endswith(" good"))
        self.assertIn("broken.m4a", (self.log / "notified").read_text())

    def test_the_done_notification_does_not_promise_ctrl_f(self):
        self.run_script("import", str(self.memo()))
        self.assertNotIn("Ctrl+F", (self.log / "notified").read_text())

    def test_without_files_it_offers_recent_audio_and_asks_the_type(self):
        downloads = self.home / "Downloads"
        downloads.mkdir()
        for name in ("a.m4a", "b.mp3", "notes.txt"):
            (downloads / name).write_text("x")
        meetings = self.home / "Documents/Meetings/202601010000 Old"
        meetings.mkdir(parents=True)
        (meetings / "audio.ogg").write_text("x")  # a meeting's own audio is not offered
        r = self.run_script("import", FAKE_MENU='["a.m4a\\tDownloads", "b.mp3\\tDownloads"]',
                            FAKE_MENU_2="Family conversation")
        self.assertEqual(r.returncode, 0, r.stderr)
        made = [m for m in self.meetings() if not m.name.endswith(" Old")]
        self.assertEqual(len(made), 2)
        self.assertEqual(json.loads((made[0] / ".meeting-analyze.json").read_text())["type"], "family")
        offered = (self.log / "menu-options-all").read_text()
        self.assertIn("a.m4a\tDownloads", offered)
        self.assertNotIn("notes.txt", offered)
        self.assertNotIn("audio.ogg", offered)
        self.assertIn("--multiple", (self.log / "menu-args").read_text().splitlines()[0])
        self.assertFalse((self.log / "zenity-args").exists())

    def test_picker_cancelled_imports_nothing(self):
        r = self.run_script("import")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.meetings(), [])

    def test_the_default_type_is_meeting(self):
        self.run_script("import", str(self.memo()))
        [m] = self.meetings()
        self.assertEqual(json.loads((m / ".meeting-analyze.json").read_text())["type"], "meeting")


class ThePanel(Base):
    """Analyses show in the recorder's side panel (notes.md), no dialog needed."""

    def notes_md(self):
        return self.meeting / "notes.md"

    def on_screen(self):
        return json.dumps({"state": "done", "folder": str(self.meeting)})

    def opened(self):
        f = self.log / "opened"
        return f.read_text() if f.exists() else ""

    def test_an_analysis_shows_beside_the_transcript_when_the_meeting_is_on_screen(self):
        r = self.run_script("action-items", FAKE_ANSWER="- [ ] send the invoice",
                            FAKE_WATCH=self.on_screen())
        self.assertEqual(r.returncode, 0, r.stderr)
        shown = self.notes_md().read_text()
        self.assertIn("ACTION ITEMS", shown)
        self.assertIn("☐ send the invoice", shown)
        self.assertIn(f"open {self.meeting}", self.opened())
        self.assertFalse((self.log / "zenity-args").exists())
        self.assertIn("obsidian://", self.last_line(r.stdout))

    def test_another_meeting_on_screen_is_left_alone(self):
        other = json.dumps({"state": "done", "folder": "/elsewhere/202601010000 Other"})
        self.run_script("action-items", FAKE_ANSWER="- [ ] x", FAKE_WATCH=other)
        self.assertEqual(self.opened(), "")
        self.assertIn("☐ x", self.notes_md().read_text())  # there next time it opens
        self.run_script("takeaways", FAKE_ANSWER="y")       # nothing on screen at all
        self.assertEqual(self.opened(), "")

    def test_every_analysis_is_one_paragraph_in_note_order(self):
        (self.prompts / "takeaways.md").write_text("# Key takeaways\n\nTakeaways.\n")
        answer = "### Joel\n\n- [ ] **Send** the invoice\n\n- [x] Done thing"
        self.run_script("action-items", FAKE_ANSWER=answer)
        self.run_script("notes", FAKE_ANSWER="Some notes\n\nMore notes")
        self.run_script("takeaways", FAKE_ANSWER="**Bold** point")
        shown = self.notes_md().read_text()
        paragraphs = [p for p in shown.split("\n\n") if p.strip()]
        body = [p for p in paragraphs if not p.startswith("────")]
        self.assertEqual([p.splitlines()[0] for p in body][:3],
                         ["MEETING NOTES", "ACTION ITEMS", "KEY TAKEAWAYS"])
        self.assertNotIn("#", shown)
        self.assertNotIn("**", shown)
        self.assertIn("☐ Send the invoice", shown)
        self.assertIn("☑ Done thing", shown)
        self.assertNotIn("TRANSCRIPT", shown)
        self.assertNotIn("CHAPTERS", shown)

    def test_a_rerun_replaces_its_part_and_your_notes_stay_below(self):
        self.notes_md().write_text("Agenda: invoices\n")
        self.run_script("action-items", FAKE_ANSWER="- [ ] first")
        self.run_script("action-items", FAKE_ANSWER="- [ ] second")
        shown = self.notes_md().read_text()
        self.assertTrue(shown.rstrip().endswith("Agenda: invoices"), shown)
        self.assertEqual(shown.count("Agenda: invoices"), 1)
        self.assertIn("second", shown)
        self.assertNotIn("first", shown)
        self.assertEqual(shown.count("ACTION ITEMS"), 1)

    def test_what_you_type_below_the_analyses_is_kept(self):
        self.run_script("action-items", FAKE_ANSWER="- [ ] x")
        self.notes_md().write_text(self.notes_md().read_text() + "Call Maya back\n")
        self.run_script("action-items", FAKE_ANSWER="- [ ] y")
        shown = self.notes_md().read_text()
        self.assertTrue(shown.rstrip().endswith("Call Maya back"), shown)
        self.assertIn("☐ y", shown)

    def test_the_old_single_section_preview_is_replaced_keeping_your_notes(self):
        self.notes_md().write_text("──────── Preview from Obsidian ────────\nOLD\n\nAgenda: invoices\n")
        self.run_script("action-items", FAKE_ANSWER="- [ ] new")
        shown = self.notes_md().read_text()
        self.assertNotIn("OLD", shown)
        self.assertNotIn("Preview from Obsidian", shown)
        self.assertTrue(shown.rstrip().endswith("Agenda: invoices"), shown)

    def test_show_analyses_here_for_a_meeting_opened_later(self):
        r = self.run_script("preview")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no analyses", self.last_line(r.stderr).lower())
        self.run_script("action-items", FAKE_ANSWER="- [ ] x")
        self.notes_md().unlink()
        r = self.run_script("preview")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("☐ x", self.notes_md().read_text())
        self.assertIn(f"open {self.meeting}", self.opened())  # asked for: always shown
        self.assertFalse((self.log / "zenity-args").exists())

    def test_highlights_stay_on_the_left_not_in_the_panel(self):
        (self.meeting / "transcript.md").write_text(TRANSCRIPT.replace(
            "## Transcript", "## Highlights\n\n- [00:03] Maya Lee: Joel, can you\n\n## Transcript"))
        self.run_script("action-items", FAKE_ANSWER="- [ ] x")
        self.assertNotIn("HIGHLIGHTS", self.notes_md().read_text())


class PastRecordings(Base):
    def add(self, folder, title, started_at, minutes, speakers, kind=None, manifest=True):
        d = self.home / "Documents/Meetings" / folder
        d.mkdir(parents=True)
        (d / "transcript.md").write_text(f"# {title}\n")
        if manifest:
            (d / f"{title}.meeting-recorder").write_text(json.dumps(
                {"title": title, "started_at": started_at, "duration_secs": minutes * 60,
                 "speakers": speakers}))
        if kind:
            (d / ".meeting-analyze.json").write_text(json.dumps({"type": kind}))
        return d

    def setUp(self):
        super().setUp()
        # 2026-12-02 09:59 UTC and 2026-11-30 10:39 UTC
        self.coaching = self.add("202612020959 Coaching call", "Coaching call", 1796205540, 58,
                               ["Joel", "Sam Rivera"])
        self.dinner = self.add("202611301039 Dinner", "Dinner", 1796035140, 12,
                               ["Joel", "Speaker 2"], kind="family")
        self.old = self.add("202610081528 Meeting 15-28", "x", 0, 0, [], manifest=False)

    def options(self):
        return (self.log / "menu-options").read_text().splitlines()

    def test_lists_every_recording_newest_first(self):
        self.run_script("recordings")
        opts = self.options()
        self.assertEqual(len(opts), 3)
        self.assertIn("Coaching call", opts[0])
        self.assertIn("Dinner", opts[1])
        self.assertIn("Meeting 15-28", opts[2])  # no manifest: the folder name

    def test_each_row_says_when_how_long_who_and_type(self):
        self.run_script("recordings")
        coaching, dinner, _ = self.options()
        self.assertIn("Wed 2 Dec 2026, 09:59", coaching)
        self.assertIn("58 min", coaching)
        self.assertIn("Sam Rivera", coaching)
        self.assertNotIn("Joel", coaching.split("\t", 2)[-1])
        self.assertNotIn("Meeting", coaching.split("\t", 2)[-1])  # the default type is not shown
        self.assertIn("Family conversation", dinner)
        self.assertNotIn("Speaker 2", dinner)

    def test_rows_with_an_obsidian_note_say_so(self):
        folder = self.vault / "voice/Omarchy Meeting Recorder"
        folder.mkdir(parents=True)
        (folder / "a.md").write_text('---\nrecording: "202612020959 Coaching call"\n---\n')
        self.run_script("recordings")
        coaching, dinner, _ = self.options()
        self.assertIn("Obsidian", coaching)
        self.assertNotIn("Obsidian", dinner)

    def test_picking_one_opens_it_in_the_recorder(self):
        self.run_script("recordings")
        picked = self.options()[1].split("\t", 1)[1]  # what the menu returns: no icon
        r = self.run_script("recordings", FAKE_MENU=picked)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"open {self.dinner}", (self.log / "opened").read_text())

    def test_escape_opens_nothing(self):
        r = self.run_script("recordings")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.log / "opened").exists())

    def test_no_recordings_yet(self):
        for d in (self.coaching, self.dinner, self.old):
            for f in d.iterdir():
                f.unlink()
            d.rmdir()
        r = self.run_script("recordings")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("No recordings", self.last_line(r.stderr))
class PastRecordingsInTheArchive(Base):
    """The archive of another machine is mounted at the same path under ~."""
    add = PastRecordings.add
    options = PastRecordings.options

    def setUp(self):
        super().setUp()
        self.coaching = self.add("202612020959 Coaching call", "Coaching call", 1796205540, 58,
                               ["Joel", "Sam Rivera"])
        (self.config / "meeting-analyze").mkdir(parents=True, exist_ok=True)
        (self.config / "meeting-analyze/archive").write_text("homeserver:Audio/meetings\n")
        self.mount = self.home / "Audio/meetings"
        self.gone = self.mount / "202609010900 Spring review"
        self.gone.mkdir(parents=True)
        (self.gone / "Spring review.meeting-recorder").write_text(json.dumps(
            {"title": "Spring review", "started_at": 1788253200, "duration_secs": 600, "speakers": []}))
        (self.mount / self.coaching.name).mkdir()  # still here too: listed once

    def test_archived_recordings_are_listed_too_and_marked(self):
        self.run_script("recordings")
        opts = self.options()
        self.assertEqual(len(opts), 2)
        self.assertIn("Spring review", opts[1])
        self.assertIn("archive", opts[1])
        self.assertNotIn("archive", opts[0])

    def test_an_archived_recording_opens_from_the_archive(self):
        self.run_script("recordings")
        r = self.run_script("recordings", FAKE_MENU=self.options()[1].split("\t", 1)[1])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"open {self.gone}", (self.log / "opened").read_text())

    def test_without_the_mount_only_local_recordings_show(self):
        shutil.rmtree(self.mount.parent)
        self.run_script("recordings")
        self.assertEqual(len(self.options()), 1)


# ssh runs the command here, with $HOME as the remote home.
FAKE_SSH = """#!/bin/bash
echo "$1" >> "$FAKE_LOG/ssh-hosts"
if [ -n "${FAKE_SSH_DOWN:-}" ]; then echo "ssh: connect to host $1: No route to host" >&2; exit 255; fi
shift
cd "$HOME" && exec sh -c "$*"
"""
# An rsync that copies nothing, but still compares honestly.
FAKE_LAZY_RSYNC = """#!/bin/bash
case " $* " in *" --dry-run "*) exec /usr/bin/rsync "$@" ;; esac
exit 0
"""


class Archive(Base):
    def setUp(self):
        super().setUp()
        self.archive = self.tmp / "archive/meetings"
        self.archive.mkdir(parents=True)
        self.use_archive(self.archive)
        (self.meeting / ".tracks").mkdir()
        (self.meeting / ".tracks/mic.ogg").write_text("mic")
        (self.meeting / "audio.ogg").write_text("audio" * 300)

    def use_archive(self, where):
        f = self.config / "meeting-analyze/archive"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"{where}\n")

    def fake(self, name, body):
        (self.bin / name).write_text(body)
        (self.bin / name).chmod(0o755)

    def copied(self):
        return self.archive / self.meeting.name


class HandsOff(Archive):
    def test_the_meeting_folder_is_copied_to_the_archive(self):
        r = self.run_script("handoff")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.copied() / "transcript.md").read_text(), TRANSCRIPT)
        self.assertEqual((self.copied() / ".tracks/mic.ogg").read_text(), "mic")
        self.assertTrue((self.copied() / "Weekly sync.meeting-recorder").exists())
        self.assertEqual(self.last_line(r.stdout), "Copied to the archive, verified (2 KB)")
        self.assertTrue((self.meeting / "audio.ogg").exists())  # a copy, not a move

    def test_without_an_archive_it_says_how_to_set_one(self):
        (self.config / "meeting-analyze/archive").unlink()
        r = self.run_script("handoff")
        self.assertEqual(r.returncode, 1)
        self.assertIn("meeting-analyze/archive", self.last_line(r.stderr))

    def test_a_later_change_is_copied_and_nothing_in_the_archive_is_removed(self):
        self.run_script("handoff")
        (self.copied() / "only-in-archive.txt").write_text("keep")
        (self.archive / "202601010900 Other").mkdir()
        (self.meeting / "transcript.md").write_text(TRANSCRIPT.replace("Maya Lee", "Maya L."))
        (self.meeting / "audio.ogg").unlink()
        r = self.run_script("handoff")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Maya L.", (self.copied() / "transcript.md").read_text())
        self.assertTrue((self.copied() / "only-in-archive.txt").exists())
        self.assertTrue((self.copied() / "audio.ogg").exists())
        self.assertTrue((self.archive / "202601010900 Other").is_dir())

    def test_a_copy_that_does_not_match_fails(self):
        self.fake("rsync", FAKE_LAZY_RSYNC)
        r = self.run_script("handoff")
        self.assertEqual(r.returncode, 1)
        self.assertIn("differs from this one", self.last_line(r.stderr))
        self.assertNotIn("verified", r.stdout)

    def test_a_retitled_meeting_does_not_become_a_second_folder(self):
        old = self.archive / "202612020959 Meeting 09-59"
        old.mkdir()
        (old / "webcam.mp4").write_text("video")
        r = self.run_script("handoff")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([d.name for d in self.archive.iterdir()], [self.meeting.name])
        self.assertEqual((self.copied() / "webcam.mp4").read_text(), "video")

    def test_an_old_title_beside_the_new_one_is_not_moved_into_it(self):
        self.run_script("handoff")
        (self.archive / "202612020959 Meeting 09-59").mkdir()
        r = self.run_script("handoff")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.copied() / "202612020959 Meeting 09-59").exists())

    def test_another_meeting_of_the_same_minute_is_left_alone(self):
        twin = self.meeting.parent / "202612020959 Other call"
        twin.mkdir()
        (self.archive / twin.name).mkdir()
        r = self.run_script("handoff")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(d.name for d in self.archive.iterdir()),
                         ["202612020959 Other call", self.meeting.name])

    def test_over_ssh(self):
        self.fake("ssh", FAKE_SSH)
        self.archive = self.home / "Audio/meetings"
        self.use_archive("homeserver:Audio/meetings")
        old = self.archive / "202612020959 Meeting 09-59"
        old.mkdir(parents=True)
        r = self.run_script("handoff")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.copied() / "transcript.md").read_text(), TRANSCRIPT)
        self.assertFalse(old.exists())
        self.assertEqual(set((self.log / "ssh-hosts").read_text().split()), {"homeserver"})

    def test_an_unreachable_archive_fails_with_the_reason(self):
        self.fake("ssh", FAKE_SSH)
        self.use_archive("homeserver:Audio/meetings")
        r = self.run_script("handoff", FAKE_SSH_DOWN="1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("No route to host", r.stderr)

    def test_all_copies_every_finished_meeting(self):
        mine = self.home / "Documents/Meetings"
        for name in ("202612010900 One", "202612011000 Two"):
            (mine / name).mkdir(parents=True)
            (mine / name / "transcript.md").write_text(name)
            (mine / name / f"{name[13:]}.meeting-recorder").write_text("{}")
        (mine / "202612021100 Still recording").mkdir()
        r = self.run_script("handoff", "--all", MEETING_DIR=None, MEETING_TRANSCRIPT=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(d.name for d in self.archive.iterdir()),
                         ["202612010900 One", "202612011000 Two"])
        self.assertEqual(self.last_line(r.stdout), "Copied 2 meetings to the archive, verified")

    def test_all_goes_on_after_a_meeting_that_fails(self):
        mine = self.home / "Documents/Meetings"
        for name in ("202612010900 One", "202612011000 Two"):
            (mine / name).mkdir(parents=True)
            (mine / name / "x.meeting-recorder").write_text("{}")
        (mine / "202612010900 One/secret").write_text("x")
        (mine / "202612010900 One/secret").chmod(0)
        r = self.run_script("handoff", "--all", MEETING_DIR=None, MEETING_TRANSCRIPT=None)
        self.assertEqual(r.returncode, 1)
        self.assertTrue((self.archive / "202612011000 Two/x.meeting-recorder").exists())
        self.assertIn("202612010900 One", r.stderr)


# The archive machine's backup tool: when its last backup succeeded.
FAKE_TIME_MACHINE = """#!/bin/bash
[ -n "${FAKE_BACKUP:-}" ] || exit 1
echo '{"destinations":[{"name":"nas","last_success_at":null},{"name":"nas2","last_success_at":"'"$FAKE_BACKUP"'"}]}'
"""


class Prunes(Archive):
    def setUp(self):
        super().setUp()
        self.mine = self.home / "Documents/Meetings"
        tool = self.home / ".config/omarchy/plugins/jankeesvw.time-machine/bin/omarchy-time-machine"
        tool.parent.mkdir(parents=True)
        tool.write_text(FAKE_TIME_MACHINE)
        tool.chmod(0o755)

    def recorded(self, days_ago, title="Call", archived=True):
        import time
        then = time.time() - days_ago * 86400
        folder = self.mine / f"{time.strftime('%Y%m%d%H%M', time.gmtime(then))} {title}"
        folder.mkdir(parents=True)
        for name in ("transcript.md", f"{title}.meeting-recorder", "audio.ogg"):
            (folder / name).write_text(name)
            os.utime(folder / name, (then, then))
        if archived:
            r = self.run_script("handoff", MEETING_DIR=str(folder))
            self.assertEqual(r.returncode, 0, r.stderr)
        return folder

    def prune(self, *args, **env):
        return self.run_script("prune", *args, MEETING_DIR=None, MEETING_TRANSCRIPT=None, **env)

    def later(self, hours=1):
        import time
        return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() + hours * 3600))

    def test_without_yes_it_only_lists(self):
        old = self.recorded(31)
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(old.name, r.stdout)
        self.assertIn("1 meeting can be removed from this machine", self.last_line(r.stdout))
        self.assertTrue(old.exists())

    def test_after_30_days_a_meeting_in_the_archive_is_removed(self):
        old = self.recorded(31)
        r = self.prune("--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(old.exists())
        self.assertEqual((self.archive / old.name / "audio.ogg").read_text(), "audio.ogg")
        self.assertEqual(self.last_line(r.stdout), "Removed 1 meeting from this machine")
        self.assertIn(old.name, (self.log / "notified").read_text())

    def test_a_meeting_that_is_not_in_the_archive_stays(self):
        missing = self.recorded(40, "Never copied", archived=False)
        changed = self.recorded(40, "Changed since")
        (changed / "transcript.md").write_text("edited")
        os.utime(changed / "transcript.md", (0, 0))
        r = self.prune("--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(missing.exists())
        self.assertTrue(changed.exists())
        self.assertEqual(self.last_line(r.stdout), "Nothing to remove")

    def test_after_7_days_it_goes_once_the_archive_has_been_backed_up(self):
        week = self.recorded(8)
        r = self.prune("--yes", FAKE_BACKUP=self.later())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(week.exists())

    def test_a_backup_from_before_the_copy_does_not_count(self):
        week = self.recorded(8)
        self.prune("--yes", FAKE_BACKUP=self.later(-1))
        self.assertTrue(week.exists())

    def test_without_word_of_a_backup_it_waits_the_30_days(self):
        week = self.recorded(8)
        self.prune("--yes")
        self.assertTrue(week.exists())

    def test_the_first_7_days_nothing_goes(self):
        new = self.recorded(3)
        self.prune("--yes", FAKE_BACKUP=self.later())
        self.assertTrue(new.exists())

    def test_a_meeting_you_worked_on_this_week_stays(self):
        old = self.recorded(31)
        (old / "notes.md").write_text("new thoughts")
        self.run_script("handoff", MEETING_DIR=str(old))
        self.prune("--yes", FAKE_BACKUP=self.later())
        self.assertTrue(old.exists())

    def test_a_folder_that_is_not_a_finished_meeting_stays(self):
        odd = self.mine / "200001010000 No manifest"
        odd.mkdir(parents=True)
        self.prune("--yes")
        self.assertTrue(odd.exists())

    def test_over_ssh(self):
        self.fake("ssh", FAKE_SSH)
        self.archive = self.home / "Audio/meetings"
        self.use_archive("homeserver:Audio/meetings")
        week = self.recorded(8)
        r = self.prune("--yes", FAKE_BACKUP=self.later())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(week.exists())
        self.assertTrue((self.archive / week.name / "audio.ogg").exists())

    def test_an_unreachable_archive_removes_nothing(self):
        old = self.recorded(31)
        self.fake("ssh", FAKE_SSH)
        self.use_archive("homeserver:Audio/meetings")
        r = self.prune("--yes", FAKE_SSH_DOWN="1")
        self.assertEqual(r.returncode, 1)
        self.assertTrue(old.exists())


class Shipped(unittest.TestCase):
    package = HERE.parent.parent / "meeting-recorder"

    def test_the_copy_runs_by_itself_after_every_recording(self):
        import tomllib
        config = tomllib.loads((self.package / ".config/omarchy-meeting-recorder/config.toml").read_text())
        auto = [a for a in config["action"] if a.get("auto")]
        self.assertEqual([a["command"] for a in auto], ["~/.local/bin/meeting-analyze handoff"])

    def test_a_daily_timer_copies_what_changed_later(self):
        units = self.package / ".config/systemd/user"
        self.assertIn("meeting-analyze handoff --all", (units / "meeting-handoff.service").read_text())
        timer = (units / "meeting-handoff.timer").read_text()
        self.assertIn("OnCalendar=daily", timer)
        self.assertIn("Persistent=true", timer)


class Tags(Base):
    def setUp(self):
        super().setUp()
        (self.vault / "Plants").mkdir()
        (self.vault / "Plants/Roses.md").write_text(
            "---\ntags:\n  - daily\n---\n#GARDEN #GARDEN/Roses planning, see #GARDEN again\n"
            "<span style=\"color: #fff\">x</span> #E60000 and a [link](page#heading)\n"
            "#host: localhost\n`#inline` code\n")
        (self.vault / "Plants/Tulips.md").write_text(
            '---\ntags: [\\"GARDEN 70.3 Roses\\", race]\n---\nNotes for #GARDEN/Tulips and #garden\n')

    def note_tags(self):
        front = self.the_note().read_text().split("\n---", 1)[0]
        m = re.search(r"^tags:\n((?:  - .*\n?)*)", front, re.M)
        return [t[4:].strip().strip('"') for t in m.group(1).splitlines()] if m else []

    def test_the_menu_offers_the_vaults_tags_most_used_first(self):
        self.run_script("tags", FAKE_MENU='["GARDEN/Roses"]')
        offered = (self.log / "menu-options").read_text().splitlines()
        self.assertEqual(offered[0], "New tag…")
        self.assertEqual(offered[1], "GARDEN", "used most, and #garden counts as the same tag")
        self.assertIn("GARDEN/Roses", offered)
        self.assertIn("GARDEN/Tulips", offered)
        self.assertIn("daily", offered)
        self.assertIn("race", offered)
        self.assertFalse([t for t in offered if "70.3" in t or "\\" in t or '"' in t], offered)
        for not_a_tag in ("fff", "E60000", "heading", "garden", "host", "inline"):
            self.assertNotIn(not_a_tag, offered)
        self.assertIn("--multiple", (self.log / "menu-args").read_text())

    def test_tagging_a_meeting_without_a_note_makes_one_without_claude(self):
        r = self.run_script("tags", FAKE_MENU='["GARDEN/Roses", "GARDEN"]')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.note_tags(), ["meeting", "GARDEN/Roses", "GARDEN"])
        self.assertIn("Sounds good.", self.the_note().read_text())
        self.assertFalse((self.log / "prompt").exists())
        self.assertTrue(self.last_line(r.stdout).startswith("obsidian://open?"))
        self.assertIn("GARDEN/Roses", self.last_line(r.stdout))

    def test_current_tags_are_ticked_and_unticking_one_removes_it(self):
        self.run_script("tags", FAKE_MENU='["GARDEN", "GARDEN/Roses"]')
        note = self.the_note()
        note.write_text(note.read_text().replace("  - meeting\n", "  - meeting\n  - mine\n", 1))
        (self.log / "menu-args").unlink()
        self.run_script("tags", FAKE_MENU='["GARDEN"]')
        args = (self.log / "menu-args").read_text()
        self.assertIn("--selected GARDEN ", args + " ")
        self.assertIn("--selected GARDEN/Roses", args)
        self.assertEqual(self.note_tags(), ["meeting", "mine", "GARDEN"],
                         "a tag you added in Obsidian stays")

    def test_a_new_tag_is_typed(self):
        r = self.run_script("tags", FAKE_MENU='["New tag…", "GARDEN"]', FAKE_INPUT="#Race day, podcast")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.note_tags(), ["meeting", "GARDEN", "Race-day", "podcast"])

    def test_cancel_changes_nothing(self):
        r = self.run_script("tags")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(self.notes_dir().exists())
        self.assertFalse((self.meeting / ".meeting-analyze.json").exists())

    def test_tags_stay_through_analyses_and_a_type_change(self):
        self.run_script("tags", FAKE_MENU='["GARDEN"]')
        self.run_script("action-items", FAKE_ANSWER="- [ ] Send it")
        self.run_script("type", FAKE_MENU="Family conversation")
        self.run_script("action-items", FAKE_ANSWER="- [ ] Send it again")
        self.assertEqual(self.note_tags(), ["meeting", "GARDEN"])
        saved = json.loads((self.meeting / ".meeting-analyze.json").read_text())
        self.assertEqual(saved, {"type": "family", "tags": ["GARDEN"]})

    def test_adding_tags_without_a_menu(self):
        r = self.run_script("tags", "--add", "GARDEN,GARDEN/Roses")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.log / "menu-args").exists())
        self.assertEqual(self.note_tags(), ["meeting", "GARDEN", "GARDEN/Roses"])

    def test_meeting_notes_suggest_tags_for_you_to_confirm(self):
        answer = "## Summary\n\nWe planned the garden.\n\nSuggested tags: GARDEN, GARDEN/Roses, Made-up"
        r = self.run_script("notes", FAKE_ANSWER=answer, FAKE_MENU='["GARDEN"]')
        self.assertEqual(r.returncode, 0, r.stderr)
        prompt = (self.log / "prompt").read_text()
        self.assertIn("Suggested tags:", prompt)
        self.assertIn("GARDEN/Tulips", prompt, "Claude picks from the vault's tags")
        offered = (self.log / "menu-options").read_text().splitlines()
        self.assertEqual(offered, ["GARDEN", "GARDEN/Roses"], "only tags the vault has")
        self.assertIn("--selected GARDEN", (self.log / "menu-args").read_text())
        self.assertEqual(self.note_tags(), ["meeting", "GARDEN"])
        text = self.the_note().read_text()
        self.assertIn("We planned the garden.", text)
        self.assertNotIn("Suggested tags", text)

    def test_suggestions_skipped_or_none_keep_the_notes(self):
        answer = "We planned the garden.\n\nSuggested tags: GARDEN"
        r = self.run_script("notes", FAKE_ANSWER=answer)  # the checklist closed with Escape
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.note_tags(), ["meeting"])
        self.assertIn("We planned the garden.", self.the_note().read_text())
        (self.log / "menu-args").unlink()
        self.run_script("notes", FAKE_ANSWER="We planned it.\n\nSuggested tags: none")
        self.assertFalse((self.log / "menu-args").exists())
        self.run_script("tags", "--add", "GARDEN")
        self.run_script("notes", FAKE_ANSWER="Again.\n\nSuggested tags: GARDEN")
        self.assertFalse((self.log / "menu-args").exists(), "nothing new to suggest")


if __name__ == "__main__":
    unittest.main()
