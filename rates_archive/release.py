import io
import json
import subprocess
import sys
import tarfile
import tempfile
from datetime import date, datetime, time
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo

from .audit import captures, warmup
from .protocol import UTC, json_bytes, read_utc, sha256, utc_text
from .publish import git

PILOT_PATHS = ("snapshots/pilot", "failed_runs/pilot", "receipts/pilot")


def extract_regular_files(data, directory):
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        for member in archive:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts or not (member.isdir() or member.isfile()):
                raise ValueError("release input contains an unsafe path or file type")
            target = directory.joinpath(*path.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as handle:
                    handle.write(archive.extractfile(member).read())


def prepare(repo, code_ref, output, pilot_ref=None):
    code_commit = git(repo, "rev-parse", "--verify", f"{code_ref}^{{commit}}").stdout.decode().strip()
    code = git(repo, "archive", "--format=tar", code_commit).stdout
    produced = {"code.tar": code}
    pilot_commit = None
    with tempfile.TemporaryDirectory(prefix="rates-release-") as temporary:
        directory = Path(temporary)
        source = directory / "code"
        source.mkdir()
        extract_regular_files(code, source)
        protocol_bytes = (source / "config/protocol.json").read_bytes()
        config = json.loads(protocol_bytes)
        verification = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
            cwd=source, capture_output=True,
        )
        produced["validation.txt"] = verification.stdout + verification.stderr
        if verification.returncode:
            print(produced["validation.txt"].decode(errors="replace"), file=sys.stderr)
            raise ValueError("tests failed on the exported code commit")
        if pilot_ref:
            pilot_commit = git(
                repo, "rev-parse", "--verify", f"{pilot_ref}^{{commit}}",
            ).stdout.decode().strip()
            entries = git(repo, "ls-tree", "-r", "--name-only", pilot_commit).stdout.decode().splitlines()
            prefixes = [path for path in PILOT_PATHS if any(entry.startswith(path + "/") for entry in entries)]
            if not prefixes:
                raise ValueError("pilot commit contains no pilot archive")
            pilot = git(repo, "archive", "--format=tar", pilot_commit, "--", *prefixes).stdout
            data = directory / "data"
            data.mkdir()
            extract_regular_files(pilot, data)
            verified = list(captures(data))
            cutoff = datetime.combine(
                date.fromisoformat(config["effective_date"]), time.min, ZoneInfo(config["timezone"]),
            ).astimezone(UTC)
            selected = warmup(data, cutoff, "public")
            if not verified or any(receipt is None for _, _, receipt in verified) or not selected["ready"]:
                raise ValueError("pilot needs publication receipts and five usable December dates per series")
            pilot_triggers = {
                meta["trigger"] for meta, _, receipt in verified
                if meta["transport_status"] == "complete"
                and read_utc(receipt["remote_confirmed_at_utc"]) <= cutoff
            }
            if pilot_triggers != {"schedule", "workflow_dispatch"}:
                raise ValueError("pilot needs complete manual and scheduled runs by protocol activation")
            produced["pilot-data.tar"] = pilot
            produced["pilot-warmup.json"] = json_bytes(selected)

        record = {
            "status": "official_release_candidate" if pilot_ref else "offline_review",
            "prepared_at_utc": utc_text(datetime.now(UTC)),
            "protocol_version": config["version"],
            "protocol_sha256": sha256(protocol_bytes),
            "protocol_document_sha256": sha256((source / "docs/collection_protocol_v1.md").read_bytes()),
            "code_commit": code_commit,
            "calendar_sha256": sha256((source / "config/calendar_exceptions.csv").read_bytes()),
            "pilot_data_commit": pilot_commit,
            "effective_date_et": config["effective_date"],
            "official_observation_start_et": config["official_observation_start"],
            "series": config["series"],
            "validation_sha256": sha256(produced["validation.txt"]),
        }

    produced["release.json"] = json_bytes(record)
    produced["manifest.sha256"] = "".join(
        f"{sha256(contents)}  {name}\n" for name, contents in sorted(produced.items())
    ).encode("ascii")
    output.mkdir(parents=True, exist_ok=False)
    for name, contents in produced.items():
        (output / name).write_bytes(contents)
    return record
