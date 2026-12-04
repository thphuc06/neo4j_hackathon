"""Text fixture to ``ParsedDocument`` (SPEC 6.3, 7.2, 7.5).

The layout of every document type comes from ``shipset.labels.LAYOUTS`` (its docstring
defines the text layout); no label is written here. Raw values are kept exactly as written
apart from surrounding whitespace; normalisation is ``shipset.normalize``'s job.
"""

from __future__ import annotations

import re
import warnings
from pathlib import Path

from shipset import labels
from shipset import models as m
from shipset.models import ParsedDocument, ParsedLine

_LABEL_SEPARATOR = ": "
_CELL_SEPARATOR = "|"
_INT_COLUMNS = ("no", "cartons")
_INT_RE = re.compile(r"\d+|\d{1,3}(?:,\d{3})+")


class ParseError(ValueError):
    """A fixture text cannot be read as its document type."""


class ParseWarning(UserWarning):
    """A fixture text has a line the parser does not understand."""


def parse_with_warnings(text: str, shipment_ref: str) -> tuple[ParsedDocument, list[str]]:
    """Parse one document's text; return it with the list of warnings (SPEC 6.3, 7.5)."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    title_index = next((i for i, line in enumerate(lines) if line.strip()), None)
    if title_index is None:
        raise ParseError(f"{shipment_ref}: empty document, no title line")
    title = lines[title_index].strip()
    doc_type = labels.TYPE_BY_TITLE.get(title)
    if doc_type is None:
        raise ParseError(f"{shipment_ref} line {title_index + 1}: unknown document title {title!r}")
    where = f"{shipment_ref}/{doc_type}"
    layout = labels.LAYOUTS[doc_type]
    by_label = {entry.label: entry for entry in labels.labelled_lines(doc_type)}

    found: dict[str, str] = {}
    rows: list[ParsedLine] = []
    problems: list[str] = []
    table_seen = False
    in_table = False
    for index in range(title_index + 1, len(lines)):
        number = index + 1
        line = lines[index].strip()
        if not line:
            in_table = False
            continue
        if in_table and _CELL_SEPARATOR in line:
            rows.append(_parse_row(layout.table, line, f"{where} line {number}"))
            continue
        in_table = False
        if layout.table is not None and not table_seen and _cells(line) == layout.table.headers:
            table_seen = in_table = True
            continue
        label, sep, value = line.partition(_LABEL_SEPARATOR)
        entry = by_label.get(label.strip()) if sep else None
        if entry is None:
            problems.append(f"{where} line {number}: unknown label in {line!r}")
            continue
        for field, part in zip(
            entry.fields, _split(entry, value.strip(), f"{where} line {number}")
        ):
            if field in found:
                raise ParseError(f"{where} line {number}: field {field!r} is stated twice")
            found[field] = part

    if layout.table is not None and not table_seen:
        raise ParseError(f"{where}: line table header {' | '.join(layout.table.headers)!r} missing")
    fields: dict[str, str] = {}
    for field in labels.fields_of(doc_type):
        if field not in found:
            raise ParseError(f"{where}: missing required field {field!r}")
        fields[field] = found[field]

    document = ParsedDocument(
        shipment_ref=shipment_ref,
        type=doc_type,
        role=m.DOCUMENT_ROLE_BY_TYPE[doc_type],
        title=title,
        fields=fields,
        lines=tuple(rows),
    )
    return document, problems


def parse_document(text: str, shipment_ref: str) -> ParsedDocument:
    """Parse one document's text, emitting each warning as a ``ParseWarning``."""
    document, problems = parse_with_warnings(text, shipment_ref)
    for problem in problems:
        warnings.warn(problem, ParseWarning, stacklevel=2)
    return document


def parse_file(path: Path) -> ParsedDocument:
    """Parse ``<ref>/<type>.txt``; the folder is the shipment ref, the stem must match the type."""
    path = Path(path)
    document = parse_document(path.read_text(encoding="utf-8-sig"), path.parent.name)
    if path.stem != document.type:
        raise ParseError(f"{path}: file name says {path.stem!r}, title says {document.type!r}")
    return document


def parse_shipment(directory: Path) -> list[ParsedDocument]:
    """Parse every ``<type>.txt`` of one shipment folder, in the order of SPEC 6.2."""
    directory = Path(directory)
    if not directory.is_dir():
        raise FileNotFoundError(f"shipment folder not found: {directory}")
    paths = (directory / f"{doc_type}.txt" for doc_type in m.DOCUMENT_TYPES)
    return [parse_file(path) for path in paths if path.is_file()]


def _cells(line: str) -> tuple[str, ...]:
    return tuple(cell.strip() for cell in line.split(_CELL_SEPARATOR))


def _split(entry: labels.FieldLabel, value: str, where: str) -> list[str]:
    """Values of one labelled line: one per field of ``entry``."""
    if not entry.fields:
        return []
    parts = [value] if len(entry.fields) == 1 else value.split(entry.separator)
    parts = [part.strip() for part in parts]
    if len(parts) != len(entry.fields) or not all(parts):
        raise ParseError(
            f"{where}: {entry.label!r} needs {len(entry.fields)} value(s) "
            f"joined by {entry.separator!r}, got {value!r}"
        )
    return parts


def _parse_row(table: labels.LineTable, line: str, where: str) -> ParsedLine:
    """One table row as a ``ParsedLine``; ``no`` and ``cartons`` become ints."""
    cells = _cells(line)
    if len(cells) != len(table.columns):
        raise ParseError(
            f"{where}: table row has {len(cells)} cells, expected {len(table.columns)}"
        )
    values: dict[str, object] = {}
    for column, cell in zip(table.columns, cells):
        if column in _INT_COLUMNS:
            if not _INT_RE.fullmatch(cell):
                raise ParseError(f"{where}: column {column!r} is not a whole number: {cell!r}")
            values[column] = int(cell.replace(",", ""))
        else:
            values[column] = cell
    return ParsedLine(**values)
