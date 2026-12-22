"""Send one request to the OXL versioned API without exposing the bearer token."""

import argparse
import json
import os
import sys
from contextlib import ExitStack
from pathlib import Path

import httpx
from dotenv import dotenv_values

PRODUCTION = httpx.URL("https://oxfordshirexcleague.uk")
ENV_KEY = "WEBSITE_BACKEND_API_TOKEN"
REPO_ENV = Path(__file__).resolve().parents[4] / ".env"


def parse_request() -> tuple[argparse.Namespace, httpx.URL, dict[str, str]]:
    """Read the command arguments and assemble the request headers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="Target website origin")
    parser.add_argument("method", choices=("GET", "POST", "PATCH"))
    parser.add_argument("path", help="Versioned API path, including any query string")
    body = parser.add_mutually_exclusive_group()
    body.add_argument("--json-file", type=Path, help="UTF-8 JSON request body")
    body.add_argument("--file", type=Path, help="Document for a multipart request")
    parser.add_argument("--display-name", help="Display name for a multipart request")
    parser.add_argument(
        "--idempotency-key", help="Required for POST and reused on retry"
    )
    args = parser.parse_args()

    origin, url = target_url(parser, args)
    staff = url.path.startswith("/api/v1/staff/")
    has_body = args.json_file is not None or args.file is not None
    if args.method == "GET" and has_body:
        parser.error("GET does not take a request body")
    if args.method != "GET" and (not staff or not has_body):
        parser.error("POST and PATCH require a staff route and a request body")
    if args.display_name is not None and args.file is None:
        parser.error("--display-name requires --file")
    if (args.method == "POST") != bool(args.idempotency_key):
        parser.error("Supply --idempotency-key for POST requests only")

    headers = {"Accept": "application/json, application/problem+json"}
    if staff:
        token = os.environ.get(ENV_KEY, "").strip()
        if not token and origin == PRODUCTION:
            credentials = dotenv_values(REPO_ENV, interpolate=False)
            token = (credentials.get(ENV_KEY) or "").strip()
        if not token:
            parser.error(f"Set {ENV_KEY} for the target website")
        headers["Authorization"] = f"Bearer {token}"
    if args.idempotency_key:
        headers["Idempotency-Key"] = args.idempotency_key
    return args, url, headers


def target_url(
    parser: argparse.ArgumentParser, args: argparse.Namespace
) -> tuple[httpx.URL, httpx.URL]:
    """Validate the origin and ensure the request stays in the API namespace."""
    try:
        origin = httpx.URL(args.base_url)
        url = origin.join(args.path)
    except httpx.InvalidURL:
        parser.error("Enter a valid website origin and API path")

    loopback = origin.host in {"localhost", "127.0.0.1", "::1"}
    secure = origin.scheme == "https" or (origin.scheme == "http" and loopback)
    if (
        not origin.host
        or origin.userinfo
        or origin.raw_path != b"/"
        or origin.fragment
        or not secure
    ):
        parser.error("Provide an HTTPS origin or a loopback HTTP origin")
    if (
        not args.path.startswith("/api/v1/")
        or not url.path.startswith("/api/v1/")
        or url.fragment
    ):
        parser.error("Provide a path under /api/v1/ with an optional query string")
    return origin, url


def send_request(
    args: argparse.Namespace, url: httpx.URL, headers: dict[str, str]
) -> httpx.Response:
    """Send the optional JSON or multipart body and close any opened file."""
    with ExitStack() as stack:
        content = None
        data = None
        files = None
        if args.json_file is not None:
            content = args.json_file.read_text(encoding="utf-8-sig").encode("utf-8")
            json.loads(content)
            headers["Content-Type"] = "application/json"
        if args.file is not None:
            file = stack.enter_context(args.file.open("rb"))
            files = {"file": (args.file.name, file)}
            if args.display_name is not None:
                data = {"display_name": args.display_name}
        return httpx.request(
            args.method,
            url,
            headers=headers,
            content=content,
            data=data,
            files=files,
            timeout=60,
            follow_redirects=False,
        )


def main() -> int:
    """Send a single API request and report its result."""
    try:
        response = send_request(*parse_request())
    except (OSError, ValueError, httpx.RequestError) as exc:
        sys.stderr.write(f"Request failed: {type(exc).__name__}\n")
        return 1

    sys.stderr.write(f"HTTP {response.status_code}\n")
    for header in ("Location", "Retry-After"):
        if header in response.headers:
            sys.stderr.write(f"{header}: {response.headers[header]}\n")
    if response.content:
        sys.stdout.buffer.write(response.content + b"\n")
    return 0 if response.is_success else 1


if __name__ == "__main__":
    raise SystemExit(main())
