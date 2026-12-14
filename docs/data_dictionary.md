# Data dictionary and point-in-time joins

## raw.csv

| Field | Meaning |
| --- | --- |
| `series_id` | FRED series identifier from the seven-series allowlist |
| `observation_date` | Observation date returned by FRED |
| `realtime_start`, `realtime_end` | Date-level FRED real-time fields from the response |
| `value` | Literal FRED string, including decimal precision or `.` |
| `unit` | Percent |
| `source_status` | `observed` or `missing_at_source` |
| `available_at_utc` | Time the collector finished reading the successful series response |

## meta.json and publication receipt

`operation_date_et` is the operating date. `scheduled_at_utc` is the nominal slot inferred from the GitHub run creation timestamp for a scheduled workflow. A manual run has no nominal slot. Delays spanning more than one slot can make the inference ambiguous. `github_run_created_at_utc`, `started_at_utc`, each `received_at_utc`, and `snapshot_ready_at_utc` preserve independent times. The final field records when source collection has finished and the complete snapshot can be assembled. Use the row time for source access and the final field if analysis requires the whole run.

The per-series result records transport status and attempts, row count, and whether the requested end date was observed, explicitly missing, absent, associated with a market closure, or affected by a failed request. `target_absent` indicates an absent row and can reflect publisher lag. `transport_status=complete` means each request sequence returned a valid response, including valid empty responses.

The publishing process checks the remote branch after upload and appends a receipt under `receipts/<phase>/<UTC date>/<run_id>.json`. `remote_confirmed_at_utc` is a conservative bound for availability on that branch, conditional on the branch being publicly readable for a public analysis. The receipt binds the snapshot path and manifest hash to the data head observed at confirmation. A recovered capture retains its original collection timestamps and receives the actual remote confirmation time. For public analysis, require a confirmed receipt by the decision cutoff.

## Joining to C-US

Choose a common decision cutoff in UTC and an information set before joining. Match observations by their economic dates after filtering both sides by evidence of availability at the cutoff. For a collector information set with both inputs, use the later availability time as the earliest usable joint time. For a public information set, use comparable public confirmation or independently verified timestamps on both sides. A C-US run can finish before the RATES response for the same observation date. In that case the response enters the information set later. For C-US raw data inspect `fetched_at_utc`. For a model consuming its snapshot or computed output, also require evidence that the corresponding run or publication was available. A Git commit's authored time alone is insufficient evidence of public availability.

Select the latest eligible version within each series and observation date using actual retrieval time and preserve the selected run ID. A revised value seen tomorrow is excluded from today's cutoff even if its observation date is today. Carry the phase field into derived datasets and spell out handling of gaps and ties in any later analysis protocol.

## December pilot as warm-up

```sh
python3 -m rates_archive pilot-warmup --data /path/to/archive-data \
  --as-of 2027-01-04T23:17:00Z --visibility public
```

This read-only command selects up to five observed December dates per series, using eligible pilot snapshots and publication receipts. It emits raw rows and provenance and returns nonzero if any series has fewer than five usable dates. `--visibility collector` uses actual capture times for an analysis with access to the capture. An eventual calculation can combine the returned December inputs with official January rows using its own alignment and missing-value rules. Pilot observations remain outside the official observation population and retain their original run labels.
