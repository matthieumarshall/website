"""Validate API uploads and scan them outside the public file directory."""

import io
import stat
import subprocess  # nosec B404
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from website.errors import InvalidRequestError, ServiceUnavailableError
from website.services.uploads import FileStore, UploadedFile

_MAX_ARCHIVE_CONTENT = 100 * 1024 * 1024
_MAX_ARCHIVE_ENTRIES = 2_000
_OFFICE_ENTRY = {".docx": "word/document.xml", ".xlsx": "xl/workbook.xml"}


def _check_archive(data: bytes, suffix: str) -> None:
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if (
                len(entries) > _MAX_ARCHIVE_ENTRIES
                or sum(entry.file_size for entry in entries) > _MAX_ARCHIVE_CONTENT
            ):
                raise InvalidRequestError(
                    "Archive exceeds the expanded size or entry limit"
                )
            if any(
                entry.flag_bits & 1
                or stat.S_ISLNK(entry.external_attr >> 16)
                or entry.filename.startswith("/")
                or chr(92) in entry.filename
                or ".." in PurePosixPath(entry.filename).parts
                or ":" in entry.filename
                for entry in entries
            ):
                raise InvalidRequestError(
                    "Archive contains an unsafe path or encrypted data"
                )
            if suffix in _OFFICE_ENTRY and not {
                "[Content_Types].xml",
                _OFFICE_ENTRY[suffix],
            }.issubset(archive.namelist()):
                raise InvalidRequestError(
                    "Archive does not contain the expected Office document"
                )
            if archive.testzip() is not None:
                raise InvalidRequestError("Archive is damaged")
    except (BadZipFile, NotImplementedError, RuntimeError, ValueError) as exc:
        raise InvalidRequestError("Invalid archive") from exc


def _check_content(data: bytes, suffix: str) -> None:
    if not data:
        raise InvalidRequestError("File is empty")
    if suffix == ".pdf" and (
        not data.startswith(b"%PDF-") or b"%%EOF" not in data[-4096:]
    ):
        raise InvalidRequestError("Invalid PDF")
    if suffix in {".zip", ".docx", ".xlsx"}:
        _check_archive(data, suffix)
    if suffix in {".csv", ".txt"}:
        try:
            valid = "\x00" not in data.decode("utf-8-sig")
        except UnicodeError:
            valid = False
        if not valid:
            raise InvalidRequestError("Text files must be valid UTF-8")


def scan_upload(upload: UploadedFile, store: FileStore, scanner: Path | None) -> None:
    """Check content and require a clean result from the site's configured scanner."""
    suffix = store.check(upload)
    _check_content(upload.data, suffix)
    if scanner is None or not scanner.is_absolute():
        raise ServiceUnavailableError("Document scanning is unavailable")
    with TemporaryDirectory(prefix="oxl-api-scan-") as directory:
        staged = Path(directory) / f"upload{suffix}"
        staged.write_bytes(upload.data)
        try:
            result = subprocess.run(  # noqa: S603  # nosec B603
                [str(scanner), str(staged)],
                check=False,
                capture_output=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ServiceUnavailableError("Document scanning is unavailable") from exc
    if result.returncode == 1:
        raise InvalidRequestError("File failed the security scan")
    if result.returncode != 0:
        raise ServiceUnavailableError("Document scanning is unavailable")
