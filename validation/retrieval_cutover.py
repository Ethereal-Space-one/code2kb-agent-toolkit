"""Local, offline SQLite FTS5 cutover rehearsal. Never writes to a knowledge release."""

from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import sqlite3
import tempfile

from . import knowledge as core
from .governance import Governance
from .retrieval_audit import audit_in_release
from .retrieval_evaluate import evaluate_data, load_suite, load_units
from .retrieval_model import AUDIENCES, SHA, RetrievalError, contained_file, digest, json_bytes, strict_json
from .retrieval_query import source_locations
from .retrieval_snapshot import plan


EMPTY = {"generation": 0, "active": None, "release_id": None, "previous": None, "previous_release_id": None}


def _corpus(project):
    """Freeze both ready views and their cited originals; never reopen a live path on lookup."""
    release = project / "发布"
    base = Governance(project, project / "知识源", {}, [], None, core).audit_release(None)
    release_id = base["release_id"]
    audit_in_release(release, release_id, require_ready=True)
    pointer = strict_json(release / "当前检索版本.json")
    manifest_file = contained_file(project, f"发布/检索清单/{release_id}.json")
    manifest = strict_json(manifest_file)
    if (pointer["release_id"] != release_id or pointer["manifest_sha256"] != digest(manifest_file.read_bytes())
            or manifest["base_registry_sha256"] != digest((release / "版本清单" / f"{release_id}.json").read_bytes())):
        raise RetrievalError("构建时检索发布已变化")
    units = load_units(release, manifest)
    sources, anchors = {}, {}
    for unit in units.values():
        entry, meta = unit["entry"], unit["meta"]
        audience = entry["audience"]
        view = manifest["views"][audience]
        relative = entry["path"].removeprefix(view["path"] + "/")
        if (meta["audience"] != audience or
                digest(contained_file(project, entry["path"]).read_bytes()) != view["files"][relative]):
            raise RetrievalError("构建时检索单元已变化")
        base_view = "业务版" if audience == "business" else "研发版"
        hashes = base["views"][audience]["files"]
        locations = source_locations(project, base_view, unit, hashes, anchors, core)
        for source, loc in zip(entry["source_documents"], locations):
            path = loc["path"]
            if path not in sources:
                raw = contained_file(project, path).read_bytes()
                if digest(raw) != hashes[source]:
                    raise RetrievalError("构建时原文已变化")
                sources[path] = raw.decode("utf-8")
            loc["sha256"] = hashes[source]
        unit["source_locations"] = locations
    identity = {"release_id": release_id, "base_registry_sha256": manifest["base_registry_sha256"],
                "retrieval_manifest_sha256": pointer["manifest_sha256"],
                "corpus_sha256": digest(json_bytes(manifest["views"])), "unit_count": len(units)}
    if strict_json(release / "当前检索版本.json") != pointer:
        raise RetrievalError("读取时检索指针已变化")
    return {"identity": identity, "units": units, "sources": sources}


def _allowed(audience, unit):
    return audience == "engineering" or unit["meta"]["audience"] == "business"


def _populate(db, corpus):
    db.execute("CREATE TABLE snapshot (payload TEXT NOT NULL)")
    db.execute("INSERT INTO snapshot VALUES (?)", (json.dumps(corpus, ensure_ascii=False, sort_keys=True),))
    for audience in AUDIENCES:
        # Separate term statistics too: business ranking cannot depend on engineering-only text.
        db.execute(f"CREATE VIRTUAL TABLE {audience} USING fts5(unit_id UNINDEXED, topic, body, tokenize='trigram')")
        rows = [(uid, u["meta"]["topic"], u["body"]) for uid, u in sorted(corpus["units"].items())
                if _allowed(audience, u)]
        db.executemany(f"INSERT INTO {audience} VALUES (?,?,?)", rows)
        db.execute(f"INSERT INTO {audience}({audience}) VALUES ('integrity-check')")
        if db.execute(f"SELECT * FROM {audience} ORDER BY unit_id").fetchall() != rows:
            raise RetrievalError("索引未完整写入")


def _build(store, corpus):
    # A failed build leaves no selectable file. Never overwrite an existing snapshot.
    store.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=store) as tmp:
        file = Path(tmp) / "candidate.sqlite3"
        with closing(sqlite3.connect(file)) as db, db:
            _populate(db, corpus)
        file.chmod(0o600)  # Contains engineering originals even in an existing store.
        key = digest(file.read_bytes())
        try:
            os.link(file, store / f"{key}.sqlite3")
        except FileExistsError:
            pass  # The reader below validates even a previously built file.
        return key


