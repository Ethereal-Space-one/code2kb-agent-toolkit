"""Optional source-first reconciliation. Never execute repository code or claim source completeness."""
from __future__ import annotations

import hashlib
import json
import re

try:
    from .evidence_snapshot import parse_anchor, snapshot
except ImportError:  # toolkit's direct-file entrypoint
    from evidence_snapshot import parse_anchor, snapshot


def fields(row, keys):
    if not isinstance(row, dict) or set(row) != set(keys.split()):
        raise ValueError("invalid rule-audit fields; expected: " + keys)


def text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("expected nonempty rule-audit text")
    return value


def seq(value):
    if not isinstance(value, list) or not value:
        raise ValueError("expected a nonempty rule-audit list")
    return value


def indexed(rows):
    result = {}
    for row in seq(rows):
        key = row.get("id") if isinstance(row, dict) else None
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", key) or key in result:
            raise ValueError("invalid or duplicate rule-audit id")
        result[key] = row
    return result


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode("utf-8")).hexdigest()


def freeze(inventory, module_id, repositories):
    fields(inventory, "module_id entry rules unknowns")
    if inventory["module_id"] != module_id:
        raise ValueError("source inventory belongs to a different module")
    text(inventory["entry"])
    unknowns = inventory["unknowns"]
    if not isinstance(unknowns, list) or any(not isinstance(x, str) or not x.strip() for x in unknowns):
        raise ValueError("list unresolved source paths under unknowns")
    rules = indexed(inventory["rules"])
    pins = {}
    questions = []
    for key, row in rules.items():
        fields(row, "id field rule anchors question expected check")
        if row["check"] not in ("example", "reader"):
            raise ValueError(f"{key}: unsupported comparison mode")
        for prop in ("field", "rule", "question", "expected"):
            text(row[prop])
        anchors = seq(row["anchors"])
        _, _, start, end = parse_anchor(text(anchors[0]))
        if start != end:
            raise ValueError(f"{key}: first anchor must pinpoint the single decisive source line")
        for anchor in anchors:
            if text(anchor) not in pins:
                pins[anchor] = snapshot(anchor, repositories)
        questions.append({"id": key, "field": row["field"], "question": row["question"], "check": row["check"]})
    return {"inventory_sha256": fingerprint({"inventory": inventory, "pinned_sources": pins}),
            "method": "reviewer-enumerated source; not automatic branch discovery",
            "questions": questions, "unresolved_count": len(unknowns)}


def reconcile(inventory, frozen, expected_digest, readback, docs, facts):
    if frozen["inventory_sha256"] != expected_digest:
        raise ValueError("source inventory or configured commit changed; review it independently")
    fields(readback, "module_id answers")
    if readback["module_id"] != inventory["module_id"]:
        raise ValueError("readback belongs to a different module")
    rules, answers = indexed(inventory["rules"]), indexed(readback["answers"])
    if set(rules) != set(answers):
        raise ValueError("source/readback IDs differ; missing=%s, extra=%s" %
                         (sorted(set(rules)-set(answers)), sorted(set(answers)-set(rules))))
    if frozen["unresolved_count"]:
        raise ValueError("source chain is incomplete; retain unknowns, do not declare complete")
    for key, answer in answers.items():
        example = rules[key]["check"] == "example"
        keys = "id fact_id file body_sha256 " + ("line_template" if example else "quote observed")
        fields(answer, keys)
        for prop in keys.split():
            text(answer[prop])
        fact = facts.get(answer["fact_id"])
        doc = docs.get(answer["file"])
        if not fact or doc is None or answer["file"] not in fact["files"]:
            raise ValueError(f"{key}: missing current module fact-to-candidate projection")
        decisive_line = parse_anchor(rules[key]["anchors"][0])
        if decisive_line not in fact["anchors"]:
            raise ValueError(f"{key}: fact does not cite the inventoried decisive line")
        if hashlib.sha256(doc.original.encode("utf-8")).hexdigest() != answer["body_sha256"]:
            raise ValueError(f"{key}: candidate document changed; repeat blind readback")
        if example:
            # Match a unique entire *existing* example line. No answer supplied by the author.
            # Literal context, not a regex or executable expression.
            template = answer["line_template"]
            if template.count("{answer}") != 1 or len(template.splitlines()) != 1:
                raise ValueError(f"{key}: need one example line with one {{answer}} placeholder")
            left, right = template.split("{answer}")
            if not left.strip():
                raise ValueError(f"{key}: identify the example before its result")
            values = [line[len(left):len(line)-len(right)] for line in doc.body.splitlines()
                      if line.startswith(left) and line.endswith(right) and len(line) >= len(left) + len(right)]
            if len(values) != 1:
                raise ValueError(f"{key}: example missing or ambiguous in the actual candidate")
            observed = values[0]
        else:
            if answer["quote"] not in doc.body:
                raise ValueError(f"{key}: quoted basis missing from the candidate body")
            observed = answer["observed"]
        if observed.strip() != rules[key]["expected"].strip():
            raise ValueError(f"{key}: candidate/readback differs from the independent source answer")
    return {"status": "compared", "rules_compared": len(rules),
            "literal_examples_compared": sum(r["check"] == "example" for r in rules.values()),
            "inventory_sha256": expected_digest, "semantic_completeness_proven": False}
