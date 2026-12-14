import io
import json
import tempfile
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError

from rates_archive.audit import captures, health, warmup
from rates_archive.bundle import load_zip, manifest, storage_path, validate, write_zip
from rates_archive.collect import capture
from rates_archive.fred import fetch_series
from rates_archive.protocol import json_bytes, read_utc, scheduled_day, sha256, slot, utc_text
from rates_archive.publish import receipt_path

COMMIT = "a" * 40
PILOT_TIME = read_utc("2026-12-31T23:19:00Z")
OFFICIAL_TIME = read_utc("2027-01-04T23:19:00Z")
DECEMBER_DATES = [date(2026, 12, day) for day in (23, 24, 28, 29, 30, 31)]


def build_capture(when=PILOT_TIME, *, phase="pilot", run="301", attempt="1",
                  dates=DECEMBER_DATES, failed=None, missing=None, created=None,
                  trigger="schedule", official_ref=COMMIT, value="4.1200",
                  schedule_from=date(2026, 12, 14)):
    def fixture(series, start, end, secret, *, now):
        if series == failed:
            return [], {"result": "failed", "attempts": 3, "error": "http_500"}
        rows = [
            (str(observed), str(when.date()), str(when.date()),
             "." if (series, observed) == missing else value)
            for observed in dates if start <= observed <= end
        ]
        return rows, {"result": "ok", "attempts": 1, "received_at_utc": utc_text(now())}

    return capture(
        phase=phase, code_commit=COMMIT, official_ref=official_ref, run_id=run,
        run_attempt=attempt, trigger=trigger, github_created=created or when,
        api_key="test-secret", now=lambda: when, fetch=fixture, schedule_from=schedule_from,
    )


def save(root, files, *, confirmed=None):
    meta, _ = validate(files)
    relative = storage_path(meta)
    path = root / relative
    path.mkdir(parents=True)
    for name, data in files.items():
        (path / name).write_bytes(data)
    if confirmed:
        receipt = root / receipt_path(meta)
        receipt.parent.mkdir(parents=True, exist_ok=True)
        receipt.write_bytes(json_bytes({
            "snapshot_path": relative,
            "manifest_sha256": sha256(files["manifest.sha256"]),
            "data_head_at_confirmation": COMMIT,
            "remote_confirmed_at_utc": utc_text(confirmed),
        }))
    return path


class FredTests(unittest.TestCase):
    day = date(2026, 12, 24)

    def fetch(self, responses):
        responses = iter(responses)
        waits = []
        calls = []

        def opener(request, timeout):
            calls.append(request.full_url)
            value = next(responses)
            if isinstance(value, Exception):
                raise value
            return io.BytesIO(value)

        result = fetch_series(
            "DGS2", self.day, self.day, "test-secret", now=lambda: PILOT_TIME,
            sleep=waits.append, opener=opener,
        )
        return result, waits, calls

    def payload(self, value="4.1200", **extra):
        return json_bytes({
            "count": 1,
            "observations": [{
                "date": str(self.day), "realtime_start": "2026-12-31",
                "realtime_end": "2026-12-31", "value": value,
            }],
            **extra,
        })

    def test_429_and_bad_json_recover_with_original_source_precision(self):
        error = HTTPError("https://example.test/?key=test-secret", 429, "too many",
                          {"Retry-After": "4"}, io.BytesIO())
        (rows, result), waits, calls = self.fetch([error, b"<html>", self.payload()])
        self.assertEqual((waits, len(calls), result["attempts"]), ([4, 2], 3, 3))
        self.assertEqual(rows[0][-1], "4.1200")
        self.assertEqual(result["received_at_utc"], utc_text(PILOT_TIME))

    def test_oversized_retry_after_does_not_retry_early(self):
        error = HTTPError("https://example.test", 429, "too many",
                          {"Retry-After": "120"}, io.BytesIO())
        (rows, result), waits, calls = self.fetch([error])
        self.assertEqual((rows, result["error"], waits, len(calls)), ([], "http_429", [], 1))

    def test_permanent_schema_and_auth_errors_are_not_retried(self):
        for response, reason in [
            (self.payload(count=2), "invalid_schema"),
            (self.payload("NaN"), "invalid_schema"),
            (HTTPError("https://example.test/?key=test-secret", 400, "bad key", {}, io.BytesIO()),
             "http_400"),
        ]:
            with self.subTest(reason=reason):
                (rows, result), waits, calls = self.fetch([response])
                self.assertEqual((rows, result["error"], waits, len(calls)), ([], reason, [], 1))
                self.assertNotIn("test-secret", json.dumps(result))

    def test_transport_failure_exhausts_attempts_and_redacts_reason(self):
        (rows, result), waits, _ = self.fetch([URLError("test-secret")] * 3)
        self.assertEqual((rows, result, waits),
                         ([], {"result": "failed", "attempts": 3, "error": "transport_error"}, [1, 2]))

    def test_source_dot_and_empty_response_are_distinct(self):
        (missing, _), _, _ = self.fetch([self.payload(".")])
        (empty, result), _, _ = self.fetch([json_bytes({"count": 0, "observations": []})])
        self.assertEqual(missing[0][-1], ".")
        self.assertEqual((empty, result["result"]), ([], "ok"))