@contextmanager
def _open(store, key):
    if not isinstance(key, str) or not SHA.fullmatch(key):
        raise RetrievalError("快照标识无效")
    file = contained_file(store, f"{key}.sqlite3")
    if digest(file.read_bytes()) != key:
        raise RetrievalError("索引快照字节与摘要不符")
    with closing(sqlite3.connect(file.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        payload, = db.execute("SELECT payload FROM snapshot").fetchone()
        yield db, json.loads(payload)


def _latest(db):
    row = db.execute("SELECT generation, active, release_id, previous, previous_release_id "
                     "FROM history ORDER BY generation DESC LIMIT 1").fetchone()
    return dict(zip(EMPTY, row)) if row else EMPTY.copy()


def _status(store, archive=None):
    file = store / "history.sqlite3"
    if file.is_symlink():
        raise RetrievalError("切换记录不能是符号链接")
    # A failed first CREATE transaction can leave an empty SQLite file.
    # Never silently reset a non-empty, unreadable history.
    if not file.exists() or file.stat().st_size == 0:
        if archive is not None:
            raise RetrievalError("无已启用的快照")
        return EMPTY.copy()
    with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True)) as db:
        if archive is not None and not db.execute("SELECT 1 FROM history WHERE active=?", (archive,)).fetchone():
            raise RetrievalError("只能读取曾启用的快照原文")
        return _latest(db)


