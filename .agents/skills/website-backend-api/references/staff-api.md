# Staff API routes

Paths below are relative to `/api/v1/staff`. Scope checks apply to staff reads as well as writes.

| Resource | Scope | `GET` | `POST` | `PATCH` |
| --- | --- | --- | --- | --- |
| Fixtures | `competition` | `/fixtures/{fixture_id}` | `/seasons/{season_id}/fixtures` | `/fixtures/{fixture_id}` |
| Races | `competition` | `/races/{race_id}` | `/fixtures/{fixture_id}/races` | `/races/{race_id}` |
| Rules & Constitution | `content` | `/rules-and-constitution` | | `/rules-and-constitution` |
| Administration guides | `content` | `/administration/guides`, `/administration/guides/{slug}` | | `/administration/guides/{slug}` |
| External links | `content` | `/links`, `/links/{link_id}` | `/links` | `/links/{link_id}` |
| Administration sections | `documents` | `/administration/sections`, `/administration/sections/{section_id}` | `/administration/sections` | `/administration/sections/{section_id}` |
| Administration documents | `documents` | `/administration/sections/{section_id}/documents`, `/administration/documents/{document_id}` | `/administration/sections/{section_id}/documents` | `/administration/documents/{document_id}`, `/administration/documents/{document_id}/file` |

- Fixtures require `title`, `date` (`YYYY-MM-DD`), `location_name` and `address` on create. Send both `latitude` and `longitude` when setting coordinates. The API does not geocode addresses. A `timetable` update supplies the whole desired list, so preserve existing entry IDs and race links where applicable. Race creation requires `name` and accepts `display_order`. See [competition models and routes](../../../../src/website/web/api/competition.py).
- Rules and guide updates take `{"content":"<p>…</p>"}` and replace the whole HTML body after sanitisation. Read the current HTML before editing a portion. A link create requires `title`, `url` and `category`. Set `is_active: true` when explicitly publishing it. See [content models and routes](../../../../src/website/web/api/content.py).
- Section creation requires `slug` and `title`. Document creation is multipart with `file` and `display_name`. Use a JSON `display_name` on the document detail URL for a rename. Use multipart `file` and optional `display_name` on the `/file` URL for replacement. The server scans every upload and replacement. See [document models and routes](../../../../src/website/web/api/documents.py).
- For feature flags, staff token management, upload limits and rate limits, see [OXL API operations](../../../../docs/api.md).

## Request examples

These commands use `$api` and `$origin` from the skill. Replace the sample IDs with IDs verified on the selected origin. Supply a new key for each distinct create. Keep `$key` for retries of that create.

```powershell
$key = [guid]::NewGuid().ToString()
# race.json contains {"name":"U14 Girls","display_order":1}
uv run --no-sync python $api --base-url $origin POST /api/v1/staff/fixtures/42/races --json-file race.json --idempotency-key $key

# patch.json contains {"display_order":2}
uv run --no-sync python $api --base-url $origin PATCH /api/v1/staff/races/17 --json-file patch.json

uv run --no-sync python $api --base-url $origin PATCH /api/v1/staff/administration/documents/9/file --file guide.pdf --display-name 'Updated guide'
```
