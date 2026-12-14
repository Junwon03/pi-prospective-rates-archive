"""Capture, verify and prepare release checkpoints for raw FRED rates."""

import argparse
import json
import os
import subprocess
from zipfile import BadZipFile
from datetime import date, datetime
from pathlib import Path

from .audit import health, warmup
from .bundle import load_zip, validate, write_zip
from .collect import capture
from .protocol import UTC, read_utc, sha256
from .publish import git, publish, verify_remote
from .release import prepare


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    collect = commands.add_parser("capture")
    collect.add_argument("--output", type=Path, required=True)
    collect.add_argument("--phase", choices=("pilot", "official"), required=True)
    collect.add_argument("--created-at", required=True, type=read_utc)
    publication = commands.add_parser("publish")
    publication.add_argument("--artifact", type=Path, required=True)
    publication.add_argument("--sha256", required=True)
    publication.add_argument("--source-run", required=True)
    publication.add_argument("--source-attempt", required=True)
    publication.add_argument("--repository", type=Path, default=Path("."))
    audit = commands.add_parser("health")
    audit.add_argument("--data", type=Path, required=True)
    audit.add_argument("--phase", choices=("pilot", "official"), required=True)
    select = commands.add_parser("pilot-warmup")
    select.add_argument("--data", type=Path, required=True)
    select.add_argument("--as-of", type=read_utc, required=True)
    select.add_argument("--visibility", choices=("collector", "public"), default="public")
    release = commands.add_parser("prepare-release")
    release.add_argument("--code-ref", required=True)
    release.add_argument("--pilot-ref")
    release.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        schedule = os.environ.get("RATES_SCHEDULE_FROM_ET")
        schedule_from = date.fromisoformat(schedule) if schedule else None
        if args.command == "capture":
            files = capture(
                phase=args.phase,
                code_commit=git(Path("."), "rev-parse", "HEAD").stdout.decode().strip(),
                official_ref=os.environ.get("RATES_OFFICIAL_REF"),
                run_id=os.environ["GITHUB_RUN_ID"], run_attempt=os.environ["GITHUB_RUN_ATTEMPT"],
                trigger=os.environ["GITHUB_EVENT_NAME"], github_created=args.created_at,
                api_key=os.environ.get("RATES_FRED_API_KEY", ""),
                schedule_from=schedule_from,
            )
            write_zip(args.output, files)
            meta, _ = validate(files)
            digest = sha256(args.output.read_bytes())
            print(json.dumps({"sha256": digest, "transport_status": meta["transport_status"]}))
            if output := os.environ.get("GITHUB_OUTPUT"):
                with open(output, "a", encoding="utf-8") as handle:
                    handle.write(f"sha256={digest}\ntransport_status={meta['transport_status']}\n")
            return 0
        if args.command == "publish":
            verify_remote(args.repository, os.environ["GITHUB_REPOSITORY"])
            files = load_zip(args.artifact, args.sha256)
            meta, _ = validate(files)
            if (meta["github_run_id"], meta["github_run_attempt"]) != (args.source_run, args.source_attempt):
                raise ValueError("artifact is from a different run or attempt")
            print(publish(args.repository, files))
            return 0
        if args.command == "health":
            report = health(args.data, datetime.now(UTC), args.phase, schedule_from)
            print(json.dumps(report, indent=2))
            return int(bool(report["errors"]))
        if args.command == "pilot-warmup":
            selected = warmup(args.data, args.as_of, args.visibility)
            print(json.dumps(selected, indent=2))
            return int(not selected["ready"])
        print(json.dumps(prepare(Path("."), args.code_ref, args.output, args.pilot_ref), indent=2))
        return 0
    except (ValueError, RuntimeError, OSError, KeyError, BadZipFile, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
