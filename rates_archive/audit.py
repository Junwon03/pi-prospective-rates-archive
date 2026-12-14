from datetime import timedelta

from .bundle import FILES, storage_path, validate
from .protocol import LOOKBACK, NY, OFFICIAL_START, PILOT_START, SERIES, calendar, market, phase_for, read_utc, slot
from .publish import receipt_path, validate_receipt


def captures(root):
    seen = set()
    receipts = set()
    for prefix in ("snapshots", "failed_runs"):
        base = root / prefix
        if base.is_symlink():
            raise ValueError(f"invalid archive root: {base}")
        if not base.exists():
            continue
        file_count = 0
        for directory in sorted(base.glob("*/*/*")):
            if not directory.is_dir() or directory.is_symlink():
                raise ValueError(f"unexpected archive path: {directory}")
            entries = list(directory.iterdir())
            if {entry.name for entry in entries} != set(FILES):
                raise ValueError(f"unexpected snapshot contents: {directory}")
            if any(not entry.is_file() or entry.is_symlink() for entry in entries):
                raise ValueError(f"nonregular file in capture: {directory}")
            files = {name: (directory / name).read_bytes() for name in FILES}
            file_count += len(files)
            meta, rows = validate(files)
            if directory.relative_to(root).as_posix() != storage_path(meta):
                raise ValueError(f"snapshot path does not match provenance: {directory}")
            if meta["run_id"] in seen:
                raise ValueError(f"duplicate archive run ID: {meta['run_id']}")
            seen.add(meta["run_id"])
            receipt_file = root / receipt_path(meta)
            confirmed = None
            if receipt_file.exists() or receipt_file.is_symlink():
                if not receipt_file.is_file() or receipt_file.is_symlink():
                    raise ValueError(f"invalid receipt path: {receipt_file}")
                confirmed = validate_receipt(receipt_file.read_bytes(), meta, files)
                receipts.add(receipt_file)
            yield meta, rows, confirmed
        if sum(path.is_file() or path.is_symlink() for path in base.rglob("*")) != file_count:
            raise ValueError(f"unexpected files under {prefix}")
    receipt_root = root / "receipts"
    if receipt_root.is_symlink() or any(
        path not in receipts for path in receipt_root.rglob("*")
        if path.is_file() or path.is_symlink()
    ):
        raise ValueError("orphaned or invalid publication receipt")


def health(root, as_of, enabled_phase, schedule_from=None):
    records = list(captures(root))
    today = as_of.astimezone(NY).date()
    errors = []
    due_phase = phase_for(today)
    if due_phase and due_phase != enabled_phase:
        errors.append(f"{due_phase} capture window is open but mode is {enabled_phase}")
    if due_phase == "official":
        start_of_phase = OFFICIAL_START
    elif due_phase == "pilot":
        start_of_phase = PILOT_START
    else:
        return {"errors": errors, "latest_observed": {}, "verified_captures": len(records)}

    scheduled = {}
    latest = {}
    manual_pilot_verified = False
    for meta, rows, receipt in records:
        if meta["phase"] != due_phase or read_utc(meta["snapshot_ready_at_utc"]) > as_of:
            continue
        if receipt is None:
            errors.append(f"publication receipt missing for {meta['run_id']}")
        elif read_utc(receipt["remote_confirmed_at_utc"]) > as_of:
            continue
        if (receipt and meta["trigger"] == "workflow_dispatch"
                and meta["transport_status"] == "complete"):
            observed_series = {
                row["series_id"] for row in rows if row["source_status"] == "observed"
            }
            manual_pilot_verified |= observed_series == set(SERIES)
        if meta["trigger"] == "schedule":
            scheduled.setdefault(meta["operation_date_et"], set()).add(meta["transport_status"])
        for row in rows:
            series, observed = row["series_id"], row["observation_date"]
            if row["source_status"] == "observed":
                latest[series] = max(latest.get(series, ""), observed)

    if due_phase == "pilot" and (schedule_from is None or today < schedule_from):
        if not manual_pilot_verified:
            errors.append("a complete manual pilot with all series and a publication receipt is required")

    day = max(start_of_phase, today - timedelta(days=LOOKBACK - 1), schedule_from or today)
    while schedule_from is not None and day <= today:
        if day.weekday() < 5 and slot(day) + timedelta(hours=4) <= as_of:
            statuses = scheduled.get(str(day))
            if not statuses:
                errors.append(f"missing scheduled capture for {day} ET")
            elif "complete" not in statuses:
                errors.append(f"scheduled capture incomplete for {day} ET")
        day += timedelta(days=1)

    exceptions = calendar()
    target = today - timedelta(days=1)
    while market(target, exceptions) == "closed":
        target -= timedelta(days=1)
    # Allow a full additional market session before declaring a series stale.
    previous = target - timedelta(days=1)
    while market(previous, exceptions) == "closed":
        previous -= timedelta(days=1)
    if previous >= start_of_phase and as_of >= slot(today) + timedelta(hours=4):
        for series in SERIES:
            if latest.get(series, "") < str(previous):
                errors.append(f"{series} lacks an observation on or after {previous}")
    return {"errors": errors, "latest_observed": latest, "verified_captures": len(records)}


def warmup(root, as_of, visibility):
    """Select raw December pilot observations eligible at an explicit cutoff."""
    chosen = {series: {} for series in SERIES}
    for meta, rows, receipt in captures(root):
        if meta["phase"] != "pilot" or read_utc(meta["snapshot_ready_at_utc"]) > as_of:
            continue
        confirmed = receipt["remote_confirmed_at_utc"] if receipt else None
        if visibility == "public" and (not confirmed or read_utc(confirmed) > as_of):
            continue
        for row in rows:
            observed = row["observation_date"]
            if not observed.startswith("2026-12-") or read_utc(row["available_at_utc"]) > as_of:
                continue
            values = chosen[row["series_id"]]
            candidate = {
                **row, "phase": "pilot", "snapshot_path": storage_path(meta),
                "remote_confirmed_at_utc": confirmed,
            }
            previous = values.get(observed)
            order = (read_utc(row["available_at_utc"]), candidate["snapshot_path"])
            if not previous or order > (read_utc(previous["available_at_utc"]), previous["snapshot_path"]):
                values[observed] = candidate
    selected = {}
    for series, values in chosen.items():
        dates = sorted(values)
        observed = [values[day] for day in dates if values[day]["source_status"] == "observed"]
        selected[series] = observed[-5:]
    return {"visibility": visibility, "series": selected,
            "ready": all(len(rows) == 5 for rows in selected.values())}
