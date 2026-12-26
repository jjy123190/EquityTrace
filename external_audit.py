"""Audit the arithmetic and provenance fields in the public disclosure sample."""

from __future__ import annotations

import csv
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent
INPUT = ROOT / "data" / "disclosures.csv"
OUTPUT = ROOT / "results" / "external_audit.json"
PAGE_PATTERN = re.compile(r"^\d+(?:/\d+)?$")


def atomic_write_json(path: Path, payload: dict) -> None:
    """Write a JSON result without leaving a partial output file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        "w", encoding="utf-8", newline="", dir=path.parent, delete=False
    ) as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        temporary = Path(stream.name)
    temporary.replace(path)


def audit_disclosures() -> dict:
    required = {
        "id",
        "as_of",
        "holding",
        "first",
        "second",
        "derived_percent",
        "pdf_pages",
        "url",
        "notes",
    }
    rows = []
    invalid_rows = []

    with INPUT.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if set(reader.fieldnames or []) != required:
            raise ValueError(f"unexpected disclosure columns: {reader.fieldnames}")

        for row in reader:
            row_id = row["id"]
            row_errors = []
            try:
                date.fromisoformat(row["as_of"])
            except ValueError:
                row_errors.append("invalid as_of date")

            try:
                first = Decimal(row["first"])
                second = Decimal(row["second"])
                derived = Decimal(row["derived_percent"])
                expected = first * second / Decimal("100")
                error = abs(expected - derived)
            except Exception as exc:  # pragma: no cover - input validation branch
                row_errors.append(f"invalid numeric field: {exc}")
                error = None

            parsed_url = urlparse(row["url"])
            if parsed_url.scheme != "https" or not parsed_url.netloc:
                row_errors.append("URL is not an HTTPS URL")
            source_host = (parsed_url.hostname or "").lower()
            if source_host != "berkshirehathaway.com" and not source_host.endswith(
                ".berkshirehathaway.com"
            ):
                row_errors.append("unexpected source host")
            if not PAGE_PATTERN.fullmatch(row["pdf_pages"]):
                row_errors.append("invalid PDF page reference")
            if not row["notes"].strip():
                row_errors.append("missing calculation note")
            if error is not None and error != 0:
                row_errors.append(f"arithmetic mismatch: {error}")

            item = {"id": row_id, "arithmetic_error": str(error or Decimal("0"))}
            rows.append(item)
            if row_errors:
                invalid_rows.append({"id": row_id, "errors": row_errors})

    result = {
        "scope": "arithmetic and provenance fields in data/disclosures.csv",
        "rows": len(rows),
        "matched_rows": len(rows) - len(invalid_rows),
        "max_absolute_error": str(
            max((Decimal(item["arithmetic_error"]) for item in rows), default=Decimal("0"))
        ),
        "invalid_rows": invalid_rows,
        "records": rows,
    }
    atomic_write_json(OUTPUT, result)
    return result


if __name__ == "__main__":
    summary = audit_disclosures()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
