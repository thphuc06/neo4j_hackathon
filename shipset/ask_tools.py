"""Template catalogue: eleven named read-only tools over the graph (SPEC 7.10.1, FR-18).

No model, no key, no network. Each tool is a module-level ``Tool``: name, a one-line description
written for a model router, a JSON schema, the Cypher constant it runs, a fixed answer template
and a function that maps rows to ``node_keys`` and ``path_keys``. ``run_tool`` validates the
arguments against the schema enums and the graph first, then returns Ask JSON (SPEC 7.10) with
``route: "template"`` and an answer built from the fixed templates below.

``node_keys`` and ``path_keys`` only ever hold ``Shipment``, ``Document`` and ``Value`` keys, so
the page can highlight every one of them on the shipment view
(``shipment_view(..., history=True)``).

``readiness``, ``reissue_list`` and ``what_if`` delegate to ``shipset.insights`` (imported inside
those functions). Their rows come from the check statements of ``shipset.checks`` or, for
``what_if``, from the real change flow run in a transaction that is always rolled back, so their
``cypher`` is empty. The other eight tools run exactly the statement in their ``cypher`` field
through ``GraphStore.read``; the same statements, with literals, are in ``docs/queries.cypher``.
"""

from __future__ import annotations

import copy
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable

from shipset import lineage
from shipset import models as m
from shipset.checks import DOCUMENT_NAMES, FIELD_NAMES
from shipset.store import GraphStore

# --- Cypher ----------------------------------------------------------------------------------
# Statements the eight Cypher tools run. Parameters only, no string building (CLAUDE.md).

SHIPMENT_OVERVIEW = """
MATCH (:Shipment {key: $ref})-[:HAS_DOC]->(d:Document)
OPTIONAL MATCH (d)-[:STATES]->(v:Value {current: true})
WITH d, count(v) AS values
OPTIONAL MATCH (f:Finding {status: 'open'})-[:ABOUT]->(:Value)<-[:STATES]-(d)
RETURN d.key AS document_key, d.type AS document, d.title AS title, d.role AS role,
       d.version AS version, values, count(f) AS open_findings
ORDER BY document_key
"""

OPEN_FINDINGS = """
MATCH (f:Finding {status: 'open'})-[:ABOUT]->(v:Value)<-[:STATES]-(d:Document)
WHERE f.key STARTS WITH $ref + '/' AND ($check = 'any' OR f.check = $check)
OPTIONAL MATCH (f)-[:EVIDENCE]->(e:Value)
WITH f, v, d, collect(e.key) AS evidence
RETURN f.key AS finding_key, f.check AS check, f.severity AS severity, d.type AS document,
       v.field AS field, v.raw AS says, f.expected AS expected, f.message AS message,
       v.key AS about, evidence
ORDER BY check, finding_key
"""

EXPLAIN_FINDING = """
MATCH (f:Finding {key: $finding_key})-[:ABOUT]->(v:Value)<-[:STATES]-(d:Document)
OPTIONAL MATCH (f)-[:EVIDENCE]->(e:Value)<-[:STATES]-(ed:Document)
WITH f, v, d, collect({key: e.key, document: ed.type, field: e.field, raw: e.raw}) AS evidence
OPTIONAL MATCH p = (v)-[:DERIVED_FROM*1..5]->(s:Value)
WHERE NOT (s)-[:DERIVED_FROM]->()
OPTIONAL MATCH (sd:Document)-[:STATES]->(s)
OPTIONAL MATCH (c:Change)-[:INTRODUCED]->(x:Value)-[:SUPERSEDES]->(s)
RETURN f.key AS finding_key, f.check AS check, f.severity AS severity, f.status AS status,
       f.message AS message, f.expected AS expected, d.type AS document, v.field AS field,
       v.key AS about, v.raw AS says, evidence,
       [n IN nodes(p) | n.key] AS chain, s.key AS source, sd.type AS source_document,
       s.raw AS source_raw, x.key AS superseded_by, x.raw AS superseded_by_raw,
       c.key AS change, c.at AS at, c.actor AS actor, c.summary AS summary
"""

TRACE_VALUE = """
MATCH (:Shipment {key: $ref})-[:HAS_DOC]->(:Document {type: $document_type})
      -[:STATES]->(v:Value {field: $field, current: true})
MATCH p = (v)-[:DERIVED_FROM*0..5]->(s:Value)
WHERE NOT (s)-[:DERIVED_FROM]->()
UNWIND range(0, length(p)) AS step
WITH step, nodes(p)[step] AS n
MATCH (d:Document)-[:STATES]->(n)
OPTIONAL MATCH (n)<-[:SUPERSEDES*0..5]-(latest:Value {current: true})
RETURN step, n.key AS key, d.type AS document, n.field AS field, n.raw AS raw, n.rev AS rev,
       n.current AS current, latest.key AS latest_key, latest.raw AS latest_raw
ORDER BY step
"""

COPIES_OF = """
MATCH (:Shipment {key: $ref})-[:HAS_DOC]->(:Document {type: $document_type})
      -[:STATES]->(src:Value {field: $field})
MATCH (head:Value {current: true})-[:SUPERSEDES*0..5]->(src)
MATCH p = (c:Value {current: true})-[:DERIVED_FROM*1..3]->(src)
MATCH (d:Document)-[:STATES]->(c)
RETURN d.type AS document, c.key AS key, c.raw AS raw, c.norm = head.norm AS up_to_date,
       src.key AS source, head.key AS latest, head.raw AS latest_raw, length(p) AS hops,
       [n IN nodes(p) | n.key] AS path
ORDER BY document, key
"""

COMPARE_FIELD = """
MATCH (:Shipment {key: $ref})-[:HAS_DOC]->(d:Document)
      -[:STATES]->(v:Value {current: true, field: $field})
RETURN d.type AS document, d.role AS role, v.key AS key, v.raw AS raw, v.norm AS norm
ORDER BY document
"""

VALUE_HISTORY = """
MATCH (:Shipment {key: $ref})-[:HAS_DOC]->(:Document {type: $document_type})
      -[:STATES]->(v:Value {field: $field})
OPTIONAL MATCH (c:Change)-[:INTRODUCED]->(v)
RETURN v.key AS key, v.rev AS rev, v.raw AS raw, v.current AS current, c.key AS change,
       c.at AS at, c.actor AS actor, c.summary AS summary
ORDER BY rev
"""

COMPARE_SHIPMENTS = """
MATCH (:Shipment {key: $ref_a})-[:HAS_DOC]->(:Document {type: $document_type})
      -[:STATES]->(va:Value {current: true})
MATCH (:Shipment {key: $ref_b})-[:HAS_DOC]->(:Document {type: $document_type})
      -[:STATES]->(vb:Value {current: true, field: va.field})
WHERE va.norm <> vb.norm
RETURN va.field AS field, va.raw AS a, vb.raw AS b, va.key AS a_key, vb.key AS b_key
ORDER BY field
"""

