# Import the original competition archive

Use `scripts/import_legacy_archive.py` for the one-off competition backfill. The older PDF migration scripts have different matching and replacement behaviour.

## Prepare and review locally

```powershell
uv run python scripts/import_legacy_archive.py --prepare --manifest temp/history.json
uv run python scripts/import_legacy_archive.py --manifest temp/history.json --database temp/rehearsal/app.duckdb --uploads temp/rehearsal/uploads
```

Preparation inventories dated round packets, uses course notices with explicit dates and transcribes supported final standings and race layouts. The manifest records the relative source path and page where available. It starts with `reviewed` set to `false`. Review the dry-run conflicts and the flagged partial sources. Use the relevant printed table or a manually checked OCR transcription to add missing records to the manifest. Use compressed PDF fallbacks for information that remains unverified or untranscribed. Keep the manifest and reports with the local source archive outside Git.

Review the published round number, venue and date before resolving a fixture conflict. Keep gaps in numbering. A published schedule without results is shown as a schedule, and addresses and scores with no source evidence remain blank. Final standings and winner records use the original published positions, including official ties. Archive standings are protected from live scoring.

The manifest can record an `expected_placeholder_date` for a fixture with a directly verified date correction. The importer checks the existing date, round title, generic venue label and blank address before applying the correction. The fixture ID and linked results are preserved.

The dry run operates on a disposable copy and reports the resulting database size and additional file bytes. Rehearse with the same database and results upload layout that will be installed. Existing matching PDFs are reused. New fallback PDFs are losslessly compressed and stored once by content.

## Apply a reviewed manifest

After review, set `reviewed` to `true` in the manifest and apply first to the rehearsal copy.

```powershell
uv run python scripts/import_legacy_archive.py --apply --manifest temp/history.json --database temp/rehearsal/app.duckdb --uploads temp/rehearsal/uploads
```

Run it a second time without `--apply`. Expect zero new records and files. Verify fixture dates and venues, standings and ties, result tables and PDF downloads on the website. Staff can edit a historical standings row from its standings table and rename a season from the Rounds page. Fixing a missing round number uses the existing round editor.

For the VPS, first deploy the compatible code and migrate the schema. Arrange a maintenance window, stop the site and take a checkpointed database backup. Prepare the replacement from that exact snapshot and a mirror of the relevant result uploads off the VPS. Install only the verified replacement database and the new files under `uploads/results/legacy/` before restarting. The importer refuses a database with a pending WAL and refuses an apply above 100 MiB of permanent growth. Check available space for the staged database and backup as well.

After restart, verify health, a historical fixture, a final standings table, a PDF download and the active season. If any verification fails, stop the site, restore the pre-import checkpoint and remove only the fallback files added by the import.
