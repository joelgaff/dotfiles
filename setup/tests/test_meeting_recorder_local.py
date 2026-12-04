"""Tests for bin/.local/bin/meeting-recorder-local.

Run with ~/dotfiles/setup/tests/meeting-recorder-local.test.sh. GitHub (gh),
pacman, cargo and notify-send are faked; git is real, on throwaway repos.
"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent.parent / "bin/.local/bin/meeting-recorder-local"

# gh pr view N --json ...: prints $FAKE_PRS[N] (a JSON file of {"N": {...}}).
FAKE_GH = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
assert args[:2] == ["pr", "view"], args
print(json.dumps(json.load(open(os.environ["FAKE_PRS"]))[args[2]]))
"""
FAKE_PACMAN = """#!/bin/bash
echo "omarchy-meeting-recorder ${FAKE_PKG_VERSION:-1.9.0-1}"
"""
# cargo build/test: the "binary" is a copy of the source tree's app.txt.
FAKE_CARGO = """#!/bin/bash
echo "cargo $*" >> "$FAKE_LOG/cargo"
[ "$1" = test ] && { [ -n "${FAKE_TESTS_FAIL:-}" ] && exit 1; exit 0; }
mkdir -p "$CARGO_TARGET_DIR/release"
cp app.txt "$CARGO_TARGET_DIR/release/omarchy-meeting-recorder"
"""
FAKE_SUDO = """#!/bin/bash
echo "sudo $*" >> "$FAKE_LOG/sudo"
"$@"
"""
FAKE_WATCH_RECORDER = """#!/bin/bash
off='{"state":"off"}'
[ "$1" = watch ] && printf '%s\\n' "${FAKE_STATE:-$off}"
"""
FAKE_NOTIFY = """#!/bin/bash
echo "$*" >> "$FAKE_LOG/notified"
"""


