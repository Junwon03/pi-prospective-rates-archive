import csv
import hashlib
import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

UTC = timezone.utc
ROOT = Path(__file__).resolve().parents[1]
PROTOCOL_PATH = ROOT / "config/protocol.json"
CALENDAR_PATH = ROOT / "config/calendar_exceptions.csv"
PROTOCOL = json.loads(PROTOCOL_PATH.read_text(encoding="utf-8"))
SERIES = tuple(PROTOCOL["series"])
NY = ZoneInfo(PROTOCOL["timezone"])
PILOT_START = date.fromisoformat(PROTOCOL["pilot_start"])
EFFECTIVE = date.fromisoformat(PROTOCOL["effective_date"])
OFFICIAL_START = date.fromisoformat(PROTOCOL["official_observation_start"])
SLOT_TIME = time.fromisoformat(PROTOCOL["scheduled_time"])
LOOKBACK = PROTOCOL["lookback_calendar_days"]


def sha256(content):
    return hashlib.sha256(content).hexdigest()


def utc_text(value):
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def read_utc(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None or stamp.utcoffset() != timedelta(0):
        raise ValueError("UTC timestamp required")
    return stamp


def json_bytes(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")


def calendar():
    with CALENDAR_PATH.open(newline="", encoding="utf-8") as handle:
        return {date.fromisoformat(row["date"]): row["market"] for row in csv.DictReader(handle)}


def market(day, exceptions):
    return exceptions.get(day, "closed" if day.weekday() >= 5 else "open")


def phase_for(day):
    if PILOT_START <= day < EFFECTIVE:
        return "pilot"
    if day >= OFFICIAL_START:
        return "official"
    return None


def slot(day):
    return datetime.combine(day, SLOT_TIME, NY).astimezone(UTC)


def scheduled_day(created_at):
    """Infer a slot from GitHub's run creation time, distinct from fetch time."""
    day = created_at.astimezone(NY).date()
    if created_at < slot(day):
        day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def observation_range(phase, actual_day, operation_day):
    end = min(actual_day, operation_day)
    start = end - timedelta(days=LOOKBACK - 1)
    if phase == "official":
        start = max(start, OFFICIAL_START)
    return start, end


def capture_window(trigger, created_at, started_at, requested_phase, schedule_from=None):
    """Resolve the operating date while keeping scheduled capture off by default."""
    today = started_at.astimezone(NY).date()
    if trigger == "schedule":
        day = scheduled_day(created_at)
        if schedule_from is None or day < schedule_from:
            return None
    elif trigger == "workflow_dispatch":
        day = today
    else:
        raise ValueError("unsupported capture trigger")
    phase = phase_for(today)
    if phase is None or phase_for(day) != phase:
        return None
    if phase != requested_phase:
        raise ValueError("capture phase differs from RATES_MODE")
    return day