# Statements used only to check arguments and to build suggestions (not tools).

READ_REFS = "MATCH (s:Shipment) RETURN s.key AS ref ORDER BY ref"

FIELD_ON_DOCUMENT = (
    "MATCH (:Shipment {key: $ref})-[:HAS_DOC]->(:Document {type: $document_type})"
    "-[:STATES]->(v:Value {field: $field}) RETURN count(v) AS n"
)

FIELD_ON_SHIPMENT = (
    "MATCH (:Shipment {key: $ref})-[:HAS_DOC]->(:Document)-[:STATES]->(v:Value {field: $field}) "
    "RETURN count(v) AS n"
)

FINDING_EXISTS = "MATCH (f:Finding {key: $finding_key}) RETURN f.key AS key"

#: Of the given keys, those that exist as values (a preview's own new values do not).
EXISTING_VALUES = "MATCH (v:Value) WHERE v.key IN $keys RETURN v.key AS key"

CURRENT_VALUE_KEY = (
    "MATCH (:Shipment {key: $ref})-[:HAS_DOC]->(:Document {type: $document_type})"
    "-[:STATES]->(v:Value {field: $field, current: true}) RETURN v.key AS key"
)

SHIPMENT_FINDINGS = (
    "MATCH (f:Finding)-[:ABOUT]->(v:Value)<-[:STATES]-(d:Document) "
    "WHERE f.key STARTS WITH $ref + '/' "
    "RETURN f.key AS finding_key, f.check AS check, f.status AS status, d.type AS document, "
    "v.field AS field ORDER BY finding_key"
)

SHIPMENT_CHANGES = (
    "MATCH (:Shipment {key: $ref})-[:HAS_DOC]->(d:Document {role: 'source'})"
    "-[:STATES]->(v:Value)<-[:INTRODUCED]-(c:Change) "
    "RETURN c.key AS change, d.type AS document, v.field AS field "
    "ORDER BY change DESC, field"
)

BOOKING_VESSELS = (
    "MATCH (s:Shipment)-[:HAS_DOC]->(:Document {type: 'booking_confirmation'})"
    "-[:STATES]->(v:Value {field: 'vessel', current: true}) "
    "RETURN s.key AS ref, v.raw AS raw, v.norm AS norm ORDER BY ref"
)

# --- Templates -------------------------------------------------------------------------------
# Every user-facing sentence is one of these, filled with ``.format``. A pair holds the singular
# and the plural template; ``_pair`` chooses one.

ERROR_ARGUMENTS = "The {tool} tool needs exactly these arguments: {names}."
ERROR_NOT_TEXT = "The argument {name} must be text."
ERROR_REF = "There is no shipment {value}. Known shipments: {known}."
ERROR_DOCUMENT_TYPE = "{value} is not a document type. Use one of: {known}."
ERROR_FIELD = "{value} is not a field name. Use one of: {known}."
ERROR_CHECK = "{value} is not a check. Use one of: {known}."
ERROR_FIELD_ON_DOCUMENT = "The {document} of {ref} has no {field}."
ERROR_FIELD_ON_SHIPMENT = "No document of {ref} states a {field}."
ERROR_FINDING = "There is no finding {value}."
ERROR_SAME_SHIPMENT = "Choose two different shipments to compare."
ERROR_NEW_VALUE = "The new value must be one line of text."
ERROR_NO_SOURCE = "The {document} {field} is not copied from a source document."

OVERVIEW = (
    "{ref} has {documents} ({sources} source, {issued} issued) with {values} current values "
    "and {open}."
)
OVERVIEW_NONE = "{ref} has no documents."
DOCUMENTS = ("{count} document", "{count} documents")
OPEN_COUNT = ("{count} open finding", "{count} open findings")
OPEN_NONE = "no open findings"

FINDINGS_ANY = "{ref} has {open}."
FINDINGS_ONE_CHECK = "{ref} has {open} of kind {check} ({name})."
FINDINGS_MORE = "And {count} more."
FINDINGS_NONE = "{ref} has no open findings."
FINDINGS_NONE_CHECK = "{ref} has no open findings of kind {check} ({name})."
FINDINGS_SHOWN = 5

EXPLAIN_RESOLVED = "This finding is now resolved. When it was raised: "
EXPLAIN_PATH = "The value is copied along {hops}: {chain}, and the source is the {source_document}."
EXPLAIN_PATH_STEPS = ("{count} step", "{count} steps")
EXPLAIN_CHANGE = "The {source_document} was changed by {change} on {at} by {actor}: {summary}."
EXPLAIN_NONE = "Finding {finding_key} has no recorded value."

TRACE = "The {field} of the {document} of {ref} says {raw}."
TRACE_SOURCE = "It is a source value: nothing upstream, the {document} is the authority."
TRACE_PATH = (
    "Upstream it passes through {chain}, so the authority is the {source_document} ({source_raw})."
)
TRACE_CHANGED = (
    "That source value has since been replaced: the {source_document} now says {latest}."
)
TRACE_NONE = "The {document} of {ref} has no current {field}."

COPIES = (
    "{count} document of {ref} copies the {field} of the {document}: {items}.",
    "{count} documents of {ref} copy the {field} of the {document}: {items}.",
)
COPIES_STALE_ALL = "All of them still carry an older value; the {document} now says {latest}."
COPIES_STALE = (
    "{count} of them still carries an older value ({items}); the {document} now says {latest}.",
    "{count} of them still carry an older value ({items}); the {document} now says {latest}.",
)
COPIES_NONE = "No document of {ref} copies the {field} of the {document}."

COMPARE_AGREE = "All {count} documents of {ref} agree on the {field}: {raw}."
COMPARE_DISAGREE = (
    "The documents of {ref} do not agree on the {field}: {minority}, while the others say {raw}."
)
COMPARE_DISAGREE_SOURCE = (
    "The documents of {ref} do not agree on the {field}: {minority}, "
    "but the {document}, the source, says {raw}."
)
COMPARE_SAYS = "{document} says {raw}"
COMPARE_ONE = "Only the {document} of {ref} states a {field}: {raw}."

HISTORY_SAME = "The {field} of the {document} of {ref} has not changed: it says {raw}."
HISTORY = "The {field} of the {document} of {ref} has {count} revisions and now says {raw}."
HISTORY_REVISION = "Revision {rev} ({raw}) came from {change} on {at} by {actor}: {summary}."

DIFFERENCES = "{a} and {b} differ in {count} fields of the {document}: {items}."
DIFFERENCES_ONE = "{a} and {b} differ in 1 field of the {document}: {items}."
DIFFERENCES_NONE = "{a} and {b} state the same values in the {document}."

