import io
import json
import subprocess
import tarfile
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from rates_archive.bundle import load_zip, validate, write_zip
from rates_archive.protocol import sha256, utc_text
from rates_archive.publish import BRANCH, append, build_append, git, publish, receipt_path, verify_remote
from rates_archive.release import extract_regular_files
from test_archive import PILOT_TIME, build_capture


def seed_local_repository(remote, writer):
    git(remote.parent, "init", "--bare", str(remote))
    git(writer.parent, "init", str(writer))
    git(writer, "remote", "add", "origin", str(remote))
    tree = git(writer, "mktree", data=b"").stdout.decode().strip()
    head = git(
        writer, "-c", "user.name=Offline archive test", "-c", "user.email=test@example.invalid",
        "commit-tree", tree, "-m", "Seed offline data branch",
    ).stdout.decode().strip()
    git(writer, "push", "origin", f"{head}:{BRANCH}")
    return head


class PublicationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.remote = self.directory / "bare.git"
        self.repo = self.directory / "writer"
        self.base = seed_local_repository(self.remote, self.repo)
        self.files = build_capture()
        self.meta, _ = validate(self.files)
        self.confirmed = PILOT_TIME + timedelta(hours=1)

    def read_remote(self, path):
        return git(self.remote, "show", f"{BRANCH}:{path}").stdout

    def test_publish_receipt_and_identical_republication_are_append_only(self):
        stored = publish(self.repo, self.files, now=lambda: self.confirmed)
        head = git(self.remote, "rev-parse", BRANCH).stdout
        self.assertEqual(self.read_remote(f"{stored}/raw.csv"), self.files["raw.csv"])
        original = self.read_remote(receipt_path(self.meta))
        receipt = json.loads(original)
        self.assertEqual(receipt["remote_confirmed_at_utc"], utc_text(self.confirmed))
        self.assertEqual(git(self.remote, "show",
                             f"{receipt['data_head_at_confirmation']}:{stored}/raw.csv").stdout,
                         self.files["raw.csv"])
        publish(self.repo, self.files, now=lambda: self.confirmed + timedelta(days=2))
        self.assertEqual(git(self.remote, "rev-parse", BRANCH).stdout, head)
        self.assertEqual(self.read_remote(receipt_path(self.meta)), original)
        with self.assertRaisesRegex(ValueError, "different data"):
            publish(self.repo, build_capture(value="9.9"), now=lambda: self.confirmed)

    def test_rejected_push_can_recover_the_saved_bytes(self):
        artifact = self.directory / "capture.zip"
        write_zip(artifact, self.files)
        digest = sha256(artifact.read_bytes())
        hook = self.remote / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        with self.assertRaisesRegex(RuntimeError, "recover the saved artifact"):
            publish(self.repo, self.files, sleep=lambda _: None)
        self.assertEqual(git(self.remote, "rev-parse", BRANCH).stdout.decode().strip(), self.base)
        hook.unlink()
        stored = publish(self.repo, load_zip(artifact, digest), now=lambda: self.confirmed)
        for name, data in self.files.items():
            self.assertEqual(self.read_remote(f"{stored}/{name}"), data)

    def test_snapshot_without_receipt_can_be_recovered_without_overwrite(self):
        original_git = git
        pushes = 0

        def reject_receipt(repo, *args, **kwargs):
            nonlocal pushes
            if args[0] == "push":
                pushes += 1
                if pushes > 1:
                    return subprocess.CompletedProcess(args, 1, b"", b"receipt push rejected")
            return original_git(repo, *args, **kwargs)

        with patch("rates_archive.publish.git", side_effect=reject_receipt):
            with self.assertRaisesRegex(RuntimeError, "recover the saved artifact"):
                publish(self.repo, self.files, now=lambda: self.confirmed, sleep=lambda _: None)
        recovered_at = self.confirmed + timedelta(days=1)
        stored = publish(self.repo, self.files, now=lambda: recovered_at)
        self.assertEqual(self.read_remote(f"{stored}/meta.json"), self.files["meta.json"])
        receipt = json.loads(self.read_remote(receipt_path(self.meta)))
        self.assertEqual(receipt["remote_confirmed_at_utc"], utc_text(recovered_at))
        self.assertEqual(git(self.remote, "rev-list", "--count", BRANCH).stdout, b"3\n")

    def test_non_fast_forward_rebuilds_only_the_new_snapshot(self):
        original_git = git
        injected = False

        def race(repo, *args, **kwargs):
            nonlocal injected
            if args[0] == "push" and not injected:
                injected = True
                head = build_append(repo, self.base, {"existing-race.txt": b"parallel data"}, "Parallel writer")
                original_git(repo, "push", "origin", f"{head}:{BRANCH}")
            return original_git(repo, *args, **kwargs)

        with patch("rates_archive.publish.git", side_effect=race):
            stored = publish(self.repo, self.files, now=lambda: self.confirmed, sleep=lambda _: None)
        self.assertTrue(injected)
        self.assertEqual(self.read_remote("existing-race.txt"), b"parallel data")
        self.assertEqual(self.read_remote(f"{stored}/meta.json"), self.files["meta.json"])

    def test_ambiguous_push_is_resolved_by_reading_remote(self):
        original_git = git

        def unreliable(repo, *args, **kwargs):
            result = original_git(repo, *args, **kwargs)
            if args[0] == "push":
                return subprocess.CompletedProcess(args, 1, b"", b"connection lost after upload")
            return result

        with patch("rates_archive.publish.git", side_effect=unreliable):
            append(self.repo, {"one.txt": b"once"}, "Ambiguous push", sleep=lambda _: None)
        self.assertEqual(self.read_remote("one.txt"), b"once")
        self.assertEqual(git(self.remote, "rev-list", "--count", BRANCH).stdout, b"2\n")

    def test_remote_guard_checks_both_fetch_and_push_destinations(self):
        good = "https://github.com/example/pi-prospective-rates-archive"
        git(self.repo, "remote", "set-url", "origin", good)
        verify_remote(self.repo, "example/pi-prospective-rates-archive")
        git(self.repo, "remote", "set-url", "--push", "origin",
            "https://github.com/example/pi-prospective-archive")
        with self.assertRaisesRegex(ValueError, "unexpected origin"):
            verify_remote(self.repo, "example/pi-prospective-rates-archive")


class ExportTests(unittest.TestCase):
    def test_release_extractor_rejects_unexpected_paths(self):
        for path, kind in [("../outside", tarfile.REGTYPE), ("link", tarfile.SYMTYPE)]:
            with self.subTest(path=path), tempfile.TemporaryDirectory() as temporary:
                content = io.BytesIO()
                with tarfile.open(fileobj=content, mode="w") as archive:
                    member = tarfile.TarInfo(path)
                    member.type = kind
                    archive.addfile(member)
                with self.assertRaisesRegex(ValueError, "unsafe path"):
                    extract_regular_files(content.getvalue(), Path(temporary))
