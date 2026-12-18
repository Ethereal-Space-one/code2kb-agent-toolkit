"""Synthetic paired questions; no model call or production ranking claim."""

import json
from pathlib import Path
import runpy
import unittest

import test_knowledge as fixtures
from retrieval_model import digest, json_bytes, read_unit


class PairedExportTest(unittest.TestCase):
    def test_same_label_different_dispatched_records(self):
        source = Path(__file__).resolve().parents[2] / "conformance/retrieval/paired-export/fictional.py"
        demo = runpy.run_path(str(source))
        rows = ("demo-1", "demo-2", "demo-3")
        self.assertEqual(demo["catalog_export"](rows, {"demo-1", "demo-2"}.__contains__), rows[:2])
        self.assertEqual(demo["review_export"](rows, {"demo-3"}), rows[2:])

    def setUp(self):
        self.fixture = fixtures.KnowledgeTests("test_publish_isolated_views_and_no_overwrite")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def run_cli(self, *args):
        result = self.fixture.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def replay(self, *, move_catalog_scope):
        project = self.fixture.project
        # Both page sections and the displaced answer come from the same file.
        overview = self.fixture.module / "模块概览.md"
        sections = {
            "catalog": ("目录页线索：筛选条件 / Catalog cue: Filter criteria",
                        "符合当前筛选条件的记录 / Records matching the current filters"),
            "review": ("复核页线索：已选数量 / Review cue: Selected count",
                       "仅已选记录 / Only the selected records"),
            "clarify": ("无法仅凭导出按钮名确定页面 / The Export label alone does not identify the page",
                        "先问用户看到的是筛选条件还是已选数量 / First ask whether they see Filter criteria or Selected count"),
        }
        scope = sections["catalog"][1]
        catalog_text = "需回查实际提交范围 / Check the submitted scope" if move_catalog_scope else scope
        appendix = scope if move_catalog_scope else "除上述说明外无补充 / No additional scope"
        recovery_marker = "补充说明 / Supplement"
        fixtures.write(overview, overview.read_text(encoding="utf-8") +
                       f"\n## Catalog export\n\n{sections['catalog'][0]}。\n\n{catalog_text}。\n\n"
                       f"## Review export\n\n{sections['review'][0]}。\n\n{sections['review'][1]}。\n\n"
                       f"## Export without a page\n\n{sections['clarify'][0]}。\n\n{sections['clarify'][1]}。\n\n"
                       f"## Supplement\n\n{recovery_marker}。\n\n{appendix}。\n")
        module_id = "example.order.query"
        release_id = "paired-export"
        fixtures.finalize_fixture(project, module_id)
        self.run_cli("publish", "--release-id", release_id)
        self.run_cli("retrieval-build", "--release-id", release_id)
        release = project / "发布"
        manifest = json.loads((release / "检索清单" / f"{release_id}.json").read_text(encoding="utf-8"))
        units = {}
        for item in manifest["units"]:
            if item["audience"] != "business":
                continue
            _, body = read_unit(project / item["path"])
            for key, marker in {
                **{key: value[0] for key, value in sections.items()},
                "supplement": recovery_marker,
            }.items():
                if marker in body:
                    self.assertNotIn(key, units)
                    units[key] = (item["unit_id"], body, item["source_documents"])
        self.assertEqual(set(units), {"catalog", "review", "clarify", "supplement"})
        self.assertEqual(units["catalog"][2], units["supplement"][2])
        questions = {
            "catalog": ("有筛选条件的目录页，导出哪些记录？",
                        "On the Catalog page with Filter criteria, which records does Export include?"),
            "review": ("有已选数量的复核页，导出哪些记录？",
                       "On the Review page with Selected count, which records does Export include?"),
            "clarify": ("点导出会导出什么？", "What does Export include?"),
        }
        check = {"schema_version": "0.1", "suite_id": "paired-export", "audience": "business", "cases": []}
        candidates, contexts = {}, {}
        opposite = {"catalog": "review", "review": "catalog"}
        for key, prompts in questions.items():
            picked = [key, "supplement"] if key == "catalog" else [key]
            for i, query in enumerate(prompts):
                case_id = f"{key}-{'zh' if i == 0 else 'en'}"
                cue, expected = [value.split(" / ")[i] for value in sections[key]]
                other = opposite.get(key)
                forbidden = ([sections[other][1].split(" / ")[i]] if other else
                             [sections[x][1].split(" / ")[i] for x in ("catalog", "review")])
                case = {
                    "case_id": case_id, "query": query, "expected_module_ids": [module_id],
                    "expected_unit_ids": [units[key][0]], "required_phrases": [expected] if not other else [cue, expected],
                    "required_unknown_phrases": [cue] if not other else [], "forbidden_phrases": forbidden,
                    "top_k": len(picked),
                }
                if other:
                    case["same_unit_phrases"] = [[cue, expected]]
                check["cases"].append(case)
                candidates[case_id] = [{"unit_id": units[x][0], "score": 2 - j} for j, x in enumerate(picked)]
                contexts[case_id] = [{"unit_id": units[x][0], "text": units[x][1]} for x in picked]
        external = {"schema_version": "0.1", "suite_id": check["suite_id"], "retriever_id": "paired-export-replay",
                    "corpus_sha256": digest(json_bytes(manifest["views"])), "cases": candidates}
        for name, value in (("suite", check), ("external", external), ("contexts", contexts)):
            fixtures.write(project / f"{name}.json", json.dumps(value, ensure_ascii=False))
        args = ("--release-id", release_id, "--suite", str(project / "suite.json"),
                "--results", str(project / "external.json"))
        self.run_cli("retrieval-evaluate", *args)
        diagnostic = json.loads(self.run_cli("retrieval-diagnose-context", *args,
                                            "--contexts", str(project / "contexts.json")))
        rows = {row["case_id"]: row for row in diagnostic["cases"]}
        self.assertEqual(set(rows), set(candidates))
        for lang in ("zh", "en"):
            for key, expected in (("catalog", "missing_at_retrieval" if move_catalog_scope else "recorded"),
                                  ("review", "recorded")):
                report = rows[f"{key}-{lang}"]
                retrieved = [match["unit_id"] for match in candidates[f"{key}-{lang}"]]
                self.assertEqual(report["retrieved_unit_ids"], retrieved)
                self.assertEqual(report["same_unit_checks"][0]["status"], expected)
            clarify = rows[f"clarify-{lang}"]
            self.assertEqual(clarify["missing_at_retrieval"]["required_unknown_phrases"], [])
            self.assertEqual(clarify["lost_during_assembly"]["required_unknown_phrases"], [])
            self.assertEqual(clarify["forbidden_in_context"], [])

    def test_answer_in_target_section(self):
        self.replay(move_catalog_scope=False)

    def test_answer_in_neighbor_section_only(self):
        self.replay(move_catalog_scope=True)