READINESS_ONE = "{ref}: {sentence}"
READINESS_ALL = "{count} shipments: {ready} ready, {review} to review, {blocked} not ready{names}."
READINESS_BLOCKED_NAMES = " ({names})"

REISSUE = "{ref}: {documents} to re-issue, {items} to change or check."
REISSUE_NONE = "Nothing has to be re-issued for {ref}."
ITEMS = ("{count} item", "{count} items")

WHAT_IF_VIA = (
    "The {document} {field} is copied from the {source_document} {source_field}, "
    "so the change is previewed there."
)
WHAT_IF_STALE = (
    "If the {source_document} {source_field} of {ref} became {new_raw}, {count} would go stale: "
    "{items}."
)
WHAT_IF_OTHER = "It would also raise {count} other findings: {items}."
WHAT_IF_SAVED = "Nothing was saved."
WHAT_IF_NOOP = (
    "The {source_document} {source_field} of {ref} already says {new_raw}, so nothing would change."
)
WHAT_IF_NONE = (
    "If the {source_document} {source_field} of {ref} became {new_raw}, "
    "no other document would go stale."
)
WHAT_IF_MORE = "and {count} more"
VALUES = ("{count} value", "{count} values")

ITEM_DOCUMENT_FIELD = "{document} {field}"
ITEM_RAW = "{document} ({raw})"
LIST_TAIL = "{head} and {last}"

#: Natural lower-case document names for questions and sentences.
DOCUMENT_PHRASES: dict[str, str] = {t: DOCUMENT_NAMES[t].lower() for t in m.DOCUMENT_TYPES}
DOCUMENT_PHRASES[m.DOC_DRAFT_BL] = "draft B/L"

_DOC_ORDER: dict[str, int] = {t: i for i, t in enumerate(m.DOCUMENT_TYPES)}
_FIELD_ORDER: dict[str, int] = {f: i for i, f in enumerate(m.CANONICAL_FIELDS)}

CHECK_ANY = "any"
READINESS_ALL_REF = "all"

# --- Result and tool types -------------------------------------------------------------------


@dataclass
class _Result:
    """What one tool run produced, before it is wrapped as Ask JSON."""

    status: str  # "answered" | "no_rows" | "error"
    text: str
    rows: list = field(default_factory=list)
    node_keys: list = field(default_factory=list)
    path_keys: list = field(default_factory=list)
    cypher: str = ""
    params: dict = field(default_factory=dict)
    preview: bool = False
    ref: str | None = None


@dataclass(frozen=True)
class Tool:
    """One template tool (SPEC 7.10.1).

    ``input_schema`` lists every property as plain ``{"type": "string"}``; ``tool_definitions``
    adds the enums read from the store. ``cypher`` is the statement the tool runs ('' when the
    tool delegates to ``shipset.insights``). ``answer_template`` is the sentence the answered
    result is built from. ``run`` maps rows to ``node_keys`` and ``path_keys`` and fills the
    template; ``check`` validates the arguments against the graph and returns a sentence or None.
    """

    name: str
    description: str
    input_schema: dict
    cypher: str
    answer_template: str
    run: Callable[[GraphStore, dict], _Result]
    check: Callable[[GraphStore, dict], str | None]


# --- Small helpers ---------------------------------------------------------------------------


def _pair(pair: tuple[str, str], count: int, **fill: Any) -> str:
    """The singular or the plural template of ``pair``, filled with ``count`` and ``fill``."""
    return pair[0 if count == 1 else 1].format(count=count, **fill)


def _join(items: list[str]) -> str:
    """``a``, ``a and b``, ``a, b and c``."""
    if len(items) < 2:
        return "".join(items)
    return LIST_TAIL.format(head=", ".join(items[:-1]), last=items[-1])


def _unique(keys: Any) -> list[str]:
    """The non-empty keys in first-seen order, each once."""
    return list(dict.fromkeys(k for k in keys if k))


def _doc_of(key: str) -> str:
    """The document type inside a value or line key (``SHP-001/draft_bl/seal_no@1``)."""
    return key.split("/")[1]


def _name(doc_type: str) -> str:
    return DOCUMENT_NAMES.get(doc_type, doc_type)


def _phrase(doc_type: str) -> str:
    return DOCUMENT_PHRASES.get(doc_type, doc_type)


def _field(name: str) -> str:
    return FIELD_NAMES.get(name, name)


def _doc_sort(row: dict, key: str = "document") -> tuple[int, str]:
    return (_DOC_ORDER.get(row[key], len(_DOC_ORDER)), row.get("key") or "")


def _refs(store: GraphStore) -> list[str]:
    """The shipment refs in the store, sorted."""
    return [row["ref"] for row in store.read(READ_REFS)]


def _about_key(finding_key: str) -> str:
    """``SHP-001/C1/draft_bl/seal_no@1`` -> ``SHP-001/draft_bl/seal_no@1`` (SPEC 7.3)."""
    ref, _, rest = finding_key.split("/", 2)
    return f"{ref}/{rest}"


def _items_text(items: list[str], limit: int = 8) -> str:
    """Join items as a sentence fragment, ``and N more`` after ``limit``."""
    if len(items) > limit:
        items = items[:limit] + [WHAT_IF_MORE.format(count=len(items) - limit)]
    return _join(items)


def _result(
    rows: list[dict],
    text: str,
    node_keys: Any,
    path_keys: Any,
    tool: Tool,
    params: dict,
    **extra: Any,
) -> _Result:
    status = "answered" if rows else "no_rows"
    return _Result(
        status=status,
        text=text,
        rows=rows,
        node_keys=_unique(node_keys),
        path_keys=_unique(path_keys),
        cypher=tool.cypher.strip(),
        params=params,
        **extra,
    )


def _tool(name: str) -> Tool:
    """The tool called ``name`` (``KeyError`` when there is none)."""
    return _BY_NAME[name]


# --- Tools that run one Cypher statement -----------------------------------------------------


def _run_shipment_overview(store: GraphStore, args: dict) -> _Result:
    tool, ref = _tool("shipment_overview"), args["ref"]
    params = {"ref": ref}
    rows = store.read(tool.cypher, params)
    rows.sort(key=lambda r: _DOC_ORDER.get(r["document"], len(_DOC_ORDER)))
    if not rows:
        return _result(rows, OVERVIEW_NONE.format(ref=ref), [], [], tool, params)
    sources = sum(1 for r in rows if r["role"] == m.ROLE_SOURCE)
    open_count = sum(r["open_findings"] for r in rows)
    text = tool.answer_template.format(
        ref=ref,
        documents=_pair(DOCUMENTS, len(rows)),
        sources=sources,
        issued=len(rows) - sources,
        values=sum(r["values"] for r in rows),
        open=_pair(OPEN_COUNT, open_count) if open_count else OPEN_NONE,
    )
    return _result(rows, text, [r["document_key"] for r in rows], [], tool, params)


