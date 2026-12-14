import csv
import io
import json
import re
import zipfile
from collections import Counter
from datetime import date
from decimal import Decimal

from .protocol import (
    NY, PROTOCOL, SERIES, observation_range, phase_for, read_utc, sha256, slot,
)

FILES = ("raw.csv", "meta.json", "manifest.sha256")
COLUMNS = (
    "series_id", "observation_date", "realtime_start", "realtime_end", "value",
    "unit", "source_status", "available_at_utc",
)
COMMIT = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")
RUN_ID = re.compile(r"\d+-\d+")
MAX_BUNDLE = 256 * 1024


def manifest(files):
    return "".join(f"{sha256(files[name])}  {name}\n" for name in FILES[:2]).encode("ascii")


def validate(files):
    if set(files) != set(FILES) or files["manifest.sha256"] != manifest(files):
        raise ValueError("bundle manifest or file list mismatch")
    meta = json.loads(files["meta.json"])
    if meta["schema_version"] != 1 or meta["provider"] != "FRED":
        raise ValueError("unsupported snapshot schema")
    if (meta["protocol_version"] != PROTOCOL["version"] or meta["series"] != list(SERIES)
            or not DIGEST.fullmatch(meta["protocol_sha256"])
            or not DIGEST.fullmatch(meta["calendar_sha256"])
            or not COMMIT.fullmatch(meta["code_commit"])):
        raise ValueError("invalid protocol provenance")
    phase, run_id = meta["phase"], meta["run_id"]
    if phase not in ("pilot", "official") or not RUN_ID.fullmatch(run_id):
        raise ValueError("invalid phase or run ID")
    if run_id != f"{meta['github_run_id']}-{meta['github_run_attempt']}":
        raise ValueError("run ID does not match provenance")
    started = read_utc(meta["started_at_utc"])
    finished = read_utc(meta["snapshot_ready_at_utc"])
    github_created = read_utc(meta["github_run_created_at_utc"])
    operation = date.fromisoformat(meta["operation_date_et"])
    if (github_created > started or started > finished or phase_for(operation) != phase
            or phase_for(started.astimezone(NY).date()) != phase):
        raise ValueError("invalid capture chronology")
    if meta["trigger"] == "schedule":
        if (operation.weekday() >= 5 or read_utc(meta["scheduled_at_utc"]) != slot(operation)
                or github_created < slot(operation)):
            raise ValueError("invalid scheduled slot")
    elif meta["trigger"] != "workflow_dispatch" or meta["scheduled_at_utc"] is not None:
        raise ValueError("invalid trigger")
    start, end = observation_range(phase, started.astimezone(NY).date(), operation)
    if start > end or meta["observation_start"] != str(start) or meta["observation_end"] != str(end):
        raise ValueError("invalid observation window")
    if meta["market_status"] not in ("open", "early_close", "closed"):
        raise ValueError("unknown market status")

    results = meta["series_results"]
    if set(results) != set(SERIES):
        raise ValueError("missing series result")
    for result in results.values():
        if result["attempts"] not in (1, 2, 3):
            raise ValueError("invalid retry count")
        if result["result"] == "ok":
            if not started <= read_utc(result["received_at_utc"]) <= finished:
                raise ValueError("response outside capture window")
        elif result["result"] != "failed" or not result.get("error"):
            raise ValueError("invalid transport result")
    failed = sum(result["result"] == "failed" for result in results.values())
    expected = "complete" if not failed else "failed" if failed == len(SERIES) else "partial"
    if meta["transport_status"] != expected:
        raise ValueError("transport summary mismatch")

    reader = csv.DictReader(io.StringIO(files["raw.csv"].decode("utf-8"), newline=""))
    if tuple(reader.fieldnames or ()) != COLUMNS:
        raise ValueError("unexpected raw columns")
    seen = set()
    counts = Counter()
    rows = list(reader)
    for row in rows:
        if None in row or any(item is None for item in row.values()):
            raise ValueError("unexpected row shape")
        obs = date.fromisoformat(row["observation_date"])
        first = date.fromisoformat(row["realtime_start"])
        last = date.fromisoformat(row["realtime_end"])
        series = row["series_id"]
        key = series, obs
        result = results.get(series, {})
        if (key in seen or not start <= obs <= end or first > last or row["unit"] != "percent"
                or result.get("result") != "ok"
                or row["available_at_utc"] != result.get("received_at_utc")):
            raise ValueError("invalid raw row provenance")
        seen.add(key)
        counts[series] += 1
        if row["value"] == ".":
            if row["source_status"] != "missing_at_source":
                raise ValueError("source missing marker lost")
        elif row["source_status"] != "observed" or not Decimal(row["value"]).is_finite():
            raise ValueError("invalid observed value")
    for series, result in results.items():
        target_rows = [row for row in rows if row["series_id"] == series
                       and row["observation_date"] == str(end)]
        if result["result"] == "failed":
            target_status = "request_failed"
        elif target_rows:
            target_status = target_rows[0]["source_status"]
        elif meta["market_status"] == "closed":
            target_status = "market_closed"
        else:
            target_status = "target_absent"
        if result["row_count"] != counts[series] or result["target_status"] != target_status:
            raise ValueError("series result does not match raw rows")
    return meta, rows


def storage_path(meta):
    prefix = "snapshots" if meta["transport_status"] == "complete" else "failed_runs"
    day = read_utc(meta["started_at_utc"]).date()
    return f"{prefix}/{meta['phase']}/{day}/{meta['run_id']}"


def write_zip(path, files):
    validate(files)
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in FILES:
            archive.writestr(name, files[name])


def load_zip(path, expected_sha):
    if not DIGEST.fullmatch(expected_sha) or path.stat().st_size > MAX_BUNDLE:
        raise ValueError("invalid artifact digest or size")
    content = path.read_bytes()
    if sha256(content) != expected_sha:
        raise ValueError("artifact digest mismatch")
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        members = archive.infolist()
        if sorted(member.filename for member in members) != sorted(FILES):
            raise ValueError("unexpected artifact members")
        if sum(member.file_size for member in members) > MAX_BUNDLE:
            raise ValueError("artifact contents exceed size limit")
        files = {member.filename: archive.read(member) for member in members}
    validate(files)
    return files
