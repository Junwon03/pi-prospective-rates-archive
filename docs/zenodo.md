# External protocol checkpoint

## Offline review export

Run from the code checkout after recording the reviewed files in a local commit.

```sh
python3 -m rates_archive prepare-release --code-ref HEAD --output dist/offline-review
```

The command extracts that immutable code commit, tests the extracted copy, and records code, protocol and calendar hashes, exact series list, dates and test result. The review export precedes the pilot-data commit.

## Official checkpoint

After the pilot, identify the actual reviewed code commit and the verified pilot commit on the archive branch. Run the same command with both references and a new output directory.

```sh
python3 -m rates_archive prepare-release \
  --code-ref FULL_REVIEWED_CODE_SHA \
  --pilot-ref FULL_PILOT_DATA_SHA \
  --output dist/rates-collection-v1
```

The official candidate adds a pilot-only archive export, a raw warm-up inventory and both commit IDs. It requires actual complete manual and scheduled pilot captures, receipts, and five usable December dates per series by the January 1 effective-time cutoff. Before publication, compare `release.json` and the capture and recovery results from pilot operations. Run the checksum tool from inside the package directory, for example `shasum -a 256 -c manifest.sha256`.

## Zenodo deposit after approval

Use the approved package as a dataset deposit titled **Π Prospective Rates Archive — collection protocol v1 and pilot checkpoint**. Enter the approved creators, attribution, license, release date, code repository and version. Link the existing C-US archive as a related research resource. Use the RATES package's own version DOI. Reserve it in a Zenodo draft if it needs to be cited before publication. Deposit the exact files in the verified manifest and record the resulting version DOI alongside the two Git commits. For later checkpoints, use a new version with the newest data commit and verification report while keeping earlier deposits intact.

- [Create and verify a Zenodo draft](https://help.zenodo.org/docs/deposit/create-new-upload/)
- [Reserve a Zenodo DOI](https://help.zenodo.org/docs/deposit/describe-records/reserve-doi/)
