import json
import os
import re
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

from .bundle import COMMIT, storage_path, validate
from .protocol import UTC, json_bytes, read_utc, sha256, utc_text

BRANCH = "refs/heads/archive-data"


def git(repo, *args, data=None, env=None, check=True):
    return subprocess.run(
        ["git", "-C", str(repo), *args], input=data, capture_output=True, env=env, check=check,
    )


def verify_remote(repo, github_repository):
    if not re.fullmatch(r"[A-Za-z0-9-]+/pi-prospective-rates-archive", github_repository):
        raise ValueError("publication is limited to pi-prospective-rates-archive")
    expected = f"https://github.com/{github_repository}".lower()
    for args in (("get-url", "--all"), ("get-url", "--push", "--all")):
        urls = git(repo, "remote", *args, "origin").stdout.decode().splitlines()
        if len(urls) != 1 or urls[0].lower().removesuffix(".git") != expected:
            raise ValueError("unexpected origin for archive publication")


def lookup(repo, head, paths):
    existing = {}
    for path in paths:
        entry = git(repo, "ls-tree", head, "--", path).stdout
        if entry:
            if not entry.startswith(b"100644 blob ") or entry.count(b"\n") != 1:
                raise ValueError("existing archive entry is not a regular file")
            existing[path] = git(repo, "show", f"{head}:{path}").stdout
    return existing


def build_append(repo, parent, files, message):
    with tempfile.TemporaryDirectory(prefix="rates-index-") as temporary:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(temporary) / "index")}
        git(repo, "read-tree", parent, env=env)
        entries = []
        for path, content in files.items():
            blob = git(repo, "hash-object", "-w", "--stdin", data=content).stdout.decode().strip()
            entries.append(f"100644 {blob}\t{path}\n")
        git(repo, "update-index", "--index-info", data="".join(entries).encode(), env=env)
        tree = git(repo, "write-tree", env=env).stdout.decode().strip()
    commit = git(
        repo, "-c", "user.name=rates-archive-bot",
        "-c", "user.email=actions@users.noreply.github.com",
        "-c", "commit.gpgsign=false", "commit-tree", tree, "-p", parent, "-m", message,
    ).stdout.decode().strip()
    diff = git(repo, "diff-tree", "--no-commit-id", "-r", "--name-status", parent, commit)
    if set(diff.stdout.decode().splitlines()) != {f"A\t{path}" for path in files}:
        raise ValueError("publication would modify existing archive files")
    return commit


def append(repo, files, message, *, matches=None, sleep=time.sleep):
    """Check the remote tree before and after each attempt, including ambiguous pushes."""
    matches = matches or (lambda existing: existing == files)
    for attempt in range(4):
        try:
            git(repo, "fetch", "--no-tags", "origin", BRANCH)
        except subprocess.CalledProcessError:
            if attempt == 3:
                raise RuntimeError("could not read the archive data branch") from None
            sleep(2 ** attempt)
            continue
        head = git(repo, "rev-parse", "FETCH_HEAD").stdout.decode().strip()
        existing = lookup(repo, head, files)
        if existing:
            if not matches(existing):
                raise ValueError("archive path already holds different data")
            return head
        if attempt == 3:
            break
        commit = build_append(repo, head, files, message)
        result = git(repo, "push", "origin", f"{commit}:{BRANCH}", check=False)
        if result.returncode:
            sleep(2 ** attempt)
    raise RuntimeError("archive push could not be confirmed; recover the saved artifact")


def receipt_path(meta):
    relative = storage_path(meta).split("/", 1)[1]
    return f"receipts/{relative}.json"


def validate_receipt(content, meta, files):
    receipt = json.loads(content)
    if (receipt["snapshot_path"] != storage_path(meta)
            or receipt["manifest_sha256"] != sha256(files["manifest.sha256"])
            or not COMMIT.fullmatch(receipt["data_head_at_confirmation"])
            or read_utc(receipt["remote_confirmed_at_utc"]) < read_utc(meta["snapshot_ready_at_utc"])):
        raise ValueError("receipt does not match the capture")
    return receipt


def publish(repo, files, *, now=lambda: datetime.now(UTC), sleep=time.sleep):
    meta, _ = validate(files)
    path = storage_path(meta)
    head = append(
        repo, {f"{path}/{name}": data for name, data in files.items()},
        f"Archive Treasury rates {meta['run_id']}", sleep=sleep,
    )
    receipt = {
        "snapshot_path": path,
        "manifest_sha256": sha256(files["manifest.sha256"]),
        "data_head_at_confirmation": head,
        "remote_confirmed_at_utc": utc_text(now()),
    }
    receipt_name = receipt_path(meta)

    def same_capture(existing):
        validate_receipt(existing[receipt_name], meta, files)
        return True

    append(
        repo, {receipt_name: json_bytes(receipt)},
        f"Record publication of Treasury rates {meta['run_id']}",
        matches=same_capture, sleep=sleep,
    )
    return path