def _run_open_findings(store: GraphStore, args: dict) -> _Result:
    tool, ref, check = _tool("open_findings"), args["ref"], args["check"]
    params = {"ref": ref, "check": check}
    rows = store.read(tool.cypher, params)
    rows.sort(
        key=lambda r: (
            r["check"],
            _DOC_ORDER.get(r["document"], len(_DOC_ORDER)),
            _FIELD_ORDER.get(r["field"], len(_FIELD_ORDER)),
            r["finding_key"],
        )
    )
    if not rows:
        none = (
            FINDINGS_NONE.format(ref=ref)
            if check == CHECK_ANY
            else FINDINGS_NONE_CHECK.format(ref=ref, check=check, name=m.CHECK_NAMES[check])
        )
        return _result(rows, none, [], [], tool, params)
    open_text = _pair(OPEN_COUNT, len(rows))
    head = (
        FINDINGS_ANY.format(ref=ref, open=open_text)
        if check == CHECK_ANY
        else FINDINGS_ONE_CHECK.format(
            ref=ref, open=open_text, check=check, name=m.CHECK_NAMES[check]
        )
    )
    parts = [head] + [r["message"] for r in rows[:FINDINGS_SHOWN]]
    if len(rows) > FINDINGS_SHOWN:
        parts.append(FINDINGS_MORE.format(count=len(rows) - FINDINGS_SHOWN))
    node_keys = [k for r in rows for k in [r["about"], *r["evidence"]]]
    return _result(rows, " ".join(parts), node_keys, [], tool, params)


def _run_explain_finding(store: GraphStore, args: dict) -> _Result:
    tool, key = _tool("explain_finding"), args["finding_key"]
    params = {"finding_key": key}
    rows = store.read(tool.cypher, params)
    ref = key.split("/", 1)[0]
    if not rows:
        return _result(rows, EXPLAIN_NONE.format(finding_key=key), [], [], tool, params, ref=ref)
    row = rows[0]
    row["evidence"] = [e for e in row["evidence"] if e.get("key")]
    row["chain"] = row["chain"] or []
    rows = [row]
    parts = [("" if row["status"] == m.FINDING_OPEN else EXPLAIN_RESOLVED) + row["message"]]
    if row["chain"] and row["source"]:
        steps = len(row["chain"]) - 1
        chain = ", then ".join(_name(_doc_of(k)) for k in row["chain"])
        parts.append(
            EXPLAIN_PATH.format(
                hops=_pair(EXPLAIN_PATH_STEPS, steps),
                chain=chain,
                source_document=_name(row["source_document"]),
            )
        )
    if row["check"] == m.CHECK_C1 and row["change"]:
        parts.append(
            EXPLAIN_CHANGE.format(
                source_document=_name(row["source_document"]),
                change=row["change"],
                at=row["at"],
                actor=row["actor"],
                summary=row["summary"],
            )
        )
    node_keys = [row["about"], *[e["key"] for e in row["evidence"]], *row["chain"]]
    node_keys.append(row["superseded_by"])
    path_keys = [*row["chain"], row["superseded_by"], *[e["key"] for e in row["evidence"]]]
    if not row["chain"]:
        path_keys = [row["about"], *[e["key"] for e in row["evidence"]]]
    return _result(rows, " ".join(parts), node_keys, path_keys, tool, params, ref=ref)


def _run_trace_value(store: GraphStore, args: dict) -> _Result:
    tool = _tool("trace_value")
    params = {k: args[k] for k in ("ref", "document_type", "field")}
    rows = store.read(tool.cypher, params)
    doc, name = args["document_type"], _field(args["field"])
    if not rows:
        text = TRACE_NONE.format(document=_phrase(doc), ref=args["ref"], field=name)
        return _result(rows, text, [], [], tool, params)
    parts = [TRACE.format(field=name, document=_phrase(doc), ref=args["ref"], raw=rows[0]["raw"])]
    last = rows[-1]
    if len(rows) == 1:
        parts.append(TRACE_SOURCE.format(document=_name(doc)))
    else:
        parts.append(
            TRACE_PATH.format(
                chain=", then ".join(_name(r["document"]) for r in rows[1:]),
                source_document=_name(last["document"]),
                source_raw=last["raw"],
            )
        )
    if not last["current"] and last["latest_key"]:
        parts.append(
            TRACE_CHANGED.format(source_document=_name(last["document"]), latest=last["latest_raw"])
        )
    keys = [r["key"] for r in rows]
    node_keys = keys + [r["latest_key"] for r in rows]
    return _result(rows, " ".join(parts), node_keys, keys, tool, params)


def _run_copies_of(store: GraphStore, args: dict) -> _Result:
    tool = _tool("copies_of")
    params = {k: args[k] for k in ("ref", "document_type", "field")}
    rows = store.read(tool.cypher, params)
    rows.sort(key=_doc_sort)
    doc, name, ref = args["document_type"], _field(args["field"]), args["ref"]
    if not rows:
        text = COPIES_NONE.format(ref=ref, field=name, document=_phrase(doc))
        return _result(rows, text, [], [], tool, params)
    items = [ITEM_RAW.format(document=_name(r["document"]), raw=r["raw"]) for r in rows]
    parts = [
        _pair(COPIES, len(rows), ref=ref, field=name, document=_phrase(doc), items=_join(items))
    ]
    stale = [(r, i) for r, i in zip(rows, items) if not r["up_to_date"]]
    if stale and len(stale) == len(rows):
        parts.append(COPIES_STALE_ALL.format(document=_name(doc), latest=stale[0][0]["latest_raw"]))
    elif stale:
        parts.append(
            _pair(
                COPIES_STALE,
                len(stale),
                items=_join([i for _, i in stale]),
                document=_name(doc),
                latest=stale[0][0]["latest_raw"],
            )
        )
    path_keys = [k for r in rows for k in r["path"]] + [r["latest"] for r in rows if r["latest"]]
    node_keys = [r["key"] for r in rows] + [r["source"] for r in rows] + path_keys
    return _result(rows, " ".join(parts), node_keys, path_keys, tool, params)