def _advance(store, expected, target, release_id, *, rollback=False):
    """Compare and swap one pointer for both audiences. History prevents ABA after rollback."""
    with closing(sqlite3.connect(store / "history.sqlite3")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS history(generation INTEGER PRIMARY KEY, active TEXT NOT NULL, "
                   "release_id TEXT NOT NULL, previous TEXT, previous_release_id TEXT)")
        if _latest(db) != expected:
            raise RetrievalError("当前索引已变化，请重新比对")
        previous = (None, None) if rollback else (expected["active"], expected["release_id"])
        db.execute("INSERT INTO history(active, release_id, previous, previous_release_id) VALUES (?, ?, ?, ?)",
                   (target, release_id, *previous))
        return _latest(db)


def _rank(db, audience, query, top_k):
    if audience not in AUDIENCES or not 1 <= top_k <= 20 or not query.strip() or len(query) > 1000 or "\0" in query:
        raise RetrievalError("受众、检索词或 top-k 无效")
    if len(query) < 3:  # Trigrams do not index short literals, e.g. AB.
        sql = (f"SELECT unit_id, 0 FROM {audience} WHERE instr(topic, ?1) OR instr(body, ?1) "
               "ORDER BY unit_id LIMIT ?2")
        argument = query
    else:
        sql = (f"SELECT unit_id, bm25({audience}) FROM {audience} WHERE {audience} MATCH ? "
               "ORDER BY 2, unit_id LIMIT ?")
        argument = '"' + query.replace('"', '""') + '"'
    return [{"unit_id": uid, "score": score} for uid, score in db.execute(sql, (argument, top_k))]


def _hit(unit):
    return {**unit["entry"], "source_locations": unit["source_locations"],
            "text_sha256": digest(unit["body"].encode("utf-8"))}


def _replay(db, corpus, suite):
    audience = suite["audience"]
    units = corpus["units"]
    identity = corpus["identity"]
    external = {"schema_version": "0.1", "suite_id": suite["suite_id"], "retriever_id": "sqlite-fts5-literal-v1",
                "corpus_sha256": identity["corpus_sha256"],
                "cases": {case["case_id"]: _rank(db, audience, case["query"], case["top_k"])
                          for case in suite["cases"]}}
    report = evaluate_data(suite, units, external, identity["corpus_sha256"], identity["release_id"])
    for row in report["cases"]:
        if row["audience_leakage"]:
            raise RetrievalError("索引命中超出受众")
        row["evidence"] = [_hit(units[uid]) for uid in row["hits"]]
    return report


def _manifest(snapshot):
    return {"release_id": snapshot["identity"]["release_id"],
            "units": [u["entry"] for u in snapshot["units"].values()]}


def _review(store, state, key, corpus, suites):
    before, after, retired = {}, {}, {}
    with _open(store, key) as (db, saved):
        if saved != corpus:
            raise RetrievalError("候选索引与当前发布不一致")
        for audience, suite in suites.items():
            after[audience] = _replay(db, saved, suite)
    old = None
    if state["active"]:
        with _open(store, state["active"]) as (db, old):
            for audience, suite in suites.items():
                before[audience] = _replay(db, old, suite)
                change = plan(_manifest(old), _manifest(saved), audience)
                retired[audience] = sorted({k[2] for k in change["retire_keys"]} - {k[2] for k in change["stage_keys"]})
                for left, right in zip(before[audience]["cases"], after[audience]["cases"]):
                    right["old_only_hits"] = sorted(set(left["hits"]) - set(right["hits"]))
                    right["new_only_hits"] = sorted(set(right["hits"]) - set(left["hits"]))
                    right["deleted_hits"] = [uid for uid in right["old_only_hits"] if uid not in saved["units"]]
                    earlier = {item["unit_id"]: item for item in left["evidence"]}
                    right["changed_evidence"] = [item["unit_id"] for item in right["evidence"]
                                                 if item["unit_id"] in earlier and item != earlier[item["unit_id"]]]
    result = {"schema_version": "0.1", "sqlite_version": sqlite3.sqlite_version, "state": state,
              "suite_sha256": {a: digest(json_bytes(s)) for a, s in suites.items()},
              "old": {**old["identity"], "results": before} if old else None,
              "new": {**saved["identity"], "snapshot": key, "results": after},
              "removed_unit_ids_by_view": retired,
              "gate_status": "passed" if all(r["gate_status"] == "passed" for r in after.values()) else "failed"}
    return {**result, "review_sha256": digest(json_bytes(result))}


def _receipt(state):
    result = dict(state)
    if state["previous"]:
        result["rollback_sha256"] = digest(json_bytes(state))
    return result


def run(args):
    store = args.store.resolve()
    state = _status(store, getattr(args, "snapshot", None))
    if args.action == "status":
        return _receipt(state)
    if args.action in {"stage", "activate"}:
        project = args.project_root.resolve(strict=True)
        git_dirs = (p / ".git" for p in (store, *store.parents))
        if store.is_relative_to(project) or any(d.is_file() or (d / "HEAD").is_file() for d in git_dirs):
            raise RetrievalError("请将索引放在知识项目和 Git 仓库之外的私有目录")
        suites = {"business": load_suite(args.business_suite), "engineering": load_suite(args.engineering_suite)}
        if any(s["audience"] != a for a, s in suites.items()):
            raise RetrievalError("题集与目标受众不一致")
        corpus = _corpus(project)
        if args.action == "stage":
            return _review(store, state, _build(store, corpus), corpus, suites)
        saved = strict_json(args.report)
        key = saved["new"]["snapshot"]
        current = _review(store, state, key, corpus, suites)
        if json_bytes(saved) != json_bytes(current) or args.confirm != current["review_sha256"]:
            raise RetrievalError("比对报告已失效、被更改或未经确认，请重新比对")
        if current["gate_status"] != "passed":
            raise RetrievalError("候选索引评测未通过")
        return _receipt(_advance(store, state, key, corpus["identity"]["release_id"]))
    if args.action == "rollback":
        if not state["previous"] or args.confirm != _receipt(state)["rollback_sha256"]:
            raise RetrievalError("没有可回退的版本或回退确认已失效")
        with _open(store, state["previous"]) as (_, corpus):
            if corpus["identity"]["release_id"] != state["previous_release_id"]:
                raise RetrievalError("回退快照与切换记录不一致")
            return _receipt(_advance(store, state, state["previous"], state["previous_release_id"], rollback=True))
    key = args.snapshot if args.action == "source" else state["active"]
    if not key:
        raise RetrievalError("尚无已启用的索引")
    with _open(store, key) as (db, corpus):
        header = {**corpus["identity"], "snapshot": key, "audience": args.audience,
                  "unit_count": sum(_allowed(args.audience, u) for u in corpus["units"].values())}
        if args.action == "source":
            if args.path not in corpus["sources"] or (args.audience == "business" and not args.path.startswith("发布/业务版/")):
                raise RetrievalError("原文不在快照或超出受众")
            text = corpus["sources"][args.path]
            return {**header, "path": args.path, "sha256": digest(text.encode("utf-8")), "text": text}
        hits = []
        for rank, hit in enumerate(_rank(db, args.audience, args.query, args.top_k), 1):
            unit = corpus["units"][hit["unit_id"]]
            if not _allowed(args.audience, unit):
                raise RetrievalError("索引命中超出受众")
            hits.append({**_hit(unit), "rank": rank, "text": unit["body"]})
        return {**header, "query": args.query, "hits": hits, "answerability": "not_assessed"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("stage", "activate", "query", "source", "status", "rollback"):
        cmd = actions.add_parser(name)
        cmd.add_argument("--store", type=Path, required=True)
        if name in {"stage", "activate"}:
            cmd.add_argument("--project-root", type=Path, required=True)
            cmd.add_argument("--business-suite", type=Path, required=True)
            cmd.add_argument("--engineering-suite", type=Path, required=True)
        if name == "activate":
            cmd.add_argument("--report", type=Path, required=True)
        if name in {"activate", "rollback"}:
            cmd.add_argument("--confirm", required=True)
        if name in {"query", "source"}:
            cmd.add_argument("--audience", choices=AUDIENCES, required=True)
        if name == "query":
            cmd.add_argument("--query", required=True)
            cmd.add_argument("--top-k", type=int, default=3)
        if name == "source":
            cmd.add_argument("--snapshot", required=True)
            cmd.add_argument("--path", required=True)
    args = parser.parse_args()
    try:
        result = run(args)
    except (OSError, ValueError, sqlite3.Error, core.KnowledgeError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    print(json_bytes(result).decode("utf-8"), end="")
    return 1 if result.get("gate_status") == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
