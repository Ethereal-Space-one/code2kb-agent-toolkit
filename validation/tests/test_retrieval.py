from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import test_knowledge as fixtures

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import knowledge as core
from retrieval_evaluate import diagnose_context, evaluate_data, load_suite
from retrieval_build import build_in_release, coverage_report, index_sections, metadata_candidates, prepare_content
from retrieval_model import RetrievalError, digest, json_bytes, read_unit
from retrieval_profile import compare
from retrieval_query import source_locations


def suite(*, required=None, unknown=None, forbidden=None):
    return {
        "schema_version": "0.1", "suite_id": "public-test", "audience": "business",
        "cases": [{
            "case_id": "order-explanation", "query": "用户能看到什么操作说明",
            "expected_module_ids": ["example.order.query"], "expected_unit_ids": [],
            "required_phrases": required if required is not None else ["这是用户能看到的操作说明"],
            "required_unknown_phrases": unknown or [], "forbidden_phrases": forbidden or ["METHOD-001"],
            "top_k": 3,
        }],
    }


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.KnowledgeTests("test_publish_isolated_views_and_no_overwrite")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.project = self.fixture.project
        self.suite_path = self.project / "test-suite.json"
        fixtures.write(self.suite_path, json.dumps(suite(), ensure_ascii=False))

    def publish(self):
        result = self.fixture.run_cli("publish", "--release-id", "retrieval-test")
        self.assertEqual(result.returncode, 0, result.stderr)

    def build(self):
        result = self.fixture.run_cli("retrieval-build", "--release-id", "retrieval-test")
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.project / "发布"

    def test_exact_retrieval_preserves_values_link_targets_and_sources(self):
        from urllib.parse import unquote

        files = (("技术实现.md", "两天", "A B"), ("接口与调用.md", "七天", "AB"))
        for filename, days, code in files:
            path = self.fixture.module / filename
            prefix = "./" if days == "两天" else ""
            fixtures.write(path, path.read_text(encoding="utf-8") +
                           f"\n## 门店编码\n\n固定编号为 `{code}`。\n\n"
                           "## 核销方式\n\n查看[具体时限](#具体时限)。\n\n"
                           f"## 具体时限\n\n{days}。\n\n"
                           "## 预约规则\n\n无需预约。\n\n"
                           "## 统一算式\n\n`[1, 5]` 与 `[示例](技术实现.md#具体时限)`。\n\n"
                           f"## 统一说明\n\n[同一依据]({prefix}技术实现.md#具体时限)。\n")
        path = self.fixture.module / "方法与源码.md"
        fixtures.write(path, path.read_text(encoding="utf-8") +
                       "\n## 门店甲的固定代码\n\n逐字使用 `A B`。\n\n## 门店乙的固定代码\n\n逐字使用 `AB`。\n")
        fixtures.finalize_fixture(self.project, "example.order.query")
        self.publish()
        self.build()
        for args in (("audit-release",),
                     ("retrieval-evaluate", "--release-id", "retrieval-test", "--suite", str(self.suite_path)),
                     ("retrieval-audit", "--release-id", "retrieval-test")):
            result = self.fixture.run_cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)

        def query(topic):
            result = self.fixture.run_cli("retrieval-query", "--audience", "engineering", "--query", topic)
            self.assertEqual(result.returncode, 0, result.stderr)
            hits = json.loads(result.stdout)["hits"]
            self.assertEqual(hits[0]["topic"], topic)
            return [hit for hit in hits if hit["topic"] == topic]

        directory = "发布/研发版/订单/订单查询/"
        for store, code in (("甲", "A B"), ("乙", "AB")):
            with self.subTest(store=store):
                topic = f"门店{store}的固定代码"
                hit, = query(topic)
                self.assertIn(f"逐字使用 `{code}`。", hit["text"])
                self.assertEqual(unquote(hit["source_locations"][0]["href"]), directory + "方法与源码.md#" + topic)
        for topic in ("门店编码", "核销方式"):
            with self.subTest(topic=topic):
                hits = query(topic)
                self.assertCountEqual([h["source_paths"] for h in hits], [[directory + name] for name, _, _ in files])
                for name, days, code in files:
                    hit = next(h for h in hits if h["source_paths"] == [directory + name])
                    self.assertEqual(unquote(hit["source_locations"][0]["href"]), directory + name + "#" + topic)
                    if topic == "门店编码":
                        self.assertIn(f"固定编号为 `{code}`。", hit["text"])
                    else:
                        link = hit["text"].split("[具体时限](")[1].split(")")[0]
                        target, anchor = link.split("#")
                        path = (self.project / hit["unit_path"]).parent / target
                        self.assertEqual(path.resolve(), self.project.resolve() / directory / name)
                        self.assertIn(f"## {anchor}\n\n{days}。", path.read_text(encoding="utf-8"))
        for topic, answer in (("预约规则", "无需预约。"), ("统一算式", "`[1, 5]` 与 `[示例](技术实现.md#具体时限)`。"),
                              ("统一说明", "技术实现.md#具体时限")):
            with self.subTest(topic=topic):
                hit, = query(topic)
                self.assertEqual(hit["text"].count(answer), 1)
                self.assertEqual(hit["source_paths"], [directory + name for name, _, _ in files])

    def test_evaluation_distinguishes_literals_but_still_fails_exact_duplicates(self):
        root = Path(__file__).resolve().parents[2] / "conformance/retrieval/units/business-order.md"
        meta, body = read_unit(root)
        check = suite(required=[])
        check["cases"][0].update(query="code", expected_module_ids=[meta["module_id"]])
        for other, duplicates in (("AB", 0), ("A B", 1)):
            with self.subTest(other=other):
                units = {
                    key: {"meta": dict(meta, unit_id=key, source_documents=key + ".md"),
                          "body": f"code: `{value}` `x < 5` `[1, 5]` [同址](../../../业务版/说明.md)\n" + body}
                    for key, value in (("first", "A B"), ("second", other))
                }
                row = evaluate_data(check, units, None, "sample")["cases"][0]
                self.assertEqual(row["duplicate_hits"], duplicates)
                self.assertEqual(row.get("duplicate_unit_groups", []), [["first", "second"]] if duplicates else [])
                self.assertEqual(row["passed"], not duplicates)

    def test_ambiguous_links_are_not_shared_between_sources(self):
        for content in ("[参考](missing.md)", "[参考][说明]", "[参考]", "![图](图.png)",
                        '<a href="#说明">参考</a>', '<img src="图.png">', "[参考](<>)"):
            with self.subTest(content=content):
                for name in ("技术实现.md", "接口与调用.md"):
                    source = self.fixture.module / name
                    self.assertEqual(prepare_content(content, source, self.project), (content, source))

    def test_link_syntax_in_code_is_literal(self):
        source = self.fixture.module / "技术实现.md"
        for content in ("`x < 5`", "`[1, 5]`", "`[示例](#说明)`", "```md\n[示例](#说明)\n```", "~~~\nx < 5\n~~~"):
            self.assertEqual(prepare_content(content, source, self.project), (content, None))

    def test_link_labels_and_titles_survive_target_normalization(self):
        source = self.fixture.module / "技术实现.md"
        for title in ("甲", "乙"):
            content = f'[额度 < 100](./技术实现.md#说明 "{title}")'
            release = self.project / "发布"
            published = release / "研发版" / source.name
            fixtures.write(published, "## 说明")
            rewritten, scope = prepare_content(content, published, release / "检索版/研发")
            self.assertIsNone(scope)
            self.assertIn("[额度 < 100](", rewritten)
            self.assertTrue(rewritten.endswith(f'技术实现.md#说明 "{title}")'))

    def test_angle_bracket_link_survives_publication_and_retrieval(self):
        overview = self.fixture.module / "模块概览.md"
        fixtures.write(overview, overview.read_text(encoding="utf-8") + "\n[范围](<功能与范围.md>)\n[回到说明](<#说明>)\n[当前](<>)\n")
        fixtures.finalize_fixture(self.project, "example.order.query")
        self.publish()
        release = self.build()
        units = [path.read_text(encoding="utf-8") for path in (release / "检索版").rglob("*.md")]
        self.assertTrue(any("[范围](<" in body for body in units))
        self.assertTrue(any("[回到说明](<" in body and "模块概览.md#说明>)" in body for body in units))
        for args in (("audit-release",),
                     ("retrieval-evaluate", "--release-id", "retrieval-test", "--suite", str(self.suite_path)),
                     ("retrieval-audit", "--release-id", "retrieval-test")):
            result = self.fixture.run_cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_business_unit_build_rejects_source_repository_url(self):
        self.publish()
        release = self.project / "发布"
        local = "订单/订单查询/模块概览.md"
        overview = release / "业务版" / local
        fixtures.write(overview, overview.read_text(encoding="utf-8") + "\n[参考](https://git.example.com/team/repo/blob/main/README.md)\n")
        registry_path = release / "版本清单/retrieval-test.json"
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
        registry["views"]["business"]["files"][local] = core.digest(overview.read_bytes())
        fixtures.write(registry_path, json.dumps(registry, ensure_ascii=False, indent=2) + "\n")
        pointer_path = release / "当前版本.json"
        pointer = json.loads(pointer_path.read_text(encoding="utf-8"))
        pointer["registry_sha256"] = core.digest(registry_path.read_bytes())
        fixtures.write(pointer_path, json.dumps(pointer, ensure_ascii=False, indent=2) + "\n")
        result = self.fixture.run_cli("retrieval-build", "--release-id", "retrieval-test")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("源码仓库链接", result.stderr)
        self.assertFalse((release / "检索版").exists())

    def test_build_is_deterministic_and_requires_evaluation(self):
        self.publish()
        self.assertFalse((self.project / "发布/检索版").exists())
        release = self.build()
        manifest_path = release / "检索清单/retrieval-test.json"
        first = manifest_path.read_bytes()
        self.assertFalse((release / "当前检索版本.json").exists())
        self.assertNotEqual(self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test").returncode, 0)
        import shutil
        shutil.rmtree(release / "检索版")
        shutil.rmtree(release / "检索索引")
        shutil.rmtree(release / "检索清单")
        self.build()
        self.assertEqual(first, manifest_path.read_bytes())

    def test_evaluate_and_audit_tampering(self):
        self.publish()
        release = self.build()
        result = self.fixture.run_cli("retrieval-evaluate", "--release-id", "retrieval-test", "--suite", str(self.suite_path))
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["schema_version"], "0.2")
        summary = report["summary"]
        self.assertEqual((summary["module_mrr"], summary["unit_mrr"]), (1.0, None))
        self.assertEqual((summary["module_recall_at_k"], summary["module_case_count"]), (1.0, 1))
        self.assertEqual((summary["unit_recall_at_k"], summary["unit_case_count"]), (None, 0))
        self.assertEqual((summary["required_phrase_coverage"], summary["required_phrase_count"]), (1.0, 1))
        self.assertEqual((summary["unknown_phrase_coverage"], summary["unknown_phrase_count"]), (None, 0))
        self.assertEqual(self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test").returncode, 0)
        markdown = release / "检索评测/retrieval-test.md"
        rendered = markdown.read_text(encoding="utf-8")
        self.assertIn("模块 MRR 1.000", rendered)
        self.assertIn("目标单元 MRR 未标注", rendered)
        self.assertIn("首个预期模块排名 1", rendered)
        self.assertIn("首个目标单元排名 未标注", rendered)
        self.assertIn("目标单元召回率 未测（0 道标注题）", rendered)
        self.assertIn("未知边界覆盖率 未测（0 条标注短语）", rendered)
        original_markdown = markdown.read_bytes()
        markdown.write_bytes(original_markdown + b" ")
        self.assertIn("Markdown 报告", self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test").stderr)
        markdown.write_bytes(original_markdown)
        manifest = json.loads((release / "检索清单/retrieval-test.json").read_text())
        first = manifest["units"][0]["path"]
        path = self.project / first
        path.write_text(path.read_text() + "\n篡改\n", encoding="utf-8")
        self.assertIn("被增删改", self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test").stderr)

    def test_query_reads_only_audited_current_evidence(self):
        self.publish()
        release = self.build()
        query_args = ("retrieval-query", "--query", "订单查询失败时会怎样")
        self.assertNotEqual(self.fixture.run_cli(*query_args).returncode, 0)
        self.assertEqual(self.fixture.run_cli("retrieval-evaluate", "--release-id", "retrieval-test", "--suite", str(self.suite_path)).returncode, 0)
        result = self.fixture.run_cli(*query_args)
        self.assertEqual(result.returncode, 0, result.stderr)
        response = json.loads(result.stdout)
        self.assertEqual(response["release_id"], "retrieval-test")
        self.assertEqual(response["answerability"], "not_assessed")
        self.assertEqual(response["audience"], "business")
        scope = response["evaluation_scope"]
        self.assertEqual(scope["status"], "matching_scope")
        self.assertEqual(scope["saved_retriever_kind"], "local")
        self.assertEqual(scope["saved_audience"], "business")
        self.assertEqual(scope["saved_gate_status"], "passed")
        self.assertTrue(response["hits"])
        for hit in response["hits"]:
            self.assertEqual(hit["audience"], "business")
            self.assertTrue((self.project / hit["unit_path"]).is_file())
            self.assertTrue(all((self.project / path).is_file() for path in hit["source_paths"]))
            self.assertTrue(all(path.startswith("发布/业务版/") for path in hit["source_paths"]))
            self.assertEqual(hit["source_paths"], [location["path"] for location in hit["source_locations"]])
        self.assertTrue(any(location["heading"] == "说明" and location["href"].endswith("#%E8%AF%B4%E6%98%8E")
                            for hit in response["hits"] for location in hit["source_locations"]))
        engineering = self.fixture.run_cli("retrieval-query", "--query", "METHOD-001", "--audience", "engineering")
        self.assertEqual(engineering.returncode, 0, engineering.stderr)
        other = json.loads(engineering.stdout)["evaluation_scope"]
        self.assertEqual(other["status"], "different_scope")
        self.assertEqual(other["corpus_sha256"], scope["corpus_sha256"])
        self.assertTrue(other["retriever_matches"])
        self.assertTrue(any(hit["audience"] == "engineering" for hit in json.loads(engineering.stdout)["hits"]))
        self.assertNotEqual(self.fixture.run_cli(*query_args, "--top-k", "21").returncode, 0)
        unit_path = self.project / response["hits"][0]["unit_path"]
        unit_path.write_text(unit_path.read_text(encoding="utf-8") + "\n改动\n", encoding="utf-8")
        self.assertNotEqual(self.fixture.run_cli(*query_args).returncode, 0)

    def test_source_locations_verify_each_file_and_fall_back_for_ambiguous_headings(self):
        sources = {
            "Sales/Order lookup/常见问答.md": "## Q: Can I look up any order?\n\nThis is the lookup rule.\n",
            "Sales/Order lookup/规则与限制.md": "## 查询限制：\n\nThis is the exception.\n",
            "Sales/Order lookup/功能与范围.md": "## 范围说明\n\nA.\n\n## 范围说明？\n\nB.\n",
        }
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp).resolve()
            hashes = {}
            for source, body in sources.items():
                path = project / "发布" / "业务版" / source
                fixtures.write(path, f"---\nmodule_id: example.order.query\n---\n\n{body}")
                hashes[source] = digest(path.read_bytes())
            faq, rules, scope = sources
            unit = {
                "entry": {"source_documents": list(sources)},
                "meta": {"source_headings": "Q: Can I look up any order? | 查询限制 | 范围说明"},
                "body": f"# Order lookup\n\n## Sources\n\n- {faq} · Q: Can I look up any order?\n"
                        f"- {rules} · 查询限制\n- {scope} · 范围说明\n",
            }
            locations = source_locations(project, "业务版", unit, hashes, {}, core)
            self.assertEqual([location["heading"] for location in locations], ["Q: Can I look up any order?", "查询限制：", None])
            self.assertTrue(locations[0]["href"].endswith("#q-can-i-look-up-any-order"))
            self.assertIn("/Sales/Order%20lookup/", locations[0]["href"])
            self.assertTrue(locations[1]["href"].endswith("#%E6%9F%A5%E8%AF%A2%E9%99%90%E5%88%B6"))
            self.assertNotIn("#", locations[2]["href"])
            unit["body"] = unit["body"].replace(f"- {rules} · 查询限制", f"- {rules} · 查询限制 | 范围说明")
            self.assertIsNone(source_locations(project, "业务版", unit, hashes, {}, core)[1]["heading"])

    def test_context_diagnostics_distinguish_retrieval_and_assembly_without_writing(self):
        overview = self.fixture.module / "模块概览.md"
        fixtures.write(overview, overview.read_text(encoding="utf-8") + "\n## 查询说明\n\n这是另一条业务说明。\n")
        fixtures.finalize_fixture(self.project, "example.order.query")
        self.publish()
        release = self.build()
        manifest = json.loads((release / "检索清单/retrieval-test.json").read_text(encoding="utf-8"))
        unit = next(item for item in manifest["units"] if item["audience"] == "business"
                    and "这是用户能看到的操作说明" in read_unit(self.project / item["path"])[1])
        target = unit["unit_id"]
        other = next(item["unit_id"] for item in manifest["units"] if item["audience"] == "business" and item != unit)
        check = suite(unknown=["示例尚未验证"])
        case = dict(check["cases"][0], expected_unit_ids=[target], top_k=1)
        check["cases"] = [dict(case, case_id=case_id) for case_id in ("no-hit", "trimmed", "full")]
        fixtures.write(self.suite_path, json.dumps(check, ensure_ascii=False))
        results_path = self.project / "external.json"
        contexts_path = self.project / "contexts.json"
        results = {
            "schema_version": "0.1", "suite_id": check["suite_id"], "retriever_id": "offline-fixture",
            "corpus_sha256": digest(json_bytes(manifest["views"])),
            "cases": {"no-hit": [], "trimmed": [{"unit_id": other, "score": 1}, {"unit_id": target, "score": 0.5}],
                      "full": [{"unit_id": target, "score": 1}]},
        }
        contexts = {
            "no-hit": [], "trimmed": [{"unit_id": target, "text": "这是用户能看到的"}],
            "full": [{"unit_id": target, "text": "这是用户能看到的操作说明"}],
        }
        fixtures.write(results_path, json.dumps(results, ensure_ascii=False))
        fixtures.write(contexts_path, json.dumps(contexts, ensure_ascii=False))
        before = {path: digest(path.read_bytes()) for path in release.rglob("*") if path.is_file()}
        args = ("retrieval-diagnose-context", "--release-id", "retrieval-test", "--suite", str(self.suite_path),
                "--results", str(results_path), "--contexts", str(contexts_path))
        result = self.fixture.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {row["case_id"]: row for row in json.loads(result.stdout)["cases"]}
        self.assertEqual(rows["no-hit"]["missing_at_retrieval"]["unit_ids"], [target])
        self.assertEqual(rows["no-hit"]["lost_during_assembly"]["unit_ids"], [])
        self.assertEqual(rows["trimmed"]["retrieved_unit_ids"], [other, target])
        self.assertEqual(rows["trimmed"]["context_unit_ids"], [target])
        self.assertEqual(rows["trimmed"]["missing_at_retrieval"]["required_phrases"], [])
        self.assertEqual(rows["trimmed"]["lost_during_assembly"]["required_phrases"], case["required_phrases"])
        self.assertEqual(rows["trimmed"]["missing_at_retrieval"]["required_unknown_phrases"], case["required_unknown_phrases"])
        self.assertFalse(any(rows["full"]["lost_during_assembly"].values()))
        contexts["trimmed"] = []
        fixtures.write(contexts_path, json.dumps(contexts, ensure_ascii=False))
        result = self.fixture.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["cases"][1]["lost_during_assembly"]["unit_ids"], [target])
        contexts["trimmed"] = [{"unit_id": target, "text": "这里的文字不来自任何已召回单元"}]
        fixtures.write(contexts_path, json.dumps(contexts, ensure_ascii=False))
        result = self.fixture.run_cli(*args)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("不属于本题已召回单元的原文", result.stderr)
        results["cases"]["trimmed"].append({
            "unit_id": next(item["unit_id"] for item in manifest["units"] if item["audience"] == "engineering"),
            "score": 0,
        })
        fixtures.write(results_path, json.dumps(results, ensure_ascii=False))
        result = self.fixture.run_cli(*args)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("超出受众范围", result.stderr)
        after = {path: digest(path.read_bytes()) for path in release.rglob("*") if path.is_file()}
        self.assertEqual(before, after)

    def test_replay_card_separates_missing_excerpt_coverage_and_answer_review(self):
        self.publish()
        release = self.build()
        manifest_path = release / "检索清单/retrieval-test.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        target_entry, body = next(
            (entry, read_unit(self.project / entry["path"])[1])
            for entry in manifest["units"]
            if entry["audience"] == "business"
            and "这是用户能看到的操作说明" in read_unit(self.project / entry["path"])[1]
        )
        target = target_entry["unit_id"]
        phrase, partial = "这是用户能看到的操作说明", "这是用户能看到的"
        check = suite(unknown=["未知边界没有记录"])
        case = dict(check["cases"][0], expected_unit_ids=[target], query="PRIVATE-SAMPLE-QUESTION")
        check["cases"] = [dict(case, case_id=key) for key in ("partial", "absent", "full", "not-retrieved")]
        fixtures.write(self.suite_path, json.dumps(check, ensure_ascii=False))
        results_path, contexts_path = self.project / "results.json", self.project / "contexts.json"
        results = {"schema_version": "0.1", "suite_id": check["suite_id"], "retriever_id": "fixture",
                   "corpus_sha256": digest(json_bytes(manifest["views"])),
                   "cases": {key: [{"unit_id": target, "score": 1}] for key in ("partial", "absent", "full")}}
        results["cases"]["not-retrieved"] = []
        original = {"partial": [{"unit_id": target, "text": partial}], "absent": [],
                    "full": [{"unit_id": target, "text": body}], "not-retrieved": []}
        fixtures.write(results_path, json.dumps(results, ensure_ascii=False))
        fixtures.write(contexts_path, json.dumps(original, ensure_ascii=False))
        before = {path: digest(path.read_bytes()) for path in release.rglob("*") if path.is_file()}
        args = ("retrieval-diagnose-context", "--release-id", "retrieval-test", "--suite", str(self.suite_path),
                "--results", str(results_path), "--contexts", str(contexts_path))

        def get(key, *extra):
            result = self.fixture.run_cli(*args, "--card", key, "--output", "json", *extra)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return json.loads(result.stdout)["result"]

        record = get("partial")
        self.assertNotIn("question", record)
        self.assertEqual(record["counts"], {"retrieved_units": 1, "recorded_context_units": 1, "recorded_excerpts": 1})
        self.assertEqual(record["retrieved"][0]["recorded_context"], "excerpts_only")
        self.assertTrue(record["retrieved"][0]["source_locations"][0]["path"].startswith("发布/业务版/"))
        self.assertEqual(record["recorded_excerpts"],
                         [{"unit_id": target, "code_points": len(partial), "sha256": digest(partial.encode())}])
        required = {"marker_id": "required-1", "position": 1, "sha256": digest(phrase.encode())}
        unknown = {"marker_id": "unknown-1", "position": 1, "sha256": digest("未知边界没有记录".encode())}
        self.assertEqual(record["lost_during_assembly"]["required_phrases"], [required])
        self.assertEqual(record["missing_at_retrieval"]["required_unknown_phrases"], [unknown])
        self.assertEqual(record["identity"]["retrieval_manifest_sha256"], digest(manifest_path.read_bytes()))
        self.assertEqual(record["identity"]["normalized_input_sha256"]["contexts"], digest(json_bytes(original)))
        self.assertEqual(record["validation"]["saved_retrieval_gate_status"], "unevaluated")
        self.assertEqual(record["validation"]["evaluation_scope"]["status"], "unevaluated")
        self.assertEqual(record["validation"]["snapshot_audit"], "passed")
        self.assertEqual(record["validation"]["answer_review_status"], "not_assessed")
        self.assertEqual(record["validation"]["evidence_status"], "gaps_found")
        markdown = self.fixture.run_cli(*args, "--card", "partial", "--card-language", "en").stdout
        self.assertIn("gaps found", markdown)
        self.assertIn("Final answer: not assessed", markdown)
        self.assertIn("none spans the full unit", markdown)
        self.assertNotIn("PRIVATE-SAMPLE-QUESTION", markdown)
        self.assertNotIn("未知边界没有记录", markdown)
        self.assertIn("Required unknowns #1", markdown)
        self.assertNotIn("\n" + partial + "\n", markdown)
        explicit = self.fixture.run_cli(*args, "--card", "partial", "--include-excerpts").stdout
        self.assertIn("\n```\n" + partial + "\n```", explicit)
        self.assertNotIn("PRIVATE-SAMPLE-QUESTION", explicit)
        self.assertIn("未知边界没有记录", explicit)
        local_record = get("partial", "--include-excerpts")
        self.assertEqual(local_record["recorded_excerpts"][0]["text"], partial)
        self.assertEqual(local_record["missing_at_retrieval"]["required_unknown_phrases"], [
            {**unknown, "text": "未知边界没有记录"},
        ])
        self.assertEqual(get("absent")["retrieved"][0]["recorded_context"], "no_excerpt_recorded")
        self.assertEqual(get("absent")["counts"]["recorded_excerpts"], 0)
        self.assertEqual(get("full")["retrieved"][0]["recorded_context"], "full_unit_as_one_excerpt")
        self.assertEqual(get("full")["lost_during_assembly"]["required_phrases"], [])
        self.assertEqual(get("not-retrieved")["missing_at_retrieval"]["required_phrases"], [required])
        self.assertEqual(get("not-retrieved")["lost_during_assembly"]["required_phrases"], [])
        # Missing capture is not the same as a recorded empty context; other rows must also validate.
        invalid_contexts = {key: value for key, value in original.items() if key != "absent"}
        fixtures.write(contexts_path, json.dumps(invalid_contexts, ensure_ascii=False))
        attempt = self.fixture.run_cli(*args, "--card", "partial")
        self.assertNotEqual(attempt.returncode, 0)
        self.assertIn("不匹配", attempt.stderr)
        self.assertFalse(attempt.stdout)
        forged = {**original, "partial": [{"unit_id": target, "text": "NOT FROM THIS UNIT"}]}
        fixtures.write(contexts_path, json.dumps(forged, ensure_ascii=False))
        attempt = self.fixture.run_cli(*args, "--card", "partial")
        self.assertNotEqual(attempt.returncode, 0)
        self.assertIn("不属于本题已召回单元的原文", attempt.stderr)
        self.assertFalse(attempt.stdout)
        fixtures.write(contexts_path, json.dumps(original, ensure_ascii=False))
        stale_results = dict(results, corpus_sha256="0" * 64)
        fixtures.write(results_path, json.dumps(stale_results, ensure_ascii=False))
        attempt = self.fixture.run_cli(*args, "--card", "partial")
        self.assertNotEqual(attempt.returncode, 0)
        self.assertIn("语料摘要不匹配", attempt.stderr)
        self.assertFalse(attempt.stdout)
        fixtures.write(results_path, json.dumps(results, ensure_ascii=False))
        self.assertNotEqual(self.fixture.run_cli(*args, "--card", "nonexistent").returncode, 0)
        self.assertEqual(before, {path: digest(path.read_bytes()) for path in release.rglob("*") if path.is_file()})
        # Matching captured text alone must not override a changed source in the base release.
        source = self.project / record["retrieved"][0]["source_locations"][0]["path"]
        source.write_text(source.read_text(encoding="utf-8") + "\nTAMPER_FIXTURE\n", encoding="utf-8")
        attempt = self.fixture.run_cli(*args, "--card", "partial")
        self.assertNotEqual(attempt.returncode, 0)
        self.assertIn("发布目录内容已被修改", attempt.stderr)
        self.assertFalse(attempt.stdout)

    def test_same_unit_phrases_do_not_combine_different_rules_or_change_the_gate(self):
        root = Path(__file__).resolve().parents[2] / "conformance/retrieval/units/business-order.md"
        meta, body = read_unit(root)
        words = ["正减重", "读取原大端", "结果6.4"]
        check = suite(required=words)
        case = check["cases"][0]
        case.update(query="公式", expected_module_ids=[meta["module_id"]], same_unit_phrases=[words])
        texts = {"first": "公式 正减重 读取原大端 结果6", "second": "公式 另一规则 结果6.4",
                 "third": "公式 正减重 读取原大端 结果6.4"}
        units = {uid: {"meta": dict(meta, unit_id=uid), "body": text + "\n" + body}
                 for uid, text in texts.items()}
        external = {"schema_version": "0.1", "suite_id": check["suite_id"], "retriever_id": "test",
                    "corpus_sha256": "sample", "cases": {case["case_id"]: []}}
        hits = external["cases"][case["case_id"]]
        contexts = {case["case_id"]: []}

        def diagnosed():
            return diagnose_context(check, units, external, contexts, "sample", meta["release_id"])["cases"][0]

        for uid in ("first", "second"):
            hits.append({"unit_id": uid, "score": 1})
            contexts[case["case_id"]].append({"unit_id": uid, "text": texts[uid]})
        initial = evaluate_data(check, units, external, "sample")
        self.assertEqual(initial["gate_status"], "passed")
        self.assertEqual(initial["cases"][0]["binding_diagnostic"], "missing_at_retrieval")
        self.assertEqual(diagnosed()["same_unit_checks"][0]["status"], "missing_at_retrieval")
        hits.append({"unit_id": "third", "score": 1})
        row = evaluate_data(check, units, external, "sample")["cases"][0]
        self.assertEqual(row["binding_diagnostic"], "context_not_assessed")
        self.assertIsNone(row["same_unit_checks"][0]["recorded_unit_ids"])
        self.assertEqual(diagnosed()["same_unit_checks"][0]["status"], "lost_during_assembly")
        contexts[case["case_id"]].extend({"unit_id": "third", "text": text} for text in words)
        self.assertEqual(diagnosed()["same_unit_checks"][0]["recorded_unit_ids"], ["third"])
        case["expected_unit_ids"] = ["first"]
        self.assertEqual(diagnosed()["same_unit_checks"][0]["status"], "missing_at_retrieval")
        for invalid in (None, [], [words[:1]], [words, words[::-1]], [["正减重", "未标注"]], [[[], "正减重"]]):
            with self.subTest(invalid=invalid), self.assertRaises(RetrievalError):
                case["same_unit_phrases"] = invalid
                fixtures.write(self.suite_path, json.dumps(check))
                load_suite(self.suite_path)

    def test_recorded_binding_excludes_footers_and_reports_ambiguous_offsets(self):
        root = Path(__file__).resolve().parents[2] / "conformance/retrieval/units/business-order.md"
        meta, original = read_unit(root)
        uid = meta["unit_id"]
        intro = "订单查询返回："
        words = ["订单查询", "返回"]
        check = suite(required=words)
        case = check["cases"][0]
        case.update(expected_unit_ids=[uid], same_unit_phrases=[words])
        external = {"schema_version": "0.1", "suite_id": check["suite_id"], "retriever_id": "test",
                    "corpus_sha256": "sample", "cases": {case["case_id"]: [{"unit_id": uid, "score": 1}]}}
        for label in ("出处", "Sources"):
            footer = original.split("## 出处")[1].strip()
            body = intro + original.replace("## 出处", "## " + label)
            units = {uid: {"meta": meta, "body": body}}
            for text, expected in ((footer, "lost_during_assembly"), ("订单查询返回", "ambiguous_location"),
                                   ("仍不能确定。" + body.split("仍不能确定。")[1], "lost_during_assembly"),
                                   (intro, "recorded"), (body, "recorded")):
                with self.subTest(label=label, text=text):
                    contexts = {case["case_id"]: [{"unit_id": uid, "text": text}]}
                    row = diagnose_context(check, units, external, contexts, "sample", meta["release_id"])["cases"][0]
                    binding = row["same_unit_checks"][0]
                    self.assertEqual(binding["status"], expected)
                    self.assertEqual(binding["recorded_unit_ids"], [uid] if expected == "recorded" else [])
                    self.assertEqual(binding.get("ambiguous_unit_ids", []), [uid] if expected == "ambiguous_location" else [])

    def test_cli_reports_external_scope_conflicts_and_binding_without_disclosing_markers(self):
        self.publish()
        release = self.build()
        manifest = json.loads((release / "检索清单/retrieval-test.json").read_text(encoding="utf-8"))
        words = ["这是用户能看到的", "操作说明"]
        phrase = "".join(words)
        uid = next(item["unit_id"] for item in manifest["units"] if item["audience"] == "business"
                   and phrase in read_unit(self.project / item["path"])[1])
        check = suite(required=words)
        case = check["cases"][0]
        case.update(expected_unit_ids=[uid], same_unit_phrases=[words])
        fixtures.write(self.suite_path, json.dumps(check))
        results_path, contexts_path = self.project / "results.json", self.project / "contexts.json"
        results = {"schema_version": "0.1", "suite_id": check["suite_id"], "retriever_id": "lexical-v1",
                   "corpus_sha256": digest(json_bytes(manifest["views"])),
                   "cases": {case["case_id"]: [{"unit_id": uid, "score": 1}]}}
        fixtures.write(results_path, json.dumps(results))
        args = ("--release-id", "retrieval-test", "--suite", str(self.suite_path), "--results", str(results_path))
        result = self.fixture.run_cli("retrieval-evaluate", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["cases"][0]["binding_diagnostic"], "context_not_assessed")
        markdown = (release / "检索评测/retrieval-test.md").read_text(encoding="utf-8")
        self.assertIn("不计入门禁", markdown)
        self.assertIn(results["corpus_sha256"], markdown)
        query = self.fixture.run_cli("retrieval-query", "--query", "操作说明")
        self.assertEqual(query.returncode, 0, query.stderr)
        scope = json.loads(query.stdout)["evaluation_scope"]
        self.assertEqual(scope["status"], "different_scope")
        self.assertFalse(scope["retriever_matches"])
        self.assertEqual(scope["saved_retriever_kind"], "external")
        case["forbidden_phrases"] = [phrase]
        fixtures.write(self.suite_path, json.dumps(check))
        args = ("retrieval-diagnose-context", *args, "--contexts", str(contexts_path), "--card", case["case_id"])
        for excerpt, status in [(words[0], "lost_during_assembly"), (phrase, "recorded")]:
            fixtures.write(contexts_path, json.dumps({case["case_id"]: [{"unit_id": uid, "text": excerpt}]}))
            result = self.fixture.run_cli(*args, "--output", "json")
            self.assertEqual(result.returncode, 0, result.stderr)
            card = json.loads(result.stdout)["result"]
            self.assertEqual(card["validation"]["evaluation_scope"]["status"], "matching_scope")
            self.assertEqual(card["validation"]["evidence_status"], "gaps_found" if excerpt != phrase else "issues_found")
            self.assertEqual(card["same_unit_checks"][0]["status"], status)
            self.assertEqual(card["forbidden_at_retrieval"][0]["marker_id"], "forbidden-1")
            self.assertEqual(len(card["forbidden_in_context"]), int(excerpt == phrase))
            self.assertNotIn(phrase, result.stdout)
            rendered = self.fixture.run_cli(*args, "--card-language", "en")
            self.assertEqual(rendered.returncode, 0, rendered.stderr)
            self.assertIn("Forbidden in retrieval #1", rendered.stdout)
            self.assertNotIn(phrase, rendered.stdout)
            self.assertIn("not a verdict", rendered.stdout)
        with_text = self.fixture.run_cli(*args, "--include-excerpts")
        self.assertIn("上下文命中禁止断言 #1: " + phrase, with_text.stdout)

    def test_audit_rejects_changed_base_or_report(self):
        self.publish()
        release = self.build()
        self.assertEqual(self.fixture.run_cli("retrieval-evaluate", "--release-id", "retrieval-test", "--suite", str(self.suite_path)).returncode, 0)
        report = release / "检索评测/retrieval-test.json"
        original = report.read_bytes()
        report.write_bytes(original + b" ")
        self.assertIn("评测报告", self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test").stderr)
        report.write_bytes(original)
        registry = release / "版本清单/retrieval-test.json"
        registry.write_bytes(registry.read_bytes() + b" ")
        self.assertNotEqual(self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test").returncode, 0)

    def test_failed_gate_has_no_ready_pointer(self):
        self.publish()
        release = self.build()
        check = suite(required=["不存在的必要条件"])
        missing_module = "example.order.detail"
        missing_unit = "ru.business.example.order.detail.faq"
        check["cases"][0]["expected_module_ids"].append(missing_module)
        check["cases"][0]["expected_unit_ids"].append(missing_unit)
        fixtures.write(self.suite_path, json.dumps(check, ensure_ascii=False))
        result = self.fixture.run_cli("retrieval-evaluate", "--release-id", "retrieval-test", "--suite", str(self.suite_path))
        self.assertEqual(result.returncode, 1)
        row = json.loads(result.stdout)["cases"][0]
        self.assertEqual(row["missing_module_ids"], [missing_module])
        self.assertEqual(row["missing_unit_ids"], [missing_unit])
        rendered = (release / "检索评测/retrieval-test.md").read_text(encoding="utf-8")
        self.assertIn(f"未命中的预期模块：{missing_module}", rendered)
        self.assertIn(f"未命中的目标单元：{missing_unit}", rendered)
        self.assertIn("缺少必要短语：不存在的必要条件", rendered)
        self.assertFalse((release / "当前检索版本.json").exists())
        self.assertNotEqual(self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test").returncode, 0)

    def test_evaluation_rejects_conflicting_output_before_any_write(self):
        self.publish()
        release = self.build()
        reports = release / "检索评测"
        sentinel = self.project / "unrelated.txt"
        sentinel.write_bytes(b"unchanged")
        redirected = self.project / "redirected-reports"
        redirected.mkdir()
        (redirected / "retrieval-test.md").write_bytes(b"unchanged")
        manifest = release / "检索清单/retrieval-test.json"
        before = manifest.read_bytes()
        args = ("retrieval-evaluate", "--release-id", "retrieval-test", "--suite", str(self.suite_path),
                "--output", "json")
        for case in ("directory-symlink", "file-symlink", "file-hardlink", "file-is-directory"):
            with self.subTest(case=case):
                path = reports / "retrieval-test.md"
                if case == "directory-symlink":
                    reports.symlink_to(redirected, target_is_directory=True)
                else:
                    reports.mkdir()
                    if case == "file-symlink":
                        path.symlink_to(sentinel)
                    elif case == "file-hardlink":
                        import os
                        os.link(sentinel, path)
                    else:
                        path.mkdir()
                result = self.fixture.run_cli(*args)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], "failed")
                self.assertEqual(sentinel.read_bytes(), b"unchanged")
                self.assertEqual((redirected / "retrieval-test.md").read_bytes(), b"unchanged")
                self.assertEqual(manifest.read_bytes(), before)
                self.assertFalse((release / "当前检索版本.json").exists())
                if case == "directory-symlink":
                    self.assertEqual(set(redirected.iterdir()), {redirected / "retrieval-test.md"})
                    reports.unlink()
                else:
                    self.assertEqual(set(reports.iterdir()), {path})
                    path.rmdir() if path.is_dir() and not path.is_symlink() else path.unlink()
                    reports.rmdir()
        # Fixing the path conflict is enough to resume; no stale report exists.
        result = self.fixture.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test").returncode, 0)
        # A normal release without relations remains eligible for a new evaluation.
        revised = dict(suite(), suite_id="other-suite")
        fixtures.write(self.suite_path, json.dumps(revised))
        result = self.fixture.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["result"]["suite_id"], "other-suite")
        audited = self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test")
        self.assertEqual(audited.returncode, 0, audited.stderr)

    def test_evaluation_read_only_conflicts_preserve_previous_receipt(self):
        self.publish()
        release = self.build()
        args = ("retrieval-evaluate", "--release-id", "retrieval-test", "--suite", str(self.suite_path),
                "--output", "json")
        def state():
            return {p.relative_to(release).as_posix(): (digest(p.read_bytes()) if p.is_file() else None)
                    for p in release.rglob("*")}
        reports = release / "检索评测"
        reports.mkdir()
        reports.chmod(0o555)
        try:
            before = state()
            result = self.fixture.run_cli(*args)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("不可写", result.stderr)
            self.assertEqual(state(), before)
        finally:
            reports.chmod(0o755)
        self.assertEqual(self.fixture.run_cli(*args).returncode, 0)
        revised = dict(suite(), suite_id="other-suite")
        fixtures.write(self.suite_path, json.dumps(revised))
        for path in (reports / "retrieval-test.md", reports / "套件"):
            with self.subTest(path=path.name):
                mode = path.stat().st_mode & 0o777
                path.chmod(0o555 if path.is_dir() else 0o444)
                try:
                    before = state()
                    result = self.fixture.run_cli(*args)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("不可写", result.stderr)
                    self.assertEqual(state(), before)
                    audited = self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test")
                    self.assertEqual(audited.returncode, 0, audited.stderr)
                finally:
                    path.chmod(mode)
        self.assertEqual(self.fixture.run_cli(*args).returncode, 0)

    def test_evaluation_rolls_back_ordinary_mid_install_failure(self):
        self.publish()
        release = self.build()
        args = ("--release-id", "retrieval-test", "--suite", str(self.suite_path), "--output", "json")
        def state():
            return {p.relative_to(release).as_posix(): (digest(p.read_bytes()) if p.is_file() else None)
                    for p in release.rglob("*")}
        # Actual CLI handler in a separate interpreter, with a one-shot
        # OSError before a specific replace. No production I/O is involved.
        driver = """
import sys
from pathlib import Path
from validation import knowledge, retrieval_evaluate
target = Path(sys.argv[1])
replace = retrieval_evaluate.os.replace
failed = False
def fail_once(source, destination):
    global failed
    if not failed and Path(destination) == target:
        failed = True
        raise OSError("injected ordinary write failure")
    return replace(source, destination)
retrieval_evaluate.os.replace = fail_once
sys.argv = ["code2kb", "retrieval-evaluate", *sys.argv[2:]]
raise SystemExit(knowledge.main())
"""
        for initial, target in (
            (True, release / "检索评测/retrieval-test.md"),
            (False, release / "当前检索版本.json"),
        ):
            with self.subTest(initial=initial):
                if not initial:
                    self.assertEqual(self.fixture.run_cli("retrieval-evaluate", *args).returncode, 0)
                    fixtures.write(self.suite_path, json.dumps(dict(suite(), suite_id="other-suite")))
                before = state()
                result = subprocess.run([sys.executable, "-B", "-c", driver, str(target),
                                         "--project-root", str(self.project), *args],
                                        cwd=Path(__file__).resolve().parents[2], text=True, capture_output=True)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("injected ordinary write failure", result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], "failed")
                self.assertEqual(state(), before)
                if not initial:
                    audited = self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test")
                    self.assertEqual(audited.returncode, 0, audited.stderr)
        self.assertEqual(self.fixture.run_cli("retrieval-evaluate", *args).returncode, 0)

    def test_external_score_validation_preserves_cli_contract(self):
        self.publish()
        release = self.build()
        manifest = json.loads((release / "检索清单/retrieval-test.json").read_text())
        uid = next(item["unit_id"] for item in manifest["units"] if item["audience"] == "business"
                   and "这是用户能看到的操作说明" in read_unit(self.project / item["path"])[1])
        path = self.project / "results.json"
        case_id = "order-explanation"
        external = {
            "schema_version": "0.1", "suite_id": "public-test", "retriever_id": "outside-test",
            "corpus_sha256": digest(json_bytes(manifest["views"])), "cases": {case_id: []},
        }
        args = ("retrieval-evaluate", "--release-id", "retrieval-test", "--suite", str(self.suite_path),
                "--results", str(path), "--output", "json")
        for score in (1.0, 10**309, -(10**309), float("inf"), float("nan"), True, "1"):
            with self.subTest(score=score):
                external["cases"][case_id] = [{"unit_id": uid, "score": score}]
                fixtures.write(path, json.dumps(external))
                result = self.fixture.run_cli(*args)
                self.assertNotIn("Traceback", result.stderr)
                envelope = json.loads(result.stdout)
                if type(score) is int or score == 1.0 and type(score) is float:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(envelope["result"]["cases"][0]["hits"], [uid])
                    self.assertEqual(envelope["status"], "completed")
                else:
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(envelope["status"], "failed")
                    self.assertIsNotNone(envelope["error_code"])
                    self.assertIn("外部检索结果格式无效", result.stderr)

    def test_external_audience_leakage_and_wrong_corpus(self):
        self.publish()
        release = self.build()
        manifest = json.loads((release / "检索清单/retrieval-test.json").read_text())
        business = next(item["unit_id"] for item in manifest["units"] if item["audience"] == "business")
        engineering = next(item["unit_id"] for item in manifest["units"] if item["audience"] == "engineering")
        external = {
            "schema_version": "0.1", "suite_id": "public-test", "retriever_id": "outside-test",
            "corpus_sha256": digest(json_bytes(manifest["views"])),
            "cases": {"order-explanation": [{"unit_id": engineering, "score": 9.0}, {"unit_id": business, "score": 8.0}]},
        }
        path = self.project / "results.json"
        fixtures.write(path, json.dumps(external, ensure_ascii=False))
        result = self.fixture.run_cli("retrieval-evaluate", "--release-id", "retrieval-test", "--suite", str(self.suite_path), "--results", str(path))
        self.assertEqual(result.returncode, 1)
        self.assertIn(engineering, json.loads(result.stdout)["cases"][0]["audience_leakage"])
        external["corpus_sha256"] = "0" * 64
        fixtures.write(path, json.dumps(external, ensure_ascii=False))
        result = self.fixture.run_cli("retrieval-evaluate", "--release-id", "retrieval-test", "--suite", str(self.suite_path), "--results", str(path))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("语料摘要", result.stderr)

    def test_publish_extension_is_optional_and_failure_rolls_back(self):
        fixtures.write(self.suite_path, json.dumps(suite(required=["永远不会出现的短语"]), ensure_ascii=False))
        failed = self.fixture.run_cli("publish", "--release-id", "retrieval-test", "--with-retrieval", "--retrieval-suite", str(self.suite_path))
        self.assertNotEqual(failed.returncode, 0)
        self.assertFalse((self.project / "发布").exists())
        fixtures.write(self.suite_path, json.dumps(suite(), ensure_ascii=False))
        result = self.fixture.run_cli("publish", "--release-id", "retrieval-test", "--with-retrieval", "--retrieval-suite", str(self.suite_path))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.fixture.run_cli("audit-release", "--release-id", "retrieval-test").returncode, 0)
        self.assertEqual(self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test").returncode, 0)

    def test_failed_second_release_keeps_previous_retrieval_pointer(self):
        first = self.fixture.run_cli("publish", "--release-id", "retrieval-v1", "--with-retrieval", "--retrieval-suite", str(self.suite_path))
        self.assertEqual(first.returncode, 0, first.stderr)
        pointer = (self.project / "发布/当前检索版本.json").read_bytes()
        manifest = (self.project / "发布/检索清单/retrieval-v1.json").read_bytes()
        subprocess.run(["git", "-C", str(self.project), "add", "发布"], check=True)
        subprocess.run(["git", "-C", str(self.project), "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-q", "-m", "retrieval v1"], check=True)
        fixtures.write(self.suite_path, json.dumps(suite(required=["从未出现的测试词"]), ensure_ascii=False))
        failed = self.fixture.run_cli("publish", "--release-id", "retrieval-v2", "--with-retrieval", "--retrieval-suite", str(self.suite_path))
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual((self.project / "发布/当前检索版本.json").read_bytes(), pointer)
        self.assertEqual((self.project / "发布/检索清单/retrieval-v1.json").read_bytes(), manifest)
        self.assertEqual(self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-v1").returncode, 0)

    def test_compact_project_uses_existing_document_types(self):
        fixtures.write(self.project / "Code2KB工程配置.json", json.dumps({"schema_version": "0.1", "content_profile": "compact"}))
        (self.fixture.module / "功能与范围.md").unlink()
        fixtures.write(self.fixture.module / "规则与限制.md", fixtures.doc("rules", "订单查询：规则与限制", reviewed=True))
        fixtures.write(self.fixture.module / "常见问答.md", fixtures.doc("faq", "订单查询：常见问答", reviewed=True))
        implementation = self.fixture.module / "技术实现.md"
        fixtures.write(implementation, implementation.read_text() + "\n## 方法定位\n\nMETHOD-001 处理查询。\n")
        source, config = core.read_config(self.project.resolve())
        docs, outline = core.read_documents(source)
        core.validate_project(docs, outline, config, core.registered_adapter_entries(config))
        self.assertEqual(config["_content_profile"], "compact")

    def test_public_fixture_checks_unknown_and_audience(self):
        root = Path(__file__).resolve().parents[2] / "conformance/retrieval"
        check = load_suite(root / "suites/minimal-business.json")
        units = {}
        corpus_data = json.loads((root / "corpus.json").read_text(encoding="utf-8"))
        for path in sorted((root / "units").glob("*.md")):
            meta, body = read_unit(path)
            self.assertEqual(corpus_data["views"][meta["audience"]]["files"][path.name], digest(path.read_bytes()))
            units[meta["unit_id"]] = {"meta": meta, "body": body}
        self.assertEqual(len(units), sum(len(view["files"]) for view in corpus_data["views"].values()))
        corpus = digest(json_bytes(corpus_data["views"]))
        report = evaluate_data(check, units, None, corpus)
        self.assertEqual(report["gate_status"], "passed")
        self.assertEqual(report["summary"]["audience_leakage"], 0)
        self.assertEqual(report["summary"]["module_mrr"], 1.0)
        self.assertEqual(report["summary"]["unit_mrr"], 0.875)
        self.assertEqual(report["summary"]["mrr"], 1.0)
        order_result = next(row for row in report["cases"] if row["case_id"] == "order-query-result")
        self.assertEqual((order_result["module_rank"], order_result["unit_rank"]), (1, 2))
        external = json.loads((root / "external-results/minimal-business.json").read_text(encoding="utf-8"))
        external_report = evaluate_data(check, units, external, corpus)
        self.assertEqual(external_report["gate_status"], "passed")
        self.assertEqual(external_report["summary"]["unit_mrr"], 1.0)

        by_id = {case["case_id"]: case for case in check["cases"]}
        mixed = dict(check, cases=[
            dict(by_id["order-query-result"], top_k=1),
            dict(by_id["order-query-failure"], expected_unit_ids=[]),
            dict(by_id["account-same-name-topic"], expected_module_ids=[]),
        ])
        mixed_report = evaluate_data(mixed, units, None, corpus)
        self.assertEqual(mixed_report["gate_status"], "failed")
        summary = mixed_report["summary"]
        self.assertEqual((summary["module_mrr"], summary["unit_mrr"]), (1.0, 0.5))
        self.assertEqual((summary["module_recall_at_k"], summary["module_case_count"]), (1.0, 2))
        self.assertEqual((summary["unit_recall_at_k"], summary["unit_case_count"]), (0.5, 2))
        self.assertAlmostEqual(summary["required_phrase_coverage"], 2 / 3)
        self.assertEqual(summary["required_phrase_count"], 3)
        self.assertEqual((summary["unknown_phrase_coverage"], summary["unknown_phrase_count"]), (1.0, 2))
        rows = mixed_report["cases"]
        self.assertEqual([(row["module_rank"], row["unit_rank"]) for row in rows],
                         [(1, None), (1, None), (None, 1)])
        self.assertEqual(rows[0]["missing_module_ids"], [])
        self.assertEqual(rows[0]["missing_unit_ids"], by_id["order-query-result"]["expected_unit_ids"])
        self.assertEqual(rows[0]["missing_required_phrases"], by_id["order-query-result"]["required_phrases"])
        self.assertIsNone(rows[1]["unit_recall_at_k"])
        self.assertIsNone(rows[2]["module_recall_at_k"])

        check["cases"][0]["required_unknown_phrases"] = ["线上已确认"]
        report = evaluate_data(check, units, None, corpus)
        self.assertEqual(report["gate_status"], "failed")

    def test_independent_public_sample_development_baseline(self):
        root = Path(__file__).resolve().parents[2] / "conformance/retrieval/starlette"
        corpus = json.loads((root / "corpus.json").read_text(encoding="utf-8"))
        self.assertEqual(corpus["source_commit"], "61123a5c76ebb9d5786758008945c4fbbb380bf6")
        units = {}
        for path in sorted((root / "units").glob("*.md")):
            meta, body = read_unit(path)
            self.assertEqual(corpus["views"]["business"]["files"][path.name], digest(path.read_bytes()))
            self.assertEqual(meta["release_id"], "starlette-61123a5")
            units[meta["unit_id"]] = {"meta": meta, "body": body}
        self.assertEqual(len(units), 5)
        check = load_suite(root / "suites/development.json")
        report = evaluate_data(check, units, None, digest(json_bytes(corpus["views"])))
        self.assertEqual(report["summary"]["passed"], 3)
        boundary = next(row for row in report["cases"] if row["case_id"] == "unknown-account-lock")
        self.assertTrue(boundary["passed"])
        self.assertIn("ru.business.starlette.authentication.errors.response", boundary["hits"])
        self.assertFalse(boundary["missing_unknown_phrases"])

    def test_bad_suite_and_unit_metadata_are_rejected(self):
        invalid = suite()
        invalid["cases"].append(invalid["cases"][0])
        fixtures.write(self.suite_path, json.dumps(invalid, ensure_ascii=False))
        with self.assertRaises(RetrievalError):
            load_suite(self.suite_path)
        root = Path(__file__).resolve().parents[2] / "conformance/retrieval/units/business-order.md"
        text = root.read_text(encoding="utf-8").replace("audience: business", "audience: business\naudience: engineering")
        path = self.project / "bad-unit.md"
        fixtures.write(path, text)
        with self.assertRaises(RetrievalError):
            read_unit(path)
        fixtures.write(path, root.read_text(encoding="utf-8").replace("source_documents: 订单/订单查询/常见问答.md", "source_documents: ../secret.md"))
        with self.assertRaises(RetrievalError):
            read_unit(path)
        fixtures.write(path, root.read_text(encoding="utf-8").replace("source_documents: 订单/订单查询/常见问答.md", "source_documents: ."))
        with self.assertRaises(RetrievalError):
            read_unit(path)

    def test_compact_comparison_detects_missing_topic_or_unknown(self):
        root = Path(__file__).resolve().parents[2] / "conformance/retrieval/units/business-order.md"
        meta, body = read_unit(root)
        full = {meta["unit_id"]: {"meta": meta, "body": body}}
        self.assertFalse(compare(full, {})["passed"])
        compact = {meta["unit_id"]: {"meta": meta, "body": body.replace("线上是否有延迟仍不能确定。", "")}}
        self.assertEqual(len(compare(full, compact)["missing_unknown_boundaries"]), 1)
        self.assertTrue(compare(full, full)["passed"])

    def test_auto_metadata_stays_bound_to_source_text(self):
        source, _ = core.read_config(self.project.resolve())
        docs, _ = core.read_documents(source)
        selected = [doc for doc in docs if doc.module_id == "example.order.query"]
        result = metadata_candidates(selected)
        self.assertIn("订单查询", result["business_topics"])
        self.assertEqual(result["business_unknowns"], "")

    def test_generated_units_keep_conditions_unknown_and_readable_topic(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            release = root / "发布"
            business = release / "业务版/订单/订单查询"
            business.mkdir(parents=True)
            flow = business / "业务流程.md"
            flow.write_text(
                "---\nmodule_id: example.order.query\n---\n\n"
                "# 订单查询：业务流程\n\n## 适用条件\n\n仅限已登录用户。\n\n"
                "## 主流程\n\n[见条件](#适用条件) 返回当前用户的订单。\n\n"
                "## 回答边界\n\n跨租户结果未验证。\n", encoding="utf-8")
            overview = business / "模块概览.md"
            overview.write_text(
                "---\nmodule_id: example.order.query\n---\n\n"
                "# 订单查询：模块概览\n\n## 说明\n\n用户可查看订单。\n\n## 重复回答\n\n用户可查看订单。\n", encoding="utf-8")
            registry = {
                "release_id": "index-context", "views": {
                    "business": {"path": "发布/业务版", "files": {
                        "订单/订单查询/业务流程.md": digest(flow.read_bytes()),
                        "订单/订单查询/模块概览.md": digest(overview.read_bytes()),
                    }},
                    "engineering": {"path": "发布/研发版", "files": {}},
                },
                "created_at": "2026-10-25T00:00:00Z",
            }
            manifest = release / "版本清单/index-context.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_bytes(json_bytes(registry))
            (release / "研发版").mkdir()
            (release / "当前版本.json").write_bytes(json_bytes({
                "release_id": "index-context", "registry_path": "发布/版本清单/index-context.json",
                "registry_sha256": digest(manifest.read_bytes()),
            }))
            built = build_in_release(release, "index-context", "full", {"name": "test", "version": "0.8"})
            units = {}
            for entry in built["units"]:
                meta, body = read_unit(root / entry["path"])
                units[meta["topic"]] = (meta, body)
            flow_meta, flow_body = units["订单查询：业务流程"]
            self.assertIn("仅限已登录用户", flow_body)
            self.assertIn("返回当前用户的订单", flow_body)
            self.assertIn("跨租户结果未验证", flow_body)
            self.assertIn("适用条件", flow_meta["source_headings"])
            self.assertIn("回答边界", flow_meta["source_headings"])
            self.assertIn("业务版/订单/订单查询/业务流程.md#适用条件", flow_body)
            self.assertIn("订单查询 · 说明", units)
            self.assertEqual(units["订单查询 · 说明"][0]["source_headings"], "说明")
            self.assertEqual(units["重复回答"][0]["source_headings"], "重复回答")
            self.assertIn("用户可查看订单。", units["重复回答"][1])
            self.assertIn("模块：订单查询", units["订单查询 · 说明"][1])
            report = coverage_report(registry, built, release)
            self.assertEqual(report["conservative_groups"], [{
                "audience": "business", "source_path": "发布/业务版/订单/订单查询/业务流程.md",
                "shared_headings": ["回答边界", "适用条件"],
                "reason": "whole_source_kept_to_preserve_answer_boundaries", "review_required": True,
            }])

    def test_cli_retrieval_keeps_fenced_examples_in_their_real_section(self):
        source = self.fixture.module / "技术实现.md"
        sample = (
            "## DiagnosticRunbook\n\n"
            "Keep both preparation and verification.\n\n"
            "````sh\n"
            "## prepare mock\n"
            "printf '%s' ready\n"
            "```\n"
            "## verify mock\n"
            "printf '%s' verified\n"
            "````\n\n"
            "## IndependentQuery\n\nOnly read the receipt.\n"
        )
        fixtures.write(source, source.read_text(encoding="utf-8") + "\n" + sample)
        fixtures.finalize_fixture(self.project, "example.order.query")
        self.publish()
        release = self.build()
        result = self.fixture.run_cli("retrieval-evaluate", "--release-id", "retrieval-test",
                                      "--suite", str(self.suite_path))
        self.assertEqual(result.returncode, 0, result.stderr)
        audit = self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test")
        self.assertEqual(audit.returncode, 0, audit.stderr)
        result = self.fixture.run_cli("retrieval-query", "--audience", "engineering",
                                      "--query", "DiagnosticRunbook", "--top-k", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        hit, = json.loads(result.stdout)["hits"]
        self.assertEqual(hit["topic"], "DiagnosticRunbook")
        self.assertIn(sample.split("\n\n## IndependentQuery")[0].split("\n\n", 1)[1], hit["text"])
        self.assertNotIn("Only read the receipt.", hit["text"])
        manifest = json.loads((release / "检索清单/retrieval-test.json").read_text(encoding="utf-8"))
        topics = {unit["topic"] for unit in manifest["units"]}
        self.assertIn("IndependentQuery", topics)
        self.assertFalse(topics & {"prepare mock", "verify mock"})

    def test_cli_retrieval_accepts_longer_closing_fence_with_literal_links(self):
        source = self.fixture.module / "技术实现.md"
        sample = "## LiteralMarkdown\n\n~~~text\n[example](#literalmarkdown)\n~~~~\n"
        fixtures.write(source, source.read_text(encoding="utf-8") + "\n" + sample)
        fixtures.finalize_fixture(self.project, "example.order.query")
        self.publish()
        self.build()
        result = self.fixture.run_cli("retrieval-evaluate", "--release-id", "retrieval-test",
                                      "--suite", str(self.suite_path))
        self.assertEqual(result.returncode, 0, result.stderr)
        audit = self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test")
        self.assertEqual(audit.returncode, 0, audit.stderr)
        result = self.fixture.run_cli("retrieval-query", "--audience", "engineering",
                                      "--query", "LiteralMarkdown", "--top-k", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        hit, = json.loads(result.stdout)["hits"]
        self.assertIn("~~~text\n[example](#literalmarkdown)\n~~~~", hit["text"])

    def test_cli_retrieval_closes_eof_fence_before_its_generated_sources(self):
        source = self.fixture.module / "技术实现.md"
        sample = "## EofExample\n\n~~~~text\n[example](#eofexample)\n~~~\n## NotASection\n[other](#other)\n"
        fixtures.write(source, source.read_text(encoding="utf-8") + "\n" + sample)
        fixtures.finalize_fixture(self.project, "example.order.query")
        self.publish()
        self.build()
        for args in (("retrieval-evaluate", "--release-id", "retrieval-test",
                      "--suite", str(self.suite_path)),
                     ("retrieval-audit", "--release-id", "retrieval-test")):
            result = self.fixture.run_cli(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
        result = self.fixture.run_cli("retrieval-query", "--audience", "engineering",
                                      "--query", "EofExample", "--top-k", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        hit, = json.loads(result.stdout)["hits"]
        self.assertEqual(hit["topic"], "EofExample")
        self.assertIn(sample.split("\n\n", 1)[1].rstrip() + "\n~~~~\n\n## 出处", hit["text"])

    def test_fence_literal_and_live_link_boundaries_agree(self):
        source = self.fixture.module / "技术实现.md"
        literal = "[mock](#inside)"
        active = "[live](#outside)"
        for code in (f"~~~~text\n{literal}\n~~~\n````\n~~~~~",
                     f"~~~\r\n{literal}\r\n~~~~\r",
                     f"```md\n{literal}\n````"):
            with self.subTest(code=code):
                rewritten, _ = prepare_content(code + "\n" + active, source, self.project)
                self.assertIn(code, rewritten)
                self.assertNotIn(active, rewritten)
        # A backtick in a backtick-fence information string is invalid, so
        # the ordinary link on its next line still needs its source target.
        invalid = "```md `bad`\n" + active + "\n```"
        rewritten, _ = prepare_content(invalid, source, self.project)
        self.assertNotIn(active, rewritten)
        for code in (f"~~~md\n{literal}", f"~~~~\n{literal}\n~~~"):
            self.assertEqual(prepare_content(code, source, self.project), (code, None))

    def test_cli_retrieval_does_not_promote_indented_code_into_fence(self):
        path = self.fixture.module / "技术实现.md"
        sample = "## IndentedExample\n\n    ~~~\n\n[ordinary](#indentedexample)\n"
        fixtures.write(path, path.read_text(encoding="utf-8") + "\n" + sample)
        fixtures.finalize_fixture(self.project, "example.order.query")
        self.publish()
        self.build()
        result = self.fixture.run_cli("retrieval-evaluate", "--release-id", "retrieval-test",
                                      "--suite", str(self.suite_path))
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.fixture.run_cli("retrieval-query", "--audience", "engineering",
                                      "--query", "IndentedExample", "--top-k", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        hit, = json.loads(result.stdout)["hits"]
        self.assertIn("\n    ~~~\n\n[ordinary](", hit["text"])
        self.assertNotIn("[ordinary](#indentedexample)", hit["text"])
        self.assertTrue("技术实现.md#indentedexample)" in hit["text"])

    def test_cli_retrieval_retains_eof_code_whitespace_and_real_line_boundaries(self):
        path = self.fixture.module / "技术实现.md"
        code = "~~~text\nline with trailing spaces  \n~~~\v\n~~~\u2003\n~~~\u00a0\n\n"
        fixtures.write(path, path.read_text(encoding="utf-8") + "\n## FenceWhitespace\n\n" + code)
        fixtures.finalize_fixture(self.project, "example.order.query")
        self.publish()
        self.build()
        result = self.fixture.run_cli("retrieval-evaluate", "--release-id", "retrieval-test",
                                      "--suite", str(self.suite_path))
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.fixture.run_cli("retrieval-audit", "--release-id", "retrieval-test")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.fixture.run_cli("retrieval-query", "--audience", "engineering",
                                      "--query", "FenceWhitespace", "--top-k", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        hit, = json.loads(result.stdout)["hits"]
        published = next((self.project / "发布/研发版").rglob("技术实现.md")).read_text(encoding="utf-8")
        self.assertTrue(published.endswith(code))
        self.assertIn(code + "~~~\n\n## 出处", hit["text"])

    def test_fenced_sample_does_not_turn_into_metadata_or_shared_context(self):
        body = ("# Sample\n\n## Real answer\n\n~~~text\n"
                "## 适用条件\n# Literal title\n~~~\n\n"
                "## Another answer\n\nActual second answer.\n")
        sections = index_sections(body, "技术实现.md")
        self.assertEqual([title for title, _, _ in sections], ["Real answer", "Another answer"])
        self.assertIn("## 适用条件\n# Literal title", sections[0][1])
        self.assertNotIn("适用条件", sections[0][2])

    def test_nested_question_keeps_parent_condition(self):
        sections = index_sections(
            "# 订单查询\n\n## 查询结果\n\n仅限已登录用户。\n\n"
            "### 问：能看到什么？\n\n返回当前用户订单。\n", "常见问答.md")
        self.assertEqual(len(sections), 1)
        self.assertEqual(sections[0][2], ["查询结果", "问：能看到什么？"])
        self.assertIn("仅限已登录用户", sections[0][1])
        self.assertIn("返回当前用户订单", sections[0][1])

    def test_document_preamble_is_preserved_in_each_answer(self):
        sections = index_sections(
            "# 订单查询\n\n仅限已登录用户；跨租户未验证。\n\n"
            "## 查询\n\n返回当前用户订单。\n\n"
            "## 失败\n\n### 问：无结果时怎么办？\n\n显示空列表。\n", "常见问答.md")
        self.assertEqual(len(sections), 2)
        for _, content, _ in sections:
            self.assertIn("仅限已登录用户；跨租户未验证", content)

    def test_coverage_reports_glossary_without_claiming_indexed(self):
        registry = {"release_id": "sample", "views": {
            "business": {"files": {"术语表.md": "x", "目录.md": "x", "订单/模块概览.md": "x"}},
            "engineering": {"files": {}},
        }}
        retrieval = {"release_id": "sample", "units": [{
            "audience": "business", "source_documents": ["订单/模块概览.md"],
        }]}
        report = coverage_report(registry, retrieval)
        self.assertFalse(report["coverage_is_complete"])
        self.assertEqual(report["omissions"], [
            {"audience": "business", "source_path": "发布/业务版/术语表.md", "reason": "glossary_not_in_retrieval_extension"},
            {"audience": "business", "source_path": "发布/业务版/目录.md", "reason": "navigation_only"},
        ])
        self.publish()
        self.build()
        output = self.fixture.run_cli("retrieval-coverage", "--release-id", "retrieval-test")
        self.assertEqual(output.returncode, 0, output.stderr)
        self.assertEqual(json.loads(output.stdout)["release_id"], "retrieval-test")


if __name__ == "__main__":
    unittest.main()