class CaptureTests(unittest.TestCase):
    def test_pilot_preserves_lookback_original_values_and_early_close(self):
        files = build_capture()
        meta, rows = validate(files)
        self.assertEqual(meta["observation_start"], "2026-12-18")
        self.assertEqual(meta["observation_end"], "2026-12-31")
        self.assertEqual(meta["market_status"], "early_close")
        self.assertEqual(len(rows), 42)
        self.assertEqual(rows[0]["value"], "4.1200")
        self.assertEqual(rows[0]["available_at_utc"], utc_text(PILOT_TIME))
        self.assertEqual(storage_path(meta), "snapshots/pilot/2026-12-31/301-1")
        self.assertNotIn(b"test-secret", files["meta.json"])

    def test_official_window_excludes_december_and_records_absence(self):
        files = build_capture(OFFICIAL_TIME, phase="official")
        meta, rows = validate(files)
        self.assertEqual((meta["observation_start"], meta["observation_end"]),
                         ("2027-01-04", "2027-01-04"))
        self.assertEqual(rows, [])
        self.assertEqual(meta["series_results"]["DGS2"]["target_status"], "target_absent")
        self.assertEqual(meta["transport_status"], "complete")

    def test_official_needs_approved_commit_and_start_date(self):
        with self.assertRaisesRegex(ValueError, "reviewed commit"):
            build_capture(OFFICIAL_TIME, phase="official", official_ref="b" * 40)
        with self.assertRaisesRegex(ValueError, "outside"):
            build_capture(read_utc("2027-01-01T23:19:00Z"), phase="official")
        with self.assertRaisesRegex(ValueError, "differs from RATES_MODE"):
            build_capture(OFFICIAL_TIME)

    def test_manual_can_run_early_with_schedule_locked(self):
        early = read_utc("2026-12-14T14:00:00Z")
        files = build_capture(early, trigger="workflow_dispatch", schedule_from=None)
        self.assertEqual(validate(files)[0]["operation_date_et"], "2026-12-14")
        for start in (None, date(2026, 12, 15)):
            with self.subTest(start=start), self.assertRaisesRegex(ValueError, "schedule"):
                build_capture(early.replace(hour=23, minute=19), schedule_from=start)

    def test_schedule_opens_at_configured_slot_and_preserves_official_dates(self):
        early = read_utc("2026-12-14T23:19:00Z")
        files = build_capture(early, schedule_from=date(2026, 12, 14))
        self.assertEqual(validate(files)[0]["scheduled_at_utc"], "2026-12-14T23:17:00Z")
        for day in (1, 2, 3):
            now = read_utc(f"2027-01-0{day}T23:19:00Z")
            with self.assertRaisesRegex(ValueError, "outside"):
                build_capture(now, phase="official", trigger="workflow_dispatch")

    def test_market_holiday_dot_and_failed_series_are_recorded_separately(self):
        christmas = read_utc("2026-12-25T23:19:00Z")
        meta, rows = validate(build_capture(
            christmas, failed="DGS2", missing=("DGS1", date(2026, 12, 24)),
        ))
        self.assertEqual(meta["transport_status"], "partial")
        self.assertTrue(storage_path(meta).startswith("failed_runs/pilot/"))
        self.assertEqual(meta["series_results"]["DGS2"]["target_status"], "request_failed")
        self.assertEqual(meta["series_results"]["DGS1"]["target_status"], "market_closed")
        self.assertEqual([row["value"] for row in rows if row["source_status"] == "missing_at_source"], ["."])

    def test_delayed_run_keeps_et_slot_distinct_from_utc_capture_date(self):
        when = read_utc("2026-12-31T06:05:00Z")
        created = read_utc("2026-12-30T23:27:00Z")
        meta, _ = validate(build_capture(when, created=created))
        self.assertEqual(meta["operation_date_et"], "2026-12-30")
        self.assertEqual(meta["scheduled_at_utc"], "2026-12-30T23:17:00Z")
        self.assertEqual(meta["observation_end"], "2026-12-30")
        self.assertIn("/2026-12-31/", storage_path(meta))

    def test_scheduled_day_and_dst(self):
        self.assertEqual(scheduled_day(read_utc("2027-01-09T06:10:00Z")), date(2027, 1, 8))
        self.assertEqual(utc_text(slot(date(2027, 1, 4))), "2027-01-04T23:17:00Z")
        self.assertEqual(utc_text(slot(date(2027, 7, 6))), "2027-07-06T22:17:00Z")

    def test_manifest_and_schema_are_verified_independently(self):
        files = build_capture()
        files["raw.csv"] = files["raw.csv"].replace(b"4.1200", b"NaN", 1)
        with self.assertRaisesRegex(ValueError, "manifest"):
            validate(files)
        files["manifest.sha256"] = manifest(files)
        with self.assertRaisesRegex(ValueError, "invalid observed"):
            validate(files)

    def test_archive_artifact_preserves_bytes_and_checks_outer_digest(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "capture.zip"
            files = build_capture()
            write_zip(path, files)
            digest = sha256(path.read_bytes())
            self.assertEqual(load_zip(path, digest), files)
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                load_zip(path, "0" * 64)
            with zipfile.ZipFile(path, "a") as archive:
                archive.writestr("../foreign.txt", "unexpected")
            with self.assertRaisesRegex(ValueError, "unexpected artifact"):
                load_zip(path, sha256(path.read_bytes()))


class AuditTests(unittest.TestCase):
    def test_cutoff_blocks_later_vintage_and_later_publication(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            early = read_utc("2026-12-30T23:19:00Z")
            late = read_utc("2027-01-01T03:00:00Z")
            save(root, build_capture(early), confirmed=early + timedelta(minutes=1))
            save(root, build_capture(run="302", value="9.99"), confirmed=late)
            cutoff = PILOT_TIME + timedelta(minutes=5)
            public = warmup(root, cutoff, "public")
            collector = warmup(root, cutoff, "collector")
            self.assertTrue(public["ready"])
            self.assertTrue(collector["ready"])
            self.assertEqual(public["series"]["DGS2"][-1]["value"], "4.1200")
            self.assertEqual(public["series"]["DGS2"][-1]["observation_date"], "2026-12-30")
            self.assertEqual(collector["series"]["DGS2"][-1]["value"], "9.99")
            self.assertTrue(all(row["phase"] == "pilot" for row in public["series"]["DGS2"]))

    def test_warmup_reports_short_history(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            save(root, build_capture(dates=DECEMBER_DATES[-2:]), confirmed=PILOT_TIME)
            result = warmup(root, PILOT_TIME, "public")
            self.assertFalse(result["ready"])
            self.assertEqual(len(result["series"]["DGS3MO"]), 2)

    def test_audit_detects_gap_and_corrupt_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = save(root, build_capture(), confirmed=PILOT_TIME)
            report = health(root, read_utc("2026-12-31T03:55:00Z"), "pilot", date(2026, 12, 23))
            self.assertTrue(any("missing scheduled capture" in error for error in report["errors"]))
            (path / "raw.csv").write_text("changed")
            with self.assertRaisesRegex(ValueError, "manifest"):
                list(captures(root))

    def test_audit_separates_a_known_awaiting_release_from_operational_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            save(root, build_capture(OFFICIAL_TIME, phase="official"), confirmed=OFFICIAL_TIME)
            report = health(root, read_utc("2027-01-05T03:48:00Z"), "official")
            self.assertEqual(report["errors"], [])
            self.assertEqual(report["latest_observed"], {})


    def test_manual_health_requires_real_coverage_and_does_not_expect_unarmed_slots(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            now = read_utc("2026-12-16T03:55:00Z")
            self.assertIn("complete manual pilot", health(root, now, "pilot")["errors"][0])
            early = read_utc("2026-12-15T14:00:00Z")
            save(
                root,
                build_capture(early, trigger="workflow_dispatch", dates=[date(2026, 12, 14)]),
                confirmed=early + timedelta(minutes=1),
            )
            self.assertEqual(health(root, now, "pilot")["errors"], [])
            self.assertEqual(health(root, now, "pilot", date(2026, 12, 16))["errors"], [])
            self.assertTrue(any("missing scheduled capture" in error for error in
                                health(root, now, "pilot", date(2026, 12, 15))["errors"]))
