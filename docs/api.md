# OXL API operations

The two API surfaces are disabled by default. Set `PUBLIC_API_ENABLED=true` for public reads and Swagger UI, and `STAFF_API_ENABLED=true` for the staff API, token manager and staff contract. Restart the service after changing its environment. Deployment applies migration `0037_api_access.sql` using the normal database migration runner. Turn either flag off to withdraw that surface. The additive tables can remain after rollback.

| Surface | URL |
| --- | --- |
| Public Swagger UI | `/api/docs` |
| Public OpenAPI 3.1 | `/api/v1/openapi.json` |
| Staff token management | `/api/tokens` |
| Staff examples and contract | `/api/staff-reference` |
| Staff API | `/api/v1/staff/` |

Staff issue a token using their website password and select competition, content or document permissions. Tokens expire after 30 days by default and may be set to last up to 90 days. Revoke them from the token manager. To rotate, create a replacement, update the integration's secret, verify the integration, then revoke the previous token.

Send tokens in the HTTPS Authorization header. For creates, send a client-generated `Idempotency-Key`. Reuse the same key and payload when retrying a particular request within 24 hours. Create responses give the new resource ID and a Location header. PATCH requests change the provided fields. Documents use multipart form data for upload and replacement. Existing guides and Rules & Constitution accept HTML and use the same sanitisation as the website editor.

For fixture creates, supply both latitude and longitude if coordinates are available. When both are omitted the API saves them as `null`. Fixture API requests do not geocode the address.

## Document scanner

Set `API_DOCUMENT_SCANNER` to the absolute path of a trusted executable that receives the path to one temporary file. Return 0 for clean, 1 for detected threats, and another status for errors. Use a scanner with current signatures. Ensure its configured size and archive limits cover the API policy, including 20 MiB files, archive contents up to 100 MiB and 2,000 entries. Configure the scanner to signal scans skipped for limits, encrypted content or malformed archives as errors or detections. The API times out the scanner after 30 seconds and rejects uploads when scanning is unavailable. Reads and metadata edits remain available.

On staging, verify a clean upload, an approved harmless malware test signature and scanner unavailability. Confirm that rejected replacements leave the previous download available. Set nginx's API body limit to accommodate a 20 MiB file plus multipart overhead while retaining the application's lower JSON cap.

## Traffic and release checks

| Request class | Limits |
| --- | --- |
| Public reads, schema and Swagger UI assets | 120/min per IP and 1,200/min overall |
| Staff API and staff reference before authentication | 60/min per IP and 300/min overall |
| Authenticated staff API | 30/min per account, shared across its tokens |
| Staff document uploads and replacements | 5/min per account within the staff API budgets |
| Password re-entry for token issuance | 5 per 15 minutes per account and per IP |

These limits run in the single Uvicorn worker and reset on restart. Clients should respect the `Retry-After` header on `429`. Before enabling production access, verify Cloudflare, nginx and Uvicorn correctly resolve HTTPS and client addresses, including when a request supplies a forwarding header. Keep the origin reachable only through the intended proxies. Confirm API credentials, submitted content and upload bodies are omitted from proxy and application logging.

Review the public result schema and privacy notice, including the treatment of junior and ambiguous categories. Verify an anonymous public read and a staff create and edit against staging data. Enable public reads first, then enable staff integrations. After rollout, check `429` and `5xx` rates, response times, upload failures and staff audit events in the service journal.
