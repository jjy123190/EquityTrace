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

from engine import Case, Edge, UNIT, paths, reference, solve
from server import PROTOCOL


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


def run_public_chain(row: dict) -> dict | None:
    """Run the two reported BHE-to-Cove Point chains through EquityTrace."""

    if row["id"] not in {"C22", "C23"}:
        return None

    first = Decimal(row["first"])
    second = Decimal(row["second"])
    if first != first.to_integral_value() or second != second.to_integral_value():
        raise ValueError(f"{row['id']} contains a non-integer percentage")

    case = Case(
        key=f"public-{row['id']}",
        edges=[
            Edge("Berkshire", "BHE", int(first), 1, 0),
            Edge("BHE", "Cove Point", int(second), 1, 1),
        ],
        outcome=[1, 1],
        counts=[(5, 5)] * 4,
        threshold=25,
        start="Berkshire",
        target="Cove Point",
    )
    candidate_paths = paths(case)
    true_value = reference(case)
    full_budget = sum(case.edges[index].cost for route, _ in candidate_paths for index in route)
    result = solve(
        case,
        candidate_paths,
        "gain",
        full_budget,
        PROTOCOL["prior"],
        PROTOCOL["strength"],
    )
    calculated_percent = Decimal(true_value * 100) / Decimal(UNIT)
    expected_verdict = "yes" if calculated_percent >= case.threshold else "no"

    return {
        "id": row["id"],
        "path": "Berkshire → BHE → Cove Point",
        "engine_percent": str(calculated_percent),
        "recorded_percent": str(Decimal(row["derived_percent"])),
        "threshold_percent": case.threshold,
        "verdict": result["verdict"],
        "expected_verdict": expected_verdict,
        "matched": calculated_percent == Decimal(row["derived_percent"])
        and result["verdict"] == expected_verdict,
    }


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
    model_checks = []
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
            model_check = run_public_chain(row)
            if model_check is not None:
                model_checks.append(model_check)
                item["engine_case"] = model_check
                if not model_check["matched"]:
                    row_errors.append("public ownership-chain model mismatch")
            rows.append(item)
            if row_errors:
                invalid_rows.append({"id": row_id, "errors": row_errors})

    result = {
        "scope": "arithmetic and provenance fields in data/disclosures.csv",
        "rows": len(rows),
        "matched_rows": len(rows) - len(invalid_rows),
        "model_cases": len(model_checks),
        "matched_model_cases": sum(item["matched"] for item in model_checks),
        "model_checks": model_checks,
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
