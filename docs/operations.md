# Operations and review

## Before enabling the pilot

1. Review the local code and validation package for `pi-prospective-rates-archive`. Approve the repository visibility and source attribution before public redistribution.
2. After deployment approval, create the independent repository with default branch `main`. Seed `archive-data` with a single empty-tree commit and confirm both branches are accessible. Protect both against force push and deletion. Keep normal fast-forward appends by the Actions publisher possible on the data branch. Use the GitHub settings of this project only.
3. Verify that `origin` resolves to the new project, the data branch contains only archive records and workflow rules grant the scoped permissions declared in the YAML. Verify the concurrency policy and IANA schedule support in the hosted repository. Configure `RATES_FRED_API_KEY` as a secret of the new repository. Leave `RATES_MODE` unset until the manual pilot is authorized. Leave `RATES_SCHEDULE_FROM_ET` unset while testing the manual run. Workflows with publication capability are gated on `main`, the repository name and mode.
4. Following pilot activation, set `RATES_MODE=pilot` and manually dispatch the collector. Confirm seven-series coverage, artifact upload, an independent recomputation of the published hashes and a remote receipt. Dispatch health manually and require it to pass. Only after these checks set `RATES_SCHEDULE_FROM_ET` to the next eligible ET date with an unelapsed slot. Then verify the first scheduled run. The health check expects scheduled runs beginning on that date. Check December 24 and 31 as early-close sessions and December 25 as a holiday against the actual FRED responses. January 1 is outside both capture windows.

The archive branch can be seeded after approval from a local clone of the new GitHub repository. With the intended Git identity configured in that clone, create an empty tree with `git mktree </dev/null`, create its root commit with `git commit-tree <empty-tree-id> -m 'Initialize rates data branch'`, and publish that commit to `refs/heads/archive-data` once. The collector subsequently requires the branch to exist.

## Recovery from failed Git publication

The capture job uploads `capture.zip` before Git publication with thirty-day retention, under `rates-capture-<run ID>-<attempt>`. The capture job summary contains the SHA-256 of the inner ZIP file. Archive files have their own hashes too. If publishing or writing the receipt fails, use **Recover a saved Treasury capture** on `main` with the original run ID, attempt and SHA-256. The workflow validates the source collection run, ZIP hash, file list, manifest, schema and run identity, then attempts a normal fast-forward append. This recovery uses the archived bytes directly. Re-running a publication job reuses the capture attempt recorded in job outputs.

Check for both the snapshot and the receipt after recovery. If snapshot bytes were already posted, publishing compares those bytes and adds only a missing receipt. If the bytes differ at the same capture path, keep both sources for investigation and leave the existing path intact. Recover before artifact expiry. When an artifact cannot be recovered, document the missing execution and preserve any later retrieval under its actual capture time. A cancelled or dropped cron can produce no artifact. The health job detects an absent slot after a four-hour allowance. GitHub cron is best effort. The nominal slot derived from run creation is an operational estimate, separate from source timestamps.

## Pilot evidence and official activation

- Record the manual and scheduled pilot run IDs, complete fetches, failure and recovery exercise results, and the data-branch commit used for review. Exercise HTTP failures with offline fixtures and Git failures with a local bare Git repository.
- Run the release procedure in [zenodo.md](zenodo.md) on the reviewed code commit and pinned pilot data commit. Verify that the package includes five eligible December observations for each series at the stated cutoff and that original pilot receipts remain available. Record any coverage gap explicitly.
- Pin `RATES_OFFICIAL_REF` to the full code commit from the official release package. Set `RATES_MODE=official` following the official readiness decision. The collector checks the official capture date and pins the code checkout to that commit. January 4 at 18:17 ET is the first scheduled official attempt. Verify when January 4 numeric observations first appear. Treat a missing source row as pending during the freshness allowance.
- For later maintenance, inspect the market exception table and the source calendar before the covered dates expire. The health job allows an extra market session for freshness, surfaces older missing values and checks expected runs over the rolling fourteen-day audit window.

```sh
python3 -m rates_archive health --data /path/to/archive-data --phase pilot
```

The offline test suite covers payload failures, timezone boundaries, the pilot and official date guards, published-versus-collected cutoffs, artifact validation, and Git rejection and recovery. Hosted authorization, live FRED responses, GitHub cron timing and any Zenodo publication require separate live verification after approval.