def _run_compare_field(store: GraphStore, args: dict) -> _Result:
    tool, ref = _tool("compare_field"), args["ref"]
    params = {"ref": ref, "field": args["field"]}
    rows = store.read(tool.cypher, params)
    rows.sort(key=_doc_sort)
    name = _field(args["field"])
    if not rows:
        return _result(
            rows, ERROR_FIELD_ON_SHIPMENT.format(ref=ref, field=name), [], [], tool, params
        )
    # The reference is the source document's value when a source states the field (it is the
    # authority, so stale copies disagree with it); otherwise the most common value.
    reference = next((r for r in rows if r["role"] == m.ROLE_SOURCE), None)
    if reference is None:
        counts = Counter(r["norm"] for r in rows)
        top = max(counts.values())
        reference = next(r for r in rows if counts[r["norm"]] == top)
    for r in rows:
        r["agrees"] = r["norm"] == reference["norm"]
    odd = [r for r in rows if not r["agrees"]]
    if len(rows) == 1:
        text = COMPARE_ONE.format(
            document=_phrase(rows[0]["document"]), ref=ref, field=name, raw=rows[0]["raw"]
        )
    elif not odd:
        text = tool.answer_template.format(
            count=len(rows), ref=ref, field=name, raw=reference["raw"]
        )
    else:
        minority = _join(
            [COMPARE_SAYS.format(document=_name(r["document"]), raw=r["raw"]) for r in odd]
        )
        template = (
            COMPARE_DISAGREE_SOURCE if reference["role"] == m.ROLE_SOURCE else COMPARE_DISAGREE
        )
        text = template.format(
            ref=ref,
            field=name,
            minority=minority,
            document=_name(reference["document"]),
            raw=reference["raw"],
        )
    return _result(rows, text, [r["key"] for r in rows], [], tool, params)


def _run_value_history(store: GraphStore, args: dict) -> _Result:
    tool = _tool("value_history")
    params = {k: args[k] for k in ("ref", "document_type", "field")}
    rows = store.read(tool.cypher, params)
    rows.sort(key=lambda r: r["rev"])
    doc, name, ref = _phrase(args["document_type"]), _field(args["field"]), args["ref"]
    if not rows:
        return _result(
            rows, TRACE_NONE.format(document=doc, ref=ref, field=name), [], [], tool, params
        )
    newest = rows[-1]
    if len(rows) == 1:
        text = HISTORY_SAME.format(field=name, document=doc, ref=ref, raw=newest["raw"])
    else:
        parts = [
            tool.answer_template.format(
                field=name, document=doc, ref=ref, count=len(rows), raw=newest["raw"]
            )
        ]
        for r in reversed(rows[1:]):
            if r["change"]:
                parts.append(
                    HISTORY_REVISION.format(
                        rev=r["rev"],
                        raw=r["raw"],
                        change=r["change"],
                        at=r["at"],
                        actor=r["actor"],
                        summary=r["summary"],
                    )
                )
        text = " ".join(parts)
    keys = [r["key"] for r in reversed(rows)]  # SUPERSEDES points from new to old
    return _result(rows, text, keys, keys, tool, params)


def _run_compare_shipments(store: GraphStore, args: dict) -> _Result:
    tool = _tool("compare_shipments")
    params = {k: args[k] for k in ("ref_a", "ref_b", "document_type")}
    rows = store.read(tool.cypher, params)
    rows.sort(key=lambda r: _FIELD_ORDER.get(r["field"], len(_FIELD_ORDER)))
    fill = {"a": args["ref_a"], "b": args["ref_b"], "document": _name(args["document_type"])}
    if not rows:
        return _result(rows, DIFFERENCES_NONE.format(**fill), [], [], tool, params, ref=fill["a"])
    items = [f"{_field(r['field'])} ({r['a']} against {r['b']})" for r in rows]
    template = DIFFERENCES_ONE if len(rows) == 1 else tool.answer_template
    text = template.format(count=len(rows), items=_join(items), **fill)
    node_keys = [k for r in rows for k in (r["a_key"], r["b_key"])]
    return _result(rows, text, node_keys, [], tool, params, ref=fill["a"])


# --- Tools that delegate to shipset.insights -------------------------------------------------


def _run_readiness(store: GraphStore, args: dict) -> _Result:
    from shipset import insights

    tool, ref = _tool("readiness"), args["ref"]
    entries = insights.readiness(store, None if ref == READINESS_ALL_REF else ref)
    rows = [
        {
            "ref": e["ref"],
            "status": e["status"],
            "open_errors": e["open_errors"],
            "open_warnings": e["open_warnings"],
            "by_check": e["by_check"],
            "sentence": e["sentence"],
        }
        for e in entries
    ]
    if not rows:
        return _result(
            rows,
            READINESS_ALL.format(count=0, ready=0, review=0, blocked=0, names=""),
            [],
            [],
            tool,
            {"ref": ref},
        )
    if ref == READINESS_ALL_REF:
        blocked = [r["ref"] for r in rows if r["status"] == insights.STATUS_BLOCKED]
        text = tool.answer_template.format(
            count=len(rows),
            ready=sum(1 for r in rows if r["status"] == insights.STATUS_READY),
            review=sum(1 for r in rows if r["status"] == insights.STATUS_REVIEW),
            blocked=len(blocked),
            names=READINESS_BLOCKED_NAMES.format(names=", ".join(blocked)) if blocked else "",
        )
    else:
        text = READINESS_ONE.format(ref=ref, sentence=rows[0]["sentence"])
    node_keys = [
        f"{e['ref']}/{d['document_type']}" for e in entries for d in e["documents"] if d["open"]
    ]
    return _result(
        rows, text, node_keys, [], tool, {"ref": ref}, ref=None if ref == READINESS_ALL_REF else ref
    )


def _run_reissue_list(store: GraphStore, args: dict) -> _Result:
    from shipset import insights

    tool, ref = _tool("reissue_list"), args["ref"]
    listing = insights.reissue_list(store, ref)
    rows = [
        {
            "document": doc["document_type"],
            "title": doc["title"],
            "version": doc["version"],
            "next_version": doc["next_version"],
            **item,
        }
        for doc in listing["documents"]
        for item in doc["items"]
    ]
    if not rows:
        return _result(rows, REISSUE_NONE.format(ref=ref), [], [], tool, {"ref": ref})
    text = tool.answer_template.format(
        ref=ref,
        documents=_pair(DOCUMENTS, len(listing["documents"])),
        items=_pair(ITEMS, len(rows)),
    )
    node_keys = [_about_key(r["finding_key"]) for r in rows]
    return _result(rows, text, node_keys, [], tool, {"ref": ref})


def _source_of(document_type: str, field: str) -> tuple[str, str]:
    """The source ``(document_type, field)`` a value is copied from (itself for a source value)."""
    if m.DOCUMENT_ROLE_BY_TYPE[document_type] == m.ROLE_SOURCE:
        return document_type, field
    return lineage.source_of(document_type, field)


