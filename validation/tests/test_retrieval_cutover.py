from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import unquote

import test_knowledge as fixtures
from validation import retrieval_cutover as cutover
from validation.retrieval_model import RetrievalError, json_bytes


def case(query, required=(), forbidden=()):
    return {"case_id": query, "query": query, "top_k": 20,
            "expected_module_ids": ["example.order.query"], "expected_unit_ids": [],
            "required_phrases": list(required), "required_unknown_phrases": [],
            "forbidden_phrases": list(forbidden)}


def suite(audience, *cases):
    return {"schema_version": "0.1", "suite_id": "switch-" + audience,
            "audience": audience, "cases": list(cases)}


def publish(fixture, version):
    fixture.setUp()
    old = version == "v1"
    overview = "\n## 营业须知\n\n每日营业。\n"
    if old:
        overview += "\n## 预约窗口\n\n旧版交付：2 天。\n\n## 停用门店\n\n停售。\n"
    path = fixture.module / "模块概览.md"
    fixtures.write(path, path.read_text(encoding="utf-8") + overview)
    if not old:
        for name, code, days in (("技术实现.md", "A B", 2), ("接口与调用.md", "AB", 7)):
            path = fixture.module / name
            fixtures.write(path, path.read_text(encoding="utf-8")
                           + f"\n## 门店编码\n\n固定编号为 `{code}`。\n"
                           + "\n## 核销方式\n\n查看[具体时限](#具体时限)。\n"
                           + f"\n## 具体时限\n\n{days} 天。\n"
                           + ("\n## 预约窗口\n\n新版交付：7 天。\n" if days == 7 else ""))
    fixtures.finalize_fixture(fixture.project, "example.order.query")
    gate = fixture.root / "gate.json"
    gate.write_bytes(json_bytes(suite("business", case("营业须知", ["每日营业"]))))
    result = fixture.run_cli("publish", "--release-id", version, "--with-retrieval", "--retrieval-suite", str(gate))
    if result.returncode:
        raise AssertionError(result.stderr)
    return fixture.project


class CutoverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.projects = {}
        for version in ("v1", "v2"):
            fixture = fixtures.KnowledgeTests("test_publish_isolated_views_and_no_overwrite")
            cls.addClassCleanup(fixture.doCleanups)
            cls.projects[version] = publish(fixture, version)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = self.root / "index"
        self.biz = self.root / "business.json"
        self.eng = self.root / "engineering.json"
        self.report = self.root / "review.json"
        self.biz.write_bytes(json_bytes(suite("business", case("订单查询", ["每日营业"]))))
        self.eng.write_bytes(json_bytes(suite("engineering", case("预约窗口", ["2 天"]))))

    def cli(self, action, *args, version=None, rc=0):
        inputs = ("--project-root", self.projects[version], "--business-suite", self.biz,
                  "--engineering-suite", self.eng) if version else ()
        command = [sys.executable, "-B", "-m", "validation.retrieval_cutover",
                   action, "--store", self.store, *inputs, *args]
        result = subprocess.run(command, cwd=Path(__file__).resolve().parents[2], text=True, capture_output=True)
        self.assertEqual(result.returncode, rc, (command, result.stderr, result.stdout[:500]))
        if rc == 2:
            self.assertNotIn("Traceback", result.stderr)
            return result.stderr
        return json.loads(result.stdout)

    def activate(self, version, report, rc=0):
        self.report.write_bytes(json_bytes(report))
        return self.cli("activate", "--report", self.report, "--confirm", report["review_sha256"], version=version, rc=rc)

    def query(self, query, audience="business", rc=0):
        return self.cli("query", "--query", query, "--audience", audience, rc=rc)

    def first(self):
        report = self.cli("stage", version="v1")
        self.assertIsNone(report["old"])
        self.assertIn("尚无", self.query("预约窗口", rc=2))
        return self.activate("v1", report)

    def revised(self):
        self.eng.write_bytes(json_bytes(suite("engineering", case("预约窗口", ["7 天"], ["2 天"]),
                                              case("门店编码", ["`A B`", "`AB`"]), case("核销方式"),
                                              case("具体时限", ["2 天", "7 天"]))))
        return self.cli("stage", version="v2")

    def test_independent_processes_compare_switch_reopen_cite_and_rollback(self):
        start = self.first()
        before = self.query("预约窗口")
        self.assertEqual(before, self.query("预约窗口"))
        self.assertIn("2 天", before["hits"][0]["text"])
        self.assertIn("2 天", self.query("预约窗口", "engineering")["hits"][0]["text"])
        self.assertTrue(self.query("停用门店")["hits"])
        report = self.revised()
        self.assertEqual(before, self.query("预约窗口"))
        self.assertEqual(start, self.cli("status"))
        old, new = report["old"], report["new"]
        self.assertEqual((old["release_id"], new["release_id"]), ("v1", "v2"))
        left, right = [side["results"]["engineering"]["cases"][0] for side in (old, new)]
        self.assertEqual(left["missing_required_phrases"], ["7 天"])
        self.assertEqual(right["old_only_hits"], left["hits"])
        self.assertEqual(right["deleted_hits"], left["hits"])
        self.assertTrue(right["new_only_hits"])
        self.assertIn(left["hits"][0], report["removed_unit_ids_by_view"]["business"])
        self.assertIn(left["hits"][0], new["results"]["business"]["cases"][0]["deleted_hits"])
        path = before["hits"][0]["source_locations"][0]["path"]
        self.assertIn("曾启用", self.cli("source", "--snapshot", new["snapshot"], "--path", path,
                                        "--audience", "business", rc=2))
        live = self.activate("v2", report)
        self.assertEqual(live["previous"], start["active"])
        self.assertEqual((live["release_id"], live["previous_release_id"]), ("v2", "v1"))
        self.assertEqual(live["active"], new["snapshot"])
        self.assertEqual(self.query("预约窗口")["hits"], [])
        self.assertEqual(self.query("门店编码")["hits"], [])
        for audience in ("business", "engineering"):
            self.assertEqual(self.query("停用门店", audience)["hits"], [])
            self.assertTrue(self.query("营业须知", audience)["hits"])
        current, = self.query("预约窗口", "engineering")["hits"]
        self.assertIn("7 天", current["text"])
        self.assertNotIn("2 天", current["text"])
        archived = self.cli("source", "--snapshot", start["active"], "--path", path, "--audience", "business")
        self.assertEqual(archived["release_id"], "v1")
        self.assertIn("2 天", archived["text"])
        self.assertNotIn("2 天", self.cli("source", "--snapshot", live["active"], "--path", path,
                                        "--audience", "business")["text"])
        self.assertEqual(archived["sha256"], before["hits"][0]["source_locations"][0]["sha256"])
        self.assertIn("超出受众", self.cli("source", "--snapshot", live["active"], "--audience", "business",
                                          "--path", current["source_locations"][0]["path"], rc=2))
        for topic in ("门店编码", "核销方式"):
            hits = self.query(topic, "engineering")["hits"]
            self.assertEqual(len(hits), 2)
            for name, code, days in (("技术实现.md", "A B", 2), ("接口与调用.md", "AB", 7)):
                hit, = [h for h in hits if h["source_documents"][0].endswith(name)]
                loc, = hit["source_locations"]
                self.assertEqual(unquote(loc["href"]), loc["path"] + "#" + topic)
                if topic == "门店编码":
                    self.assertIn(f"`{code}`", hit["text"])
                else:
                    self.assertIn(name + "#具体时限", hit["text"])
                    source = self.cli("source", "--snapshot", live["active"], "--audience", "engineering", "--path", loc["path"])
                    self.assertIn(f"## 具体时限\n\n{days} 天。", source["text"])
        self.assertEqual(len(self.query("A B", "engineering")["hits"]), 1)
        self.assertEqual(len(self.query("AB", "engineering")["hits"]), 1)
        self.cli("rollback", "--confirm", "wrong", rc=2)
        self.assertEqual(live, self.cli("status"))
        self.cli("rollback", "--confirm", live["rollback_sha256"])
        self.assertEqual(self.query("预约窗口"), before)
        self.cli("rollback", "--confirm", live["rollback_sha256"], rc=2)
        self.assertIn("报告已失效", self.activate("v2", report, rc=2))

    def test_first_activation_can_retry_after_rolled_back_schema_but_not_with_unreadable_history(self):
        self.store.mkdir()
        review = self.cli("stage", version="v1")
        if os.name == "posix":
            snapshot = self.store / (review["new"]["snapshot"] + ".sqlite3")
            self.assertEqual(snapshot.stat().st_mode & 0o077, 0)
        history = self.store / "history.sqlite3"
        db = sqlite3.connect(history)
        try:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE history(generation INTEGER PRIMARY KEY)")
            db.rollback()
        finally:
            db.close()
        self.assertEqual(self.cli("status")["generation"], 0)
        self.cli("source", "--snapshot", review["new"]["snapshot"], "--audience", "business",
                 "--path", "发布/业务版/订单/订单查询/模块概览.md", rc=2)
        self.assertEqual(self.activate("v1", review)["release_id"], "v1")
        history.write_bytes(b"damaged history")
        self.cli("status", rc=2)
        self.cli("stage", version="v2", rc=2)
        self.assertEqual(history.read_bytes(), b"damaged history")

    def test_stage_rejects_in_project_or_versioned_storage(self):
        for store in (self.projects["v1"] / "private", self.root / "other-repo" / "cache"):
            if store.name == "cache":
                fixtures.write(store.parent / ".git" / "HEAD", "ref: refs/heads/main\n")
            self.store = store
            self.assertIn("私有目录", self.cli("stage", version="v1", rc=2))
            self.assertFalse(store.exists())

    def test_incomplete_candidate_leaves_index_bytes_and_results_untouched(self):
        state = self.first()
        before = self.query("预约窗口")
        files = {file.name: file.read_bytes() for file in self.store.iterdir()}

        def interrupt(db, corpus):
            db.execute("CREATE TABLE unfinished(body TEXT)")
            db.execute("INSERT INTO unfinished VALUES ('partial')")
            self.assertEqual(self.query("预约窗口"), before)
            raise sqlite3.OperationalError("interrupted")

        with patch.object(cutover, "_populate", side_effect=interrupt), self.assertRaises(sqlite3.OperationalError):
            cutover._build(self.store, cutover._corpus(self.projects["v2"]))
        self.assertEqual(files, {file.name: file.read_bytes() for file in self.store.iterdir()})
        self.assertEqual(state, self.cli("status"))
        self.assertEqual(self.query("预约窗口"), before)

    def test_failed_gate_wrong_audience_modified_report_stale_release_and_bad_bytes(self):
        state = self.first()
        failed = self.cli("stage", version="v2", rc=1)
        self.assertEqual(failed["gate_status"], "failed")
        self.assertIn("评测未通过", self.activate("v2", failed, rc=2))
        self.eng.write_bytes(self.biz.read_bytes())
        self.assertIn("受众", self.cli("stage", version="v2", rc=2))
        good = self.revised()
        self.assertIn("报告已失效", self.activate("v2", dict(good, gate_status="fake"), rc=2))
        self.assertIn("不一致", self.activate("v1", good, rc=2))
        self.biz.write_bytes(json_bytes(suite("business", case("营业须知"))))
        self.assertIn("报告已失效", self.activate("v2", good, rc=2))
        target = self.store / (good["new"]["snapshot"] + ".sqlite3")
        target.write_bytes(target.read_bytes()[:-1])
        self.assertIn("摘要", self.activate("v2", good, rc=2))
        self.assertEqual(state, self.cli("status"))
        self.assertEqual(self.query("预约窗口")["release_id"], "v1")

    def test_stale_writer_cannot_overwrite_a_switch_and_damaged_previous_is_not_activated(self):
        state = self.first()
        live = self.activate("v2", self.revised())
        with self.assertRaisesRegex(RetrievalError, "已变化"):
            cutover._advance(self.store, state, state["active"], "v1")
        previous = self.store / (live["previous"] + ".sqlite3")
        previous.write_bytes(b"damaged")
        self.assertIn("摘要", self.cli("rollback", "--confirm", live["rollback_sha256"], rc=2))
        self.assertEqual(live, self.cli("status"))
        self.assertEqual(self.query("预约窗口", "engineering")["release_id"], "v2")
