"""Normalize pasted / uploaded Indian mobile numbers for bulk template sends."""

from __future__ import annotations

import csv
import io
import re
from typing import Iterable


def normalize_indian_mobile(raw: str) -> str | None:
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("91") and len(digits) >= 12:
        digits = digits[-10:]
    elif digits.startswith("0") and len(digits) == 11:
        digits = digits[1:]
    elif len(digits) > 10 and digits.endswith(digits[-10:]) and len(digits) == 12 and digits.startswith("91"):
        digits = digits[-10:]
    if len(digits) == 10 and digits[0] in "6789":
        return digits
    return None


def split_number_tokens(text: str) -> list[str]:
    if not text:
        return []
    tokens: list[str] = []
    for chunk in re.split(r"[\n\r,;|\t]+", text):
        chunk = chunk.strip()
        if not chunk:
            continue
        if normalize_indian_mobile(chunk):
            tokens.append(chunk)
            continue
        parts = [part for part in chunk.split() if part.strip()]
        index = 0
        while index < len(parts):
            if normalize_indian_mobile(parts[index]):
                tokens.append(parts[index])
                index += 1
                continue
            combined = parts[index]
            cursor = index + 1
            matched = False
            while cursor < len(parts) and len(re.sub(r"\D", "", combined)) < 13:
                combined = f"{combined} {parts[cursor]}"
                if normalize_indian_mobile(combined):
                    tokens.append(combined)
                    matched = True
                    index = cursor + 1
                    break
                cursor += 1
            if not matched:
                tokens.append(parts[index])
                index += 1
    return tokens


def validate_numbers(text: str) -> dict:
    tokens = split_number_tokens(text)
    valid: list[str] = []
    seen: set[str] = set()
    duplicates = 0
    invalid = 0
    for token in tokens:
        normalized = normalize_indian_mobile(token)
        if not normalized:
            if re.sub(r"\D", "", token):
                invalid += 1
            continue
        if normalized in seen:
            duplicates += 1
            continue
        seen.add(normalized)
        valid.append(normalized)
    return {
        "total_input": len(tokens),
        "valid": valid,
        "valid_count": len(valid),
        "duplicate_removed": duplicates,
        "invalid_removed": invalid,
        "display": [f"+91{n}" for n in valid],
        "send_as": [f"91{n}" for n in valid],
    }


def numbers_from_upload(filename: str, content: bytes) -> str:
    name = (filename or "").lower()
    if name.endswith(".xlsx"):
        return _xlsx_text(content)
    text = content.decode("utf-8-sig", errors="replace")
    if name.endswith(".csv"):
        rows = csv.reader(io.StringIO(text))
        cells: list[str] = []
        for row in rows:
            cells.extend(str(cell) for cell in row)
        return "\n".join(cells)
    return text


def _xlsx_text(content: bytes) -> str:
    from openpyxl import load_workbook

    workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    values: list[str] = []
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows(values_only=True):
            for cell in row:
                if cell is None:
                    continue
                values.append(str(cell))
    workbook.close()
    return "\n".join(values)


def phones_e164(numbers: Iterable[str]) -> list[str]:
    return [f"91{n}" for n in numbers]
