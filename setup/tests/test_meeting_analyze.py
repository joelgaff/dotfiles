"""Tests for bin/.local/bin/meeting-analyze.

Run with ~/dotfiles/setup/tests/meeting-analyze.test.sh. Claude, the
clipboard and dialogs are faked, so no transcript leaves the machine.
"""
import json
import os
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
[ "$1" = ask ] || exit 2
printf '%s' "$2" > "$FAKE_LOG/prompt"
cat > "$FAKE_LOG/stdin"
if [ -n "${FAKE_FAIL:-}" ]; then echo "Claude is not logged in" >&2; exit 1; fi
printf '%s\\n' "$FAKE_ANSWER"
"""
FAKE_WL_COPY = """#!/bin/bash
cat > "$FAKE_LOG/clipboard"
"""
# zenity prints $FAKE_ZENITY, or exits 1 (Cancel) when it is unset.
FAKE_ZENITY = """#!/bin/bash
printf '%s\\n' "$*" >> "$FAKE_LOG/zenity-args"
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
                           ("wl-copy", FAKE_WL_COPY), ("zenity", FAKE_ZENITY)]:
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)

        self.vault = self.tmp / "My Vault"
        self.vault.mkdir()
        self.prompts = self.tmp / "prompts"
        self.prompts.mkdir()
        (self.prompts / "action-items.md").write_text("# Action items\n\nList the action items.\n")
        (self.prompts / "notes.md").write_text("# Meeting notes\n\nWrite notes.\n")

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
        r = self.run_script("set-vault", FAKE_ZENITY=str(other), OBSIDIAN_VAULT=None)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.saved().read_text().strip(), str(other))
        self.assertIn(str(self.vault), (self.log / "zenity-args").read_text())
        self.assertIn("Other", self.last_line(r.stdout))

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
        for kind in ("notes", "action-items", "takeaways"):
            self.assertTrue((SHIPPED_PROMPTS / f"{kind}.md").read_text().startswith("# "), kind)


if __name__ == "__main__":
    unittest.main()