def _run_what_if(store: GraphStore, args: dict) -> _Result:
    from shipset import insights

    tool = _tool("what_if")
    ref, doc, field_name, new_raw = (args[k] for k in ("ref", "document_type", "field", "new_raw"))
    new_raw = new_raw.strip()
    src_doc, src_field = _source_of(doc, field_name)
    params = {"ref": ref, "document_type": doc, "field": field_name, "new_raw": new_raw}
    try:
        draft = insights.draft_source_document(store, ref, src_doc, {src_field: new_raw})
        preview = insights.preview_change(store, ref, draft)
    except ValueError as exc:
        return _Result(status="error", text=str(exc), params=params, preview=True, ref=ref)
    fill = {
        "source_document": _name(src_doc),
        "source_field": _field(src_field),
        "ref": ref,
        "new_raw": new_raw,
    }
    parts = []
    if (src_doc, src_field) != (doc, field_name):
        parts.append(
            WHAT_IF_VIA.format(
                document=_name(doc),
                field=_field(field_name),
                source_document=fill["source_document"],
                source_field=fill["source_field"],
            )
        )
    found = sorted(
        preview["new_findings"],
        key=lambda f: (f["check"], _DOC_ORDER.get(f["document_type"], 99), f["field"]),
    )
    rows = [
        {
            "document": f["document_type"],
            "field": f["field"],
            "check": f["check"],
            "says": f["says"],
            "should_say": f["expected"],
            "message": f["message"],
            "finding_key": f["key"],
            "about": f["about_key"],
        }
        for f in found
    ]
    if preview["noop"]:
        parts.append(WHAT_IF_NOOP.format(**fill))
        return _what_if_result(store, tool, params, [], parts, [], src_doc, src_field, ref)
    stale = [
        ITEM_DOCUMENT_FIELD.format(document=_name(r["document"]), field=_field(r["field"]))
        for r in rows
        if r["check"] == m.CHECK_C1
    ]
    other = [
        ITEM_DOCUMENT_FIELD.format(document=_name(r["document"]), field=_field(r["field"]))
        for r in rows
        if r["check"] != m.CHECK_C1
    ]
    if stale:
        parts.append(
            WHAT_IF_STALE.format(count=_pair(VALUES, len(stale)), items=_items_text(stale), **fill)
        )
    if other:
        parts.append(WHAT_IF_OTHER.format(count=len(other), items=_items_text(other)))
    if not rows:
        parts.append(WHAT_IF_NONE.format(**fill))
    parts.append(WHAT_IF_SAVED)
    paths = [k for f in found for k in f["path_node_keys"]]
    return _what_if_result(store, tool, params, rows, parts, paths, src_doc, src_field, ref)


def _what_if_result(
    store: GraphStore,
    tool: Tool,
    params: dict,
    rows: list[dict],
    parts: list[str],
    paths: list[str],
    src_doc: str,
    src_field: str,
    ref: str,
) -> _Result:
    """Keep only keys that exist in the store (a preview's own new values vanish on rollback)."""
    source = store.read(
        CURRENT_VALUE_KEY, {"ref": ref, "document_type": src_doc, "field": src_field}
    )
    wanted = _unique([*[r["about"] for r in rows], *paths, *[s["key"] for s in source]])
    present = {r["key"] for r in store.read(EXISTING_VALUES, {"keys": wanted})}
    path_keys = [k for k in _unique(paths) if k in present]
    node_keys = [k for k in wanted if k in present]
    return _result(rows, " ".join(parts), node_keys, path_keys, tool, params, preview=True, ref=ref)


# --- Argument checks against the graph -------------------------------------------------------


def _check_field_on_document(store: GraphStore, args: dict) -> str | None:
    found = store.read(FIELD_ON_DOCUMENT, {k: args[k] for k in ("ref", "document_type", "field")})
    if found and found[0]["n"]:
        return None
    return ERROR_FIELD_ON_DOCUMENT.format(
        document=_name(args["document_type"]), ref=args["ref"], field=_field(args["field"])
    )


def _check_field_on_shipment(store: GraphStore, args: dict) -> str | None:
    found = store.read(FIELD_ON_SHIPMENT, {"ref": args["ref"], "field": args["field"]})
    if found and found[0]["n"]:
        return None
    return ERROR_FIELD_ON_SHIPMENT.format(ref=args["ref"], field=_field(args["field"]))


def _check_finding(store: GraphStore, args: dict) -> str | None:
    if store.read(FINDING_EXISTS, {"finding_key": args["finding_key"]}):
        return None
    return ERROR_FINDING.format(value=args["finding_key"])


def _check_two_shipments(store: GraphStore, args: dict) -> str | None:
    return ERROR_SAME_SHIPMENT if args["ref_a"] == args["ref_b"] else None


def _check_what_if(store: GraphStore, args: dict) -> str | None:
    problem = _check_field_on_document(store, args)
    if problem:
        return problem
    value = args["new_raw"].strip()
    if not value or "\n" in value or "\r" in value:
        return ERROR_NEW_VALUE
    doc, field_name = args["document_type"], args["field"]
    try:
        src_doc, src_field = _source_of(doc, field_name)
    except KeyError:
        return ERROR_NO_SOURCE.format(document=_name(doc), field=_field(field_name))
    return _check_field_on_document(store, {**args, "document_type": src_doc, "field": src_field})


def _no_check(store: GraphStore, args: dict) -> str | None:
    return None


# --- The catalogue ---------------------------------------------------------------------------


def _schema(*names: str) -> dict:
    """An input schema with the given string properties, all required, no extras."""
    return {
        "type": "object",
        "additionalProperties": False,
        "required": list(names),
        "properties": {
            name: {"type": "string", "description": _PROPERTY_HELP[name]} for name in names
        },
    }


_PROPERTY_HELP: dict[str, str] = {
    "ref": "Shipment reference, for example SHP-001.",
    "ref_a": "First shipment reference.",
    "ref_b": "Second shipment reference.",
    "document_type": "Document type, for example draft_bl.",
    "field": "Canonical field name, for example seal_no.",
    "check": "Check id C1 (stale), C2 (conflict), C3 (totals), C4 (container number), or any.",
    "finding_key": "Finding key as listed by open_findings, e.g. SHP-001/C1/draft_bl/seal_no@1.",
    "new_raw": "The new value, written as it would appear in the source document.",
}

