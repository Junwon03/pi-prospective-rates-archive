import csv
import io
from datetime import datetime

from .bundle import COLUMNS, COMMIT, RUN_ID, manifest
from .fred import ENDPOINT, fetch_series
from .protocol import (
    CALENDAR_PATH, NY, PROTOCOL, PROTOCOL_PATH, SERIES, UTC, calendar, capture_window, json_bytes,
    market, observation_range, sha256, slot, utc_text,
)


def capture(*, phase, code_commit, official_ref, run_id, run_attempt, trigger, github_created,
            api_key, schedule_from=None, now=lambda: datetime.now(UTC), fetch=fetch_series):
    started = now()
    actual_day = started.astimezone(NY).date()
    operation = capture_window(trigger, github_created, started, phase, schedule_from)
    if operation is None:
        raise ValueError("capture falls outside the enabled phase or schedule")
    if not COMMIT.fullmatch(code_commit) or (phase == "official" and code_commit != official_ref):
        raise ValueError("capture code does not match the reviewed commit")
    identity = f"{run_id}-{run_attempt}"
    if github_created > started or not RUN_ID.fullmatch(identity) or not api_key:
        raise ValueError("invalid run provenance or missing FRED key")
    start, end = observation_range(phase, actual_day, operation)
    market_status = market(end, calendar())
    rows = io.StringIO(newline="")
    writer = csv.writer(rows, lineterminator="\n")
    writer.writerow(COLUMNS)
    results = {}
    for series in SERIES:
        values, result = fetch(series, start, end, api_key, now=now)
        result["row_count"] = len(values)
        target_status = "market_closed" if market_status == "closed" else "target_absent"
        if result["result"] == "failed":
            target_status = "request_failed"
        for obs, realtime_start, realtime_end, value in values:
            status = "missing_at_source" if value == "." else "observed"
            writer.writerow((
                series, obs, realtime_start, realtime_end, value, "percent",
                status, result["received_at_utc"],
            ))
            if obs == str(end):
                target_status = status
        result["target_status"] = target_status
        results[series] = result

    failures = sum(result["result"] == "failed" for result in results.values())
    meta = {
        "schema_version": 1,
        "protocol_version": PROTOCOL["version"],
        "protocol_sha256": sha256(PROTOCOL_PATH.read_bytes()),
        "calendar_sha256": sha256(CALENDAR_PATH.read_bytes()),
        "code_commit": code_commit,
        "phase": phase,
        "run_id": identity,
        "github_run_id": run_id,
        "github_run_attempt": run_attempt,
        "github_run_created_at_utc": utc_text(github_created),
        "trigger": trigger,
        "operation_date_et": str(operation),
        "scheduled_at_utc": utc_text(slot(operation)) if trigger == "schedule" else None,
        "started_at_utc": utc_text(started),
        "snapshot_ready_at_utc": utc_text(now()),
        "provider": "FRED",
        "endpoint": ENDPOINT,
        "request": {"file_type": "json", "units": "lin", "output_type": 1,
                    "realtime_policy": "FRED response as retrieved"},
        "observation_start": str(start),
        "observation_end": str(end),
        "market_status": market_status,
        "series": list(SERIES),
        "series_results": results,
        "transport_status": "complete" if not failures else "failed" if failures == len(SERIES) else "partial",
    }
    files = {"raw.csv": rows.getvalue().encode("utf-8"), "meta.json": json_bytes(meta)}
    files["manifest.sha256"] = manifest(files)
    return files
