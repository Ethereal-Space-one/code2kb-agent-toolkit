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


def example_parts(template, key):
    if not isinstance(template, str) or template.count("{answer}") != 1 or template.splitlines() != [template]:
        raise ValueError(f"{key}: need one example line with one {{answer}} placeholder")
    left, right = template.split("{answer}")
    if not left.strip():
        raise ValueError(f"{key}: identify the example before its result")
    return left, right


# A decimal, including its sign and exponent, is one literal. A hyphen
# between digits can delimit a range (8-10). Do not infer units or evaluate.
_NUMBER = re.compile(r"(?:(?<!\d)[+−-])?(?:\d+(?:\.\d+)?|(?<!\w)\.\d+)(?:[eE][+-]?\d+)?")


def register_result(line, left, right, pinned_template, slots, key):
    observed = line[len(left):len(line) - len(right)]
    start = len(line) - len(right) - len(observed.lstrip())
    end = len(left) + len(observed.rstrip())
    if any(m.start() < start < m.end() or m.start() < end < m.end() for m in _NUMBER.finditer(line)):
        raise ValueError(f"{key}: partial numeric result; include the complete number in {{answer}}")
    for a, b, owner in slots:
        if start < b and a < end and not (pinned_template and owner == pinned_template):
            raise ValueError(f"{key}: multiple rules reuse one result; freeze the shared case explicitly or use distinct examples")
    slots.append((start, end, pinned_template))
    return observed


def support_roles(rule):
    """Only explicitly named source lines are mandatory; other context may be broad."""
    roles = {}
    for role, item in indexed(rule["support"]).items():
        fields(item, "id anchor")
        anchor = text(item["anchor"])
        _, _, start, end = parse_anchor(anchor)
        if start != end or anchor not in rule["anchors"]:
            raise ValueError(f"{rule['id']}/{role}: support must pinpoint an inventoried source line")
        roles[role] = anchor
    if rule["anchors"][0] not in roles.values():
        raise ValueError(f"{rule['id']}: support must include the decisive source line")
    return roles


def check_support(rule, answer, doc, facts, used_spans):
    """Check locations, not the meaning of the quoted text. Never execute a formula."""
    key = rule["id"]
    roles = support_roles(rule)
    cited = indexed(answer["support"])
    if roles.keys() != cited.keys():
        raise ValueError(f"{key}: field evidence differs; missing={sorted(roles.keys() - cited.keys())}, "
                         f"extra={sorted(cited.keys() - roles.keys())}")
    positions = []
    spans = used_spans.setdefault(answer["file"], [])
    reader_bound = rule["check"] != "reader"
    for role, anchor in roles.items():
        item = cited[role]
        fields(item, "id fact_id quote")
        fact_id = text(item["fact_id"])
        fact = facts.get(fact_id)
        if (not fact or answer["file"] not in fact["files"] or parse_anchor(anchor) not in fact["anchors"]
                or (anchor == rule["anchors"][0] and fact_id != answer["fact_id"])):
            raise ValueError(f"{key}/{role}: missing field evidence in the specified fact and file")
        quote = text(item["quote"])
        start = doc.body.find(quote)
        if start < 0 or doc.body.find(quote, start + 1) >= 0:
            raise ValueError(f"{key}/{role}: field quote missing or ambiguous in the candidate body")
        end = start + len(quote)
        obligation = (rule["field"], role, parse_anchor(anchor))
        # A repeated input can use the same field/role/source proof. Different
        # obligations cannot borrow one span, even by cropping its edges.
        if any(start < b and a < end and owner != obligation for a, b, owner in spans):
            raise ValueError(f"{key}/{role}: overlapping field evidence; cite distinct supporting text")
        spans.append((start, end, obligation))
        if anchor == rule["anchors"][0] and quote == answer.get("quote"):
            reader_bound = True
        positions.append({"id": role, "fact_id": fact_id, "anchor": anchor,
                          "start": start, "end": end})
    if not reader_bound:
        raise ValueError(f"{key}: reader quote must match a decisive field quote")
    return {"id": key, "field": rule["field"], "file": answer["file"],
            "body_sha256": answer["body_sha256"], "positions": positions}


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
        keys = "id field rule anchors question expected check"
        fields(row, keys + "".join(" " + k for k in ("example_template", "support") if k in row))
        if "example_template" in row:
            if row["check"] != "example":
                raise ValueError(f"{key}: only literal examples accept an example_template")
            example_parts(row["example_template"], key)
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
        question = {"id": key, "field": row["field"], "question": row["question"], "check": row["check"]}
        if "support" in row:
            question["support_ids"] = list(support_roles(row))
        questions.append(question)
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
    used_slots = {}
    used_spans = {}
    evidence = []
    for key, answer in answers.items():
        example = rules[key]["check"] == "example"
        pinned_template = rules[key].get("example_template")
        keys = "id fact_id file body_sha256"
        if not example:
            keys += " quote observed"
        elif pinned_template is None or "line_template" in answer:
            keys += " line_template"
        needs_support = "support" in rules[key]
        fields(answer, keys + (" support" if needs_support else ""))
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
            template = answer.get("line_template", pinned_template)
            if pinned_template is not None and template != pinned_template:
                raise ValueError(f"{key}: example differs from the source-frozen case")
            left, right = example_parts(template, key)
            hits = [(n, line) for n, line in enumerate(doc.body.splitlines())
                    if line.startswith(left) and line.endswith(right) and len(line) >= len(left) + len(right)]
            if len(hits) != 1:
                raise ValueError(f"{key}: example missing or ambiguous in the actual candidate")
            n, line = hits[0]
            # Overlapping answers share one result, even when the spans differ.
            # Only the source reviewer can predeclare an identical shared slot.
            slots = used_slots.setdefault((answer["file"], n), [])
            observed = register_result(line, left, right, pinned_template, slots, key)
        else:
            if answer["quote"] not in doc.body:
                raise ValueError(f"{key}: quoted basis missing from the candidate body")
            observed = answer["observed"]
        if observed.strip() != rules[key]["expected"].strip():
            raise ValueError(f"{key}: candidate/readback differs from the independent source answer")
        if needs_support:
            evidence.append(check_support(rules[key], answer, doc, facts, used_spans))
    report = {"status": "compared", "rules_compared": len(rules),
            "literal_examples_compared": sum(r["check"] == "example" for r in rules.values()),
            "source_bound_examples": sum("example_template" in r for r in rules.values()),
            "inventory_sha256": expected_digest, "semantic_completeness_proven": False}
    if evidence:
        report["field_evidence"] = evidence
    return report