TOOLS: tuple[Tool, ...] = (
    Tool(
        name="shipment_overview",
        description=(
            "Use when the user asks what is in a shipment: its documents with version, number of "
            "current values and open findings."
        ),
        input_schema=_schema("ref"),
        cypher=SHIPMENT_OVERVIEW,
        answer_template=OVERVIEW,
        run=_run_shipment_overview,
        check=_no_check,
    ),
    Tool(
        name="open_findings",
        description=(
            "Use when the user asks what is wrong with a shipment: lists its open findings, "
            "optionally only one check (C1 stale, C2 conflict, C3 totals, C4 container number)."
        ),
        input_schema=_schema("ref", "check"),
        cypher=OPEN_FINDINGS,
        answer_template=FINDINGS_ANY,
        run=_run_open_findings,
        check=_no_check,
    ),
    Tool(
        name="explain_finding",
        description=(
            "Use when the user asks why a finding is wrong: gives the finding, the values it "
            "compares, the copy path to the source and the change that replaced the source."
        ),
        input_schema=_schema("finding_key"),
        cypher=EXPLAIN_FINDING,
        answer_template=EXPLAIN_PATH,
        run=_run_explain_finding,
        check=_check_finding,
    ),
    Tool(
        name="trace_value",
        description=(
            "Use when the user asks where a value comes from: follows one document's field "
            "upstream to the source document that is the authority for it."
        ),
        input_schema=_schema("ref", "document_type", "field"),
        cypher=TRACE_VALUE,
        answer_template=TRACE_PATH,
        run=_run_trace_value,
        check=_check_field_on_document,
    ),
    Tool(
        name="copies_of",
        description=(
            "Use when the user asks which documents copy a value or still show an old value: "
            "lists the downstream documents with their raw values and whether each is up to date."
        ),
        input_schema=_schema("ref", "document_type", "field"),
        cypher=COPIES_OF,
        answer_template=COPIES[1],
        run=_run_copies_of,
        check=_check_field_on_document,
    ),
    Tool(
        name="compare_field",
        description=(
            "Use when the user asks whether the documents of a shipment agree on a field: shows "
            "every document's raw and normalised value and flags the ones that differ."
        ),
        input_schema=_schema("ref", "field"),
        cypher=COMPARE_FIELD,
        answer_template=COMPARE_AGREE,
        run=_run_compare_field,
        check=_check_field_on_shipment,
    ),
    Tool(
        name="value_history",
        description=(
            "Use when the user asks how or when a value changed: lists every revision of one "
            "document's field with the change, time and actor that introduced it."
        ),
        input_schema=_schema("ref", "document_type", "field"),
        cypher=VALUE_HISTORY,
        answer_template=HISTORY,
        run=_run_value_history,
        check=_check_field_on_document,
    ),
    Tool(
        name="reissue_list",
        description=(
            "Use when the user asks what has to be re-issued or corrected: per document, the "
            "fields to change from old to new, or what to check instead."
        ),
        input_schema=_schema("ref"),
        cypher="",
        answer_template=REISSUE,
        run=_run_reissue_list,
        check=_no_check,
    ),
    Tool(
        name="readiness",
        description=(
            "Use when the user asks whether a shipment is ready to present, or which shipments "
            "are ready; ref all answers for every shipment."
        ),
        input_schema=_schema("ref"),
        cypher="",
        answer_template=READINESS_ALL,
        run=_run_readiness,
        check=_no_check,
    ),
    Tool(
        name="compare_shipments",
        description=(
            "Use when the user asks how two shipments differ: lists the fields of one document "
            "type whose normalised values differ between them."
        ),
        input_schema=_schema("ref_a", "ref_b", "document_type"),
        cypher=COMPARE_SHIPMENTS,
        answer_template=DIFFERENCES,
        run=_run_compare_shipments,
        check=_check_two_shipments,
    ),
    Tool(
        name="what_if",
        description=(
            "Use when the user asks what would go stale or break if a value changed: previews "
            "the change without saving it and lists the values that would go stale."
        ),
        input_schema=_schema("ref", "document_type", "field", "new_raw"),
        cypher="",
        answer_template=WHAT_IF_STALE,
        run=_run_what_if,
        check=_check_what_if,
    ),
)

_BY_NAME: dict[str, Tool] = {tool.name: tool for tool in TOOLS}

# --- Definitions for a model router ----------------------------------------------------------


def _enums(store: GraphStore, tool: Tool) -> dict[str, list[str]]:
    """Enum values for the properties of ``tool`` that have one, read from the store."""
    refs = _refs(store)
    enums = {
        "ref": refs,
        "ref_a": refs,
        "ref_b": refs,
        "document_type": list(m.DOCUMENT_TYPES),
        "field": list(m.CANONICAL_FIELDS),
        "check": [*m.CHECK_IDS, CHECK_ANY],
    }
    if tool.name == "readiness":
        enums["ref"] = [*refs, READINESS_ALL_REF]
    return enums


def tool_definitions(store: GraphStore) -> list[dict]:
    """Claude tool dicts, strict, with enums for refs, document types, fields and checks."""
    definitions = []
    for tool in TOOLS:
        schema = copy.deepcopy(tool.input_schema)
        enums = _enums(store, tool)
        for name, prop in schema["properties"].items():
            if name in enums:
                prop["enum"] = enums[name]
        definitions.append(
            {
                "name": tool.name,
                "description": tool.description,
                "strict": True,
                "input_schema": schema,
            }
        )
    return definitions


# --- Running a tool --------------------------------------------------------------------------


def _validate(store: GraphStore, tool: Tool, arguments: Any) -> str | None:
    """A fixed sentence naming the first problem with ``arguments``, or ``None`` when fine."""
    names = list(tool.input_schema["properties"])
    if not isinstance(arguments, dict) or set(arguments) != set(names):
        return ERROR_ARGUMENTS.format(tool=tool.name, names=", ".join(names))
    for name in names:
        if not isinstance(arguments[name], str):
            return ERROR_NOT_TEXT.format(name=name)
    enums = _enums(store, tool)
    errors = {
        "document_type": ERROR_DOCUMENT_TYPE,
        "field": ERROR_FIELD,
        "check": ERROR_CHECK,
    }
    for name in names:
        if name in enums and arguments[name] not in enums[name]:
            if name in ("ref", "ref_a", "ref_b"):
                known = ", ".join(r for r in enums[name] if r != READINESS_ALL_REF)
                return ERROR_REF.format(value=arguments[name], known=known or "none")
            return errors[name].format(value=arguments[name], known=", ".join(enums[name]))
    return tool.check(store, arguments)


def run_tool(store: GraphStore, name: str, arguments: dict) -> dict:
    """Run one template tool and return Ask JSON (SPEC 7.10); ``KeyError`` for an unknown name.

    Bad arguments give ``status: "error"`` with a fixed sentence, never an exception.
    """
    tool = _BY_NAME[name]
    started = time.perf_counter()
    problem = _validate(store, tool, arguments)
    if problem is None:
        result = tool.run(store, dict(arguments))
    else:
        result = _Result(status="error", text=problem)
    ref = result.ref
    if ref is None and isinstance(arguments, dict) and tool.name not in ("readiness",):
        ref = arguments.get("ref") or arguments.get("ref_a")
        if not isinstance(ref, str):
            ref = None
    answer = {"text": result.text, "segments": [{"text": result.text, "cites": []}]}
    out = {
        "question": "",
        "ref": ref,
        "status": result.status,
        "route": "template",
        "tool": tool.name,
        "arguments": dict(arguments) if isinstance(arguments, dict) else {},
        "cypher": result.cypher,
        "params": result.params,
        "rows": result.rows,
        "node_keys": result.node_keys,
        "path_keys": result.path_keys,
        "answer": answer,
        "attempts": [],
        "model": None,
        "usage": None,
        "elapsed_ms": 0,
    }
    if result.preview:
        out["preview"] = True
    out["elapsed_ms"] = int(round((time.perf_counter() - started) * 1000))
    return out


