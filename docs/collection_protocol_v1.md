# Treasury rates collection protocol v1

## Dates and scope

December 14–31, 2026 is the eligible pilot window in America/New_York. Record the actual first pilot capture separately. The schedule begins only after the live rollout checks pass and the repository variable records the first eligible scheduled date. The protocol takes effect January 1, 2027 at 00:00 in America/New_York. Official observations are eligible from January 4, 2027. The first official scheduled capture is January 4 at 18:17 ET. If FRED has yet to publish January 4 values at that cutoff, the first numeric observations are archived when actually retrieved.

The exact allowlist, dates, timezone, schedule time and fourteen-day window are in [config/protocol.json](../config/protocol.json). The storage contract covers daily nominal Treasury constant-maturity yield levels as returned by FRED, capture metadata and file integrity records.

## Capture

Use FRED v1 `series/observations` in JSON, with untransformed units, output type 1 and one request sequence per series. Request the inclusive trailing fourteen calendar dates ending on the ET operating date, bounded by actual ET capture date. Official requests are additionally clipped at January 4, 2027. Archive the real-time fields in the response as supplied. A December pilot capture may include actual observations dated before the pilot start within its request window. Its collection provenance remains the actual pilot run time.

During a normal run all series are attempted independently. A twelve-second HTTP operation timeout and at most three attempts per series bound retry work together with the workflow timeout. Retry 408, 429, 5xx, transport failures and invalid JSON. Honor Retry-After within a thirty-second retry-delay budget. If it asks for a longer wait, retain the failure for operational review. Permanent HTTP failures and invalid response schema finish that series immediately.

Calendar annotations describe expected U.S. fixed-income market status. The [SIFMA schedule](https://www.sifma.org/resources/guidelines/holiday-schedule), [December 2026 Federal Reserve release calendar](https://www.federalreserve.gov/newsevents/2026-December.htm) and [H.15 release page](https://www.federalreserve.gov/releases/h15/) document different events. Use actual FRED responses to establish what the collector could access. Retain unexpected source rows when they satisfy the request contract.

## Storage and changes

The output consists of `raw.csv`, `meta.json` and `manifest.sha256`. Complete transport goes under `snapshots/<phase>/<capture-start UTC date>/<run_id>/`. Partial and failed transport goes under `failed_runs/<phase>/…`. An empty valid response can produce a header-only CSV. CSV rows preserve the literal FRED value, including the missing marker `.`. When the source omits a target date, its status is recorded in metadata.

The original files are append-only. A later capture can repeat or revise values and has its own run and availability times. Keep missed operating slots visible. Any deliberate historical retrieval belongs in a separately labeled historical archive with its actual retrieval time. The fourteen-day window limits which revisions this collection can observe.

Each capture pins its code commit and the SHA-256 of the machine-readable protocol and calendar. The December protocol checkpoint also pins its documentation, offline validation report, scope and data-branch commit. Record later amendments as reviewed versions with effective dates while preserving prior captures and receipts.