class MeetingRecorderLocal(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.log = self.tmp / "log"
        self.log.mkdir()
        fakes = self.tmp / "fakes"
        fakes.mkdir()
        for name, body in [("gh", FAKE_GH), ("pacman", FAKE_PACMAN),
                           ("cargo", FAKE_CARGO), ("notify-send", FAKE_NOTIFY),
                           ("sudo", FAKE_SUDO), ("omarchy-meeting-recorder", FAKE_WATCH_RECORDER)]:
            p = fakes / name
            p.write_text(body)
            p.chmod(0o755)
        self.prs_file = self.tmp / "prs.json"
        self.prs = {}
        self.override = self.tmp / "usr-local-bin" / "omarchy-meeting-recorder"
        self.env = dict(os.environ,
                        PATH=f"{fakes}:{os.environ['PATH']}",
                        FAKE_LOG=str(self.log), FAKE_PRS=str(self.prs_file),
                        XDG_STATE_HOME=str(self.tmp / "state"),
                        XDG_CACHE_HOME=str(self.tmp / "cache"),
                        MRL_OVERRIDE=str(self.override),
                        MRL_UPSTREAM="someone/omarchy-meeting-recorder",
                        GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@example.com",
                        GIT_COMMITTER_NAME="T", GIT_COMMITTER_EMAIL="t@example.com")
        # Upstream with one release, and a local clone of it.
        self.up = self.tmp / "upstream"
        self.git("init", "-q", "-b", "main", str(self.up), cwd=self.tmp)
        self.commit("app.txt", "v1\n", "Version 1.9.0")
        self.git("tag", "v1.9.0")
        self.base = self.head()
        self.repo = self.tmp / "repo"
        self.git("clone", "-q", str(self.up), str(self.repo), cwd=self.tmp)
        self.env["MRL_REPO"] = str(self.repo)

    # helpers
    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.up, env=self.env,
                              check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, path, text, msg):
        (self.up / path).parent.mkdir(parents=True, exist_ok=True)
        (self.up / path).write_text(text)
        self.git("add", path)
        self.git("commit", "-qm", msg)
        return self.head()

    def head(self):
        return self.git("rev-parse", "HEAD")

    def pr_branch(self, number, path, text):
        """A PR on upstream: its head at refs/pull/N/head, branched from main."""
        main = self.head()
        self.git("checkout", "-q", "-b", f"pr{number}")
        sha = self.commit(path, text, f"PR {number}")
        self.git("update-ref", f"refs/pull/{number}/head", sha)
        self.git("checkout", "-q", "main")
        self.assertEqual(self.head(), main)
        return sha

    def merge_pr(self, number):
        self.git("merge", "-q", "--no-ff", "-m", f"Merge #{number}", f"pr{number}")
        return self.head()

    def set_pr(self, number, state, merge_sha=None):
        self.prs[str(number)] = {"state": state,
                                 "mergeCommit": {"oid": merge_sha} if merge_sha else None}
        self.prs_file.write_text(json.dumps(self.prs))

    def install_override(self, prs, base=None, content="local\n"):
        self.override.parent.mkdir(parents=True, exist_ok=True)
        self.override.write_text(content)
        state = self.tmp / "state/meeting-recorder-local"
        state.mkdir(parents=True, exist_ok=True)
        (state / "build.json").write_text(json.dumps({"prs": prs, "base": base or self.base}))

    def run_it(self, *args, **extra_env):
        return subprocess.run([str(SCRIPT), *args], env=dict(self.env, **extra_env),
                              capture_output=True, text=True)

    def notified(self):
        f = self.log / "notified"
        return f.read_text() if f.exists() else ""

    # status
    def test_without_a_local_build_it_says_the_package_is_used(self):
        r = self.run_it("check", "--notify")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("packaged", r.stdout)
        self.assertEqual(self.notified(), "")

    def test_open_pr_and_no_upstream_change_needs_nothing(self):
        self.pr_branch(81, "app.txt", "v1 + notes\n")
        self.set_pr(81, "OPEN")
        self.install_override([81])
        r = self.run_it("check", "--notify")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("#81", r.stdout)
        self.assertIn("up to date", r.stdout)
        self.assertEqual(self.notified(), "")

    def test_upstream_code_change_asks_for_a_rebuild_once(self):
        self.pr_branch(81, "notes.txt", "notes\n")
        self.set_pr(81, "OPEN")
        self.install_override([81])
        self.commit("src/fix.rs", "fix\n", "A fix")
        r = self.run_it("check", "--notify")
        self.assertIn("meeting-recorder-local rebuild", r.stdout)
        self.assertIn("rebuild", self.notified())
        self.run_it("check", "--notify")
        self.assertEqual(self.notified().count("rebuild"), 1, "notified twice for the same thing")

    def test_docs_only_upstream_changes_are_not_worth_a_rebuild(self):
        self.pr_branch(81, "notes.txt", "notes\n")
        self.set_pr(81, "OPEN")
        self.install_override([81])
        self.commit("README.md", "new\n", "Readme")
        self.commit("screenshots/a.webp", "img\n", "Shots")
        r = self.run_it("check", "--notify")
        self.assertIn("up to date", r.stdout)
        self.assertEqual(self.notified(), "")

    def test_merged_into_main_but_not_released_keeps_the_local_build(self):
        self.pr_branch(81, "notes.txt", "notes\n")
        self.set_pr(81, "MERGED", self.merge_pr(81))
        self.install_override([81])
        r = self.run_it("check", "--notify")
        self.assertIn("not released yet", r.stdout)
        self.assertEqual(self.notified(), "")

    def test_released_and_installed_says_remove_the_local_build(self):
        self.pr_branch(81, "notes.txt", "notes\n")
        self.set_pr(81, "MERGED", self.merge_pr(81))
        self.git("tag", "v1.10.0")
        self.install_override([81])
        r = self.run_it("check", "--notify", FAKE_PKG_VERSION="1.10.0-1")
        self.assertIn(f"sudo rm {self.override}", r.stdout)
        self.assertIn("sudo rm", self.notified())

    def test_released_but_package_older_says_update_first(self):
        self.pr_branch(81, "notes.txt", "notes\n")
        self.set_pr(81, "MERGED", self.merge_pr(81))
        self.git("tag", "v1.10.0")
        self.install_override([81])
        r = self.run_it("check", "--notify", FAKE_PKG_VERSION="1.9.0-1")
        self.assertIn("1.10.0", r.stdout)
        self.assertIn("update", r.stdout.lower())
        self.assertIn(f"sudo rm {self.override}", r.stdout)

    def test_version_compare_is_numeric(self):
        self.pr_branch(81, "notes.txt", "notes\n")
        self.set_pr(81, "MERGED", self.merge_pr(81))
        self.git("tag", "v1.10.0")
        self.install_override([81])
        r = self.run_it("check", FAKE_PKG_VERSION="1.9.9-1")
        self.assertIn("update", r.stdout.lower())
        r = self.run_it("check", FAKE_PKG_VERSION="1.11.0-1")
        self.assertIn("has all your changes", r.stdout)

    def test_closed_pr_is_reported(self):
        self.pr_branch(81, "notes.txt", "notes\n")
        self.set_pr(81, "CLOSED")
        self.install_override([81])
        r = self.run_it("check", "--notify")
        self.assertIn("#81", r.stdout)
        self.assertIn("closed without", r.stdout)
        self.assertIn("#81", self.notified())

    def test_one_merged_one_open_waits_for_the_open_one(self):
        self.pr_branch(80, "actions.txt", "actions\n")
        self.set_pr(80, "MERGED", self.merge_pr(80))
        self.git("tag", "v1.10.0")
        self.pr_branch(81, "notes.txt", "notes\n")
        self.set_pr(81, "OPEN")
        self.install_override([80, 81])
        r = self.run_it("check", FAKE_PKG_VERSION="1.10.0-1")
        self.assertNotIn("sudo rm", r.stdout)
        self.assertIn("#81", r.stdout)

    # rebuild
    def test_rebuild_puts_open_prs_on_top_of_upstream_main(self):
        self.pr_branch(80, "actions.txt", "actions\n")
        self.set_pr(80, "MERGED", self.merge_pr(80))
        self.pr_branch(81, "notes.txt", "notes\n")
        self.set_pr(81, "OPEN")
        self.install_override([80, 81])
        self.commit("app.txt", "v2\n", "Upstream change")
        main = self.head()
        r = self.run_it("rebuild")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        built = self.tmp / "cache/meeting-recorder-local/omarchy-meeting-recorder"
        self.assertEqual(built.read_text(), "v2\n")
        self.assertIn("meeting-recorder-local install", r.stdout)
        self.assertIn("cargo test", (self.log / "cargo").read_text())
        src = self.tmp / "cache/meeting-recorder-local/src"
        self.assertTrue((src / "notes.txt").exists(), "open PR #81 not merged in")
        log = self.git("log", "--format=%s", cwd=src)
        self.assertIn("PR 81", log)
        # The user's own clone is left as it was.
        self.assertFalse((self.repo / "notes.txt").exists())
        # Once installed, the check knows what's in it.
        self.override.write_text(built.read_text())
        r = self.run_it("check")
        self.assertIn("up to date", r.stdout)
        build = json.loads((self.tmp / "state/meeting-recorder-local/build.json").read_text())
        self.assertEqual(build, {"prs": [81], "base": main})

    def test_rebuild_with_explicit_prs(self):
        self.pr_branch(83, "other.txt", "x\n")
        self.set_pr(83, "OPEN")
        r = self.run_it("rebuild", "83")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((self.tmp / "cache/meeting-recorder-local/src/other.txt").exists())

    def test_rebuild_with_a_local_branch_not_yet_a_pr(self):
        self.pr_branch(81, "notes.txt", "notes\n")
        self.set_pr(81, "OPEN")
        self.git("checkout", "-q", "-b", "my-idea", cwd=self.repo)
        (self.repo / "idea.txt").write_text("idea\n")
        self.git("add", "idea.txt", cwd=self.repo)
        self.git("commit", "-qm", "Idea", cwd=self.repo)
        self.git("checkout", "-q", "main", cwd=self.repo)
        r = self.run_it("rebuild", "81", "my-idea")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        src = self.tmp / "cache/meeting-recorder-local/src"
        self.assertTrue((src / "notes.txt").exists())
        self.assertTrue((src / "idea.txt").exists())
        self.assertIn("my-idea", r.stdout)
        built = self.tmp / "cache/meeting-recorder-local/omarchy-meeting-recorder"
        self.override.parent.mkdir(parents=True, exist_ok=True)
        self.override.write_text(built.read_text())
        r = self.run_it("check")
        self.assertIn("up to date", r.stdout)
        self.assertIn("my-idea", r.stdout)
        build = json.loads((self.tmp / "state/meeting-recorder-local/build.json").read_text())
        self.assertEqual(build["prs"], [81, "my-idea"])
        # A plain rebuild keeps the branch.
        r = self.run_it("rebuild")
        self.assertTrue((src / "idea.txt").exists(), r.stdout + r.stderr)

    def test_a_local_branch_is_never_ready_to_remove(self):
        self.install_override(["my-idea"])
        r = self.run_it("check", FAKE_PKG_VERSION="9.9.9-1")
        self.assertNotIn("sudo rm", r.stdout)
        self.assertIn("my-idea", r.stdout)

    def test_install_puts_the_rebuild_in_place_with_sudo(self):
        self.pr_branch(81, "notes.txt", "notes\n")
        self.set_pr(81, "OPEN")
        self.install_override([81], content="old\n")
        self.run_it("rebuild")
        r = self.run_it("install")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.override.read_text(), "v1\n")
        self.assertIn("sudo install -m755", (self.log / "sudo").read_text())
        self.assertIn("up to date", self.run_it("check").stdout)

    def test_install_waits_while_recording_and_needs_a_rebuild(self):
        r = self.run_it("install")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("rebuild", r.stderr)
        self.pr_branch(81, "notes.txt", "notes\n")
        self.set_pr(81, "OPEN")
        self.run_it("rebuild", "81")
        r = self.run_it("install", FAKE_STATE='{"state":"recording"}')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("recording", r.stderr)
        self.assertFalse((self.log / "sudo").exists())

    def test_rebuild_stops_on_a_conflict(self):
        self.pr_branch(81, "app.txt", "pr version\n")
        self.set_pr(81, "OPEN")
        self.install_override([81])
        self.commit("app.txt", "upstream version\n", "Clash")
        r = self.run_it("rebuild")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("#81", r.stderr)
        self.assertFalse((self.tmp / "cache/meeting-recorder-local/omarchy-meeting-recorder").exists())

    def test_rebuild_stops_when_tests_fail(self):
        self.pr_branch(81, "notes.txt", "notes\n")
        self.set_pr(81, "OPEN")
        self.install_override([81])
        r = self.run_it("rebuild", FAKE_TESTS_FAIL="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.tmp / "cache/meeting-recorder-local/omarchy-meeting-recorder").exists())


if __name__ == "__main__":
    unittest.main()
