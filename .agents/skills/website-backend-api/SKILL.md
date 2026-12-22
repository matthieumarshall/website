---
name: website-backend-api
description: Use the Oxfordshire Cross Country League website's versioned backend API to read competition data or manage fixtures, races, links, rules, guides, administration sections, and documents. Use for requests to query or change website data through the API.
---

# OXL website backend API

Run from the root of the `website` Git repository. The production origin is `https://oxfordshirexcleague.uk`. Use the environment requested by the user. For a write, resolve any ambiguity about the target environment or record before sending the request.

- Use anonymous `GET /api/v1/...` for seasons, fixtures, races, results and standings. Start with `GET /api/v1/seasons` to find season IDs, then list a season's fixtures or a fixture's races to find their IDs. The public contract is `GET /api/v1/openapi.json`.
- Use `/api/v1/staff/...` for authenticated reads, creates and updates. The API currently exposes `GET`, `POST` and `PATCH`. If asked to delete a record, report that the versioned API has no delete endpoint. Link deactivation via `is_active: false` is available when it matches the request.
- Read [the staff routes and payload notes](references/staff-api.md) before choosing a staff endpoint. Consult the router models for exact fields. The deployed staff contract at `/api/staff-reference/openapi.json` requires a staff website session. The API token authenticates only the staff integration routes.
- For paginated responses, read `items` and pass `next_offset` as `offset` until `next_offset` is `null` or enough results have been collected. The default `limit` is 50 and the maximum is 100.

## Send requests

Use the bundled helper with the repository's Python environment. It sends a bearer token from `WEBSITE_BACKEND_API_TOKEN` on staff requests only. For the production origin, it falls back to the ignored repository `.env` if the variable is missing from the process. For another origin, use a process token issued for that environment. Keep the token out of prompts, command arguments, output, and Git. Use a trusted HTTPS origin or an explicitly selected loopback development server.

```powershell
$api = '.agents/skills/website-backend-api/scripts/request.py'
$origin = 'https://oxfordshirexcleague.uk'
uv run --no-sync python $api --base-url $origin GET '/api/v1/seasons?limit=10'
uv run --no-sync python $api --base-url $origin GET '/api/v1/staff/links?limit=10'
```

The helper prints the response body to stdout and the status, `Location` and `Retry-After` to stderr when available. It exits nonzero for non-2xx responses and does not follow redirects.

## Make and verify changes

1. Read the current resource or parent on the target origin. Match stable IDs to the intended record and send only the changes requested. For `PATCH`, provide the fields to change and use explicit `null` only where the route accepts it.
2. Provide JSON in a UTF-8 file with `--json-file`. For document uploads and file replacements, use `--file` and the `--display-name` option as required by the route. Each `POST` needs its own `--idempotency-key` such as a new GUID. Keep that key and the same request payload or file for retries of that create within 24 hours. Capture the returned ID and `Location` on `201`.
3. Check `application/problem+json` for error details. For `401`, check token availability, expiry, or revocation. For `403`, check staff access and the route's required scope. For `404`, check the route, target ID, and whether the surface is enabled. For `409` on a create, investigate the key and payload before sending another request. On `429`, respect `Retry-After`. After an uncertain `POST` outcome, reuse the same key within its replay window or reconcile by reading before attempting another create. After an uncertain `PATCH`, read back the record before retrying.
4. Verify the resulting fields with a `GET` on the same origin. Report the operation, resource identifier, and confirmed outcome.