#: Per tool, how to read the primary node key of one result row: the key a citation of that row
#: points at (``shipset.ask`` uses it as the ``source`` of the row's search result).
_ROW_KEY: dict[str, Callable[[dict], str | None]] = {
    "shipment_overview": lambda r: r.get("document_key"),
    "open_findings": lambda r: r.get("about"),
    "explain_finding": lambda r: r.get("about"),
    "trace_value": lambda r: r.get("key"),
    "copies_of": lambda r: r.get("key"),
    "compare_field": lambda r: r.get("key"),
    "value_history": lambda r: r.get("key"),
    "reissue_list": lambda r: _about_key(r["finding_key"]) if r.get("finding_key") else None,
    "readiness": lambda r: r.get("ref"),
    "compare_shipments": lambda r: r.get("a_key"),
    "what_if": lambda r: r.get("about"),
}


def row_keys(name: str, rows: list[dict]) -> list[str | None]:
    """The primary node key of each row of tool ``name``, same length as ``rows``.

    ``None`` for a row that has none. ``KeyError`` for an unknown tool name.
    """
    pick = _ROW_KEY[name]
    return [pick(row) or None for row in rows]


# --- Suggestions -----------------------------------------------------------------------------

SUGGEST_EXPLAIN = "Why is the {document} {field} wrong?"
SUGGEST_REISSUE = "What has to be re-issued?"
SUGGEST_OPEN = "What is wrong in {ref}?"
SUGGEST_HISTORY = "What changed in {ref} today?"
SUGGEST_TRACE = "Where does the {document} {field} come from?"
SUGGEST_COPIES = "Which documents copy the {field}?"
SUGGEST_READY = "Is {ref} ready to present?"
SUGGEST_READY_ALL = "Which shipments are ready to present?"
SUGGEST_WHAT_IF = "What if the {field} changes?"
SUGGEST_COMPARE = "How do {a} and {b} differ in the {document}?"
SUGGESTION_LIMIT = 5


def _depth(document_type: str, field_name: str) -> int:
    """How many copy steps separate a value's document from its source document."""
    steps = 0
    key = (document_type, field_name)
    while lineage.upstream_of(*key) is not None:
        key = lineage.upstream_of(*key)  # type: ignore[assignment]
        steps += 1
    return steps


def _suggestion(text: str, tool: str, arguments: dict) -> dict:
    return {"text": text, "tool": tool, "arguments": arguments}


def _other_vessel(store: GraphStore, ref: str) -> str:
    """A vessel name from another shipment (different from this one's), else this one plus II."""
    rows = store.read(BOOKING_VESSELS)
    mine = next((r for r in rows if r["ref"] == ref), None)
    if mine is None:
        return ""
    other = next((r for r in rows if r["norm"] != mine["norm"]), None)
    return other["raw"] if other else mine["raw"] + " II"


def suggestions(store: GraphStore, ref: str | None) -> list[dict]:
    """Up to five suggested questions for the current state, each runnable without a model.

    Rules (SPEC 7.10): open findings give an explain and a re-issue question (C1 first); open
    findings of other checks also give an open-findings question; once every C1 finding is
    resolved and a source value has changed, a history question; any shipment gives trace,
    copies, readiness and what-if questions. Without a shipment: readiness for all shipments and
    a comparison of the first two.
    """
    refs = _refs(store)
    if ref is None:
        general = [_suggestion(SUGGEST_READY_ALL, "readiness", {"ref": READINESS_ALL_REF})]
        if len(refs) >= 2:
            fill = {
                "a": refs[0],
                "b": refs[1],
                "document": DOCUMENT_PHRASES[m.DOC_COMMERCIAL_INVOICE],
            }
            arguments = {
                "ref_a": refs[0],
                "ref_b": refs[1],
                "document_type": m.DOC_COMMERCIAL_INVOICE,
            }
            general.append(
                _suggestion(SUGGEST_COMPARE.format(**fill), "compare_shipments", arguments)
            )
        return general
    if ref not in refs:
        return []

    found = store.read(SHIPMENT_FINDINGS, {"ref": ref})
    is_open = [f for f in found if f["status"] == m.FINDING_OPEN]
    stale = [f for f in is_open if f["check"] == m.CHECK_C1]
    chosen: list[dict] = []
    if is_open:
        # The stale value furthest from its source shows the longest path; else the first open one.
        pool = stale or sorted(
            is_open, key=lambda f: (f["check"], _DOC_ORDER[f["document"]], f["finding_key"])
        )
        pick = max(pool, key=lambda f: (_depth(f["document"], f["field"]), -pool.index(f)))
        text = SUGGEST_EXPLAIN.format(
            document=_phrase(pick["document"]), field=_field(pick["field"])
        )
        chosen.append(_suggestion(text, "explain_finding", {"finding_key": pick["finding_key"]}))
        chosen.append(_suggestion(SUGGEST_REISSUE, "reissue_list", {"ref": ref}))
    if any(f["check"] != m.CHECK_C1 for f in is_open):
        arguments = {"ref": ref, "check": CHECK_ANY}
        chosen.append(_suggestion(SUGGEST_OPEN.format(ref=ref), "open_findings", arguments))
    changes = store.read(SHIPMENT_CHANGES, {"ref": ref})
    if changes and not stale:
        last = changes[0]
        arguments = {"ref": ref, "document_type": last["document"], "field": last["field"]}
        chosen.append(_suggestion(SUGGEST_HISTORY.format(ref=ref), "value_history", arguments))

    trace_field = "seal_no"
    if stale:
        deepest = max(stale, key=lambda f: (_depth(f["document"], f["field"]), -stale.index(f)))
        trace_field = deepest["field"]
    chosen.append(
        _suggestion(
            SUGGEST_TRACE.format(document=_phrase(m.DOC_DRAFT_BL), field=_field(trace_field)),
            "trace_value",
            {"ref": ref, "document_type": m.DOC_DRAFT_BL, "field": trace_field},
        )
    )
    chosen.append(
        _suggestion(
            SUGGEST_COPIES.format(field=_field("seal_no")),
            "copies_of",
            {"ref": ref, "document_type": m.DOC_CONTAINER_SEAL_NOTICE, "field": "seal_no"},
        )
    )
    chosen.append(_suggestion(SUGGEST_READY.format(ref=ref), "readiness", {"ref": ref}))
    vessel = _other_vessel(store, ref)
    if vessel:
        chosen.append(
            _suggestion(
                SUGGEST_WHAT_IF.format(field=_field("vessel")),
                "what_if",
                {
                    "ref": ref,
                    "document_type": m.DOC_BOOKING_CONFIRMATION,
                    "field": "vessel",
                    "new_raw": vessel,
                },
            )
        )
    return chosen[:SUGGESTION_LIMIT]
