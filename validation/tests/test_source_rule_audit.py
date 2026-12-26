from __future__ import annotations

import hashlib
import json
import runpy
import subprocess
import unittest
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import test_knowledge as fixture

MODULE = "example.order.query"
SOURCE = Path(__file__).resolve().parents[2] / "conformance/source-rule-audit/fictional.py"
D = Decimal
FORMULAS = SOURCE.with_name("formulas.md")
ESTIMATE = "estimate_new = estimate_original * (1 - reduction / upper_original)"
FEE = "fee_total = sum(round_half_up(item_amount * rate, 2) for each item)"
BAD_ESTIMATE = ESTIMATE.replace(" / upper_original", " / upper_new")
BAD_FEE = "fee_total = round_half_up(sum(item_amount * rate for each item), 2)"


def fixture_formula_result(line, *, inputs=None):
    """Interpret only the four known fixture expressions, never arbitrary document code."""
    if line in (ESTIMATE, BAD_ESTIMATE):
        estimate, upper, reduction = inputs if inputs is not None else (D(9), D(12), D(3))
        denominator = upper if line == ESTIMATE else upper - reduction
        return estimate * (1 - reduction / denominator)
    if line in (FEE, BAD_FEE):
        items = inputs if inputs is not None else (D(".15"), D(".15"))
        raw = [n * D("0.1") for n in items]
        def round_item(n):
            return n.quantize(D(".01"), rounding=ROUND_HALF_UP)
        return sum(map(round_item, raw)) if line == FEE else round_item(sum(raw))
    raise AssertionError(f"Unsupported synthetic expression: {line}")


class RuleAuditTests(unittest.TestCase):
    def setUp(self):
        env = fixture.KnowledgeTests("test_publish_isolated_views_and_no_overwrite")
        env.setUp()
        self.addCleanup(env.doCleanups)
        self.env = env
        repo = Path(env.repos["backend"]["path"])
        self.source = repo / "fictional.py"
        src = SOURCE.read_text()
        self.source.write_text(src)
        subprocess.run(["git", "-C", str(repo), "add", "fictional.py"], check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=Fixture", "-c",
                        "user.email=test@example.invalid", "commit", "-qm", "rule fixture"], check=True)
        old = env.repos["backend"]["commit"]
        new = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
        for p in [env.project / "知识库配置.json", *env.source.rglob("*.md")]:
            if old in p.read_text():
                p.write_text(p.read_text().replace(old, new))
        self.source.write_text("DIRTY WORKTREE IS NOT EVIDENCE")
        # Executable oracle for this owned synthetic fixture only. The CLI never imports user source.
        oracle = runpy.run_path(str(SOURCE))["quote"]
        values = tuple(map(D, ["2", "8", "10", "2"]))
        lower, estimate, upper = oracle("tier", values)
        self.assertEqual((lower, estimate, upper), (0, D("6.4"), 8))
        self.assertEqual(D("8") * (1 - D("2") / upper), 6)
        charged = oracle("fee", [D(".05"), D(".05")])
        self.assertEqual(charged, D(".02"))
        data = [
            ("small", "lower = lower", "lower equals reduction", "equal subtracts rather than retaining", str(lower)),
            ("estimate", "estimate = estimate", "estimate using upper 10", "reduce against original upper", str(estimate)),
            ("upper", "upper = upper", "upper after reduction", "last assignment subtracts reduction", str(upper)),
            ("fee", "return sum", "fee for two 0.05 items", "round per item before sum", str(charged)),
            ("keep", "return lower, estimate, upper", "estimate with nonpositive reduction", "unchanged tuple", str(oracle("tier", (D(2),D(8),D(10),D(0)))[1])),
            ("retain-small", "lower = lower", "lower below reduction", "retain the original lower", str(oracle("tier", (D(1),D(8),D(10),D(2)))[0])),
            ("invalid-upper", 'return "invalid-upper"', "positive reduction with zero upper", "exit before division", oracle("tier", (D(2),D(8),D(0),D(2)))),
            ("exit", 'return "unsupported"', "unsupported strategy", "return unsupported without calculating", "unsupported"),
        ]
        self.file = env.module / "方法与源码.md"
        self.spec = env.module / "结构化规格.md"
        self.inv = {"module_id": MODULE, "entry": "quote -> tier or fee -> return", "rules": [], "unknowns": []}
        self.card = {"module_id": MODULE, "answers": []}
        lines, fact_rows = [], []
        anchor = lambda marker: "backend:fictional.py:" + str(next(i for i, x in enumerate(src.splitlines(),1) if marker in x))
        for i,(key, src_marker, prompt, explanation, expected) in enumerate(data, 2):
            fact = f"FACT-{i:03}"
            point = anchor(src_marker)
            self.inv["rules"].append(dict(id=key, field=key, rule=explanation, anchors=[point, anchor("def quote")],
                                          question=prompt, expected=expected, check="reader" if key=="exit" else "example"))
            fact_rows.append(f"| {fact} | {explanation} | CODE_VERIFIED | {point} | 方法与源码.md |\n")
            if key == "exit":
                lines.append(explanation)
                detail = {"quote": explanation, "observed": expected}
            else:
                lines.append(f"{prompt}: {expected}.")
                detail = {"line_template": prompt + ": {answer}."}
            self.card["answers"].append(dict(id=key, fact_id=fact, file=self.file.name, **detail))
        # Use the same published example text the workflow points to, but derive
        # expected values from separate inputs on the pinned synthetic source.
        lines.append("## Weight estimate calculation"
                     + FORMULAS.read_text(encoding="utf-8").split("## Weight estimate calculation", 1)[1])
        formulas = (
            ("estimate-reading", "estimate", "estimate = estimate", "FACT-003",
             "Compute estimate from formula: 9, original upper 12, reduction 3.",
             oracle("tier", tuple(map(D, ("3", "9", "12", "3"))))[1]),
            ("fee-reading", "fee", "return sum", "FACT-005",
             "Compute fee from formula: two items of 0.15.",
             oracle("fee", [D(".15"), D(".15")])),
        )
        for key, field, source_line, fact, question, expected in formulas:
            self.inv["rules"].append(dict(id=key, field=field, rule="recompute from stated expression",
                                          anchors=[anchor(source_line)], question=question,
                                          expected=str(expected), check="reader"))
            self.card["answers"].append(dict(id=key, fact_id=fact, file=self.file.name))
        self.spec.write_text(self.spec.read_text().replace("\n## 入口与接口", "".join(fact_rows)+"\n## 入口与接口"))
        self.file.write_text(self.file.read_text()+"\n"+"\n".join(lines)+"\n")
        self.pin = self.run_audit()["inventory_sha256"]

    def run_audit(self, grade=False, err=None):
        root=self.env.root
        (root/"inv.json").write_text(json.dumps(self.inv))
        args=["--module-id",MODULE,"--inventory",str(root/"inv.json")]
        if grade:
            digest=hashlib.sha256(self.file.read_bytes()).hexdigest()
            for a in self.card["answers"]:
                a["body_sha256"]=digest
                if a["id"] in ("estimate-reading", "fee-reading"):
                    output = "estimate_new" if a["id"] == "estimate-reading" else "fee_total"
                    line, = (line for line in self.file.read_text().splitlines()
                             if f"`{output} =" in line)
                    expression = line.split("`")[1]
                    a.update(quote=expression, observed=str(fixture_formula_result(expression)))
            (root/"card.json").write_text(json.dumps(self.card))
            args += ["--expect-inventory-sha256",self.pin,"--readback",str(root/"card.json")]
        result=self.env.run_cli("rule-audit",*args)
        if err:
            self.assertNotEqual(result.returncode,0)
            self.assertIn(err,result.stderr)
            return None
        self.assertEqual(result.returncode,0,result.stderr)
        return json.loads(result.stdout)

    def test_held_out_synthetic_inputs_distinguish_result_changing_mutations(self):
        # Only our tracked fictional source and the four known fixture expressions are used.
        oracle = runpy.run_path(str(SOURCE))["quote"]
        body = FORMULAS.read_text(encoding="utf-8")
        self.assertIn(ESTIMATE, body)
        self.assertIn(FEE, body)
        # New inputs, independent expected outputs; bad algorithms must differ where intended.
        for values, expected, bad_lower in (
            (("4", "15", "20", "4"), ("0", "12", "16"), "4"),
            (("1", "21", "28", "7"), ("1", "15.75", "21"), None),
        ):
            lo, estimate, upper, reduction = map(D, values)
            observed = oracle("tier", (lo, estimate, upper, reduction))
            self.assertEqual(observed, tuple(map(D, expected)))
            case = estimate, upper, reduction
            self.assertEqual(fixture_formula_result(ESTIMATE, inputs=case), observed[1])
            self.assertNotEqual(fixture_formula_result(BAD_ESTIMATE, inputs=case), observed[1])
            if bad_lower is not None:
                self.assertEqual(lo - reduction if lo > reduction else lo, D(bad_lower))
                self.assertNotEqual(observed[0], D(bad_lower))
        for items, expected, wrong, distinguishes in (
            ((".25", ".25"), ".06", ".05", True),
            ((".04", ".04", ".04"), "0", ".01", True),
            ((".40", ".60"), ".10", ".10", False),  # exact-cent control
        ):
            amounts = tuple(map(D, items))
            self.assertEqual(oracle("fee", amounts), D(expected))
            self.assertEqual(fixture_formula_result(FEE, inputs=amounts), D(expected))
            self.assertEqual(fixture_formula_result(BAD_FEE, inputs=amounts), D(wrong))
            self.assertEqual(D(expected) != D(wrong), distinguishes)

    def test_fixed_oracle_roundtrip_and_blind_questions(self):
        questions=self.run_audit()["questions"]
        self.assertNotIn("expected",questions[0])
        report=self.run_audit(True)
        self.assertEqual((report["rules_compared"],report["literal_examples_compared"]),(10,7))
        self.assertFalse(report["semantic_completeness_proven"])

    def test_engineering_retrieval_keeps_applicability_with_formula(self):
        env = self.env
        fixture.finalize_fixture(env.project, MODULE)
        suite = env.root / "retrieval.json"
        fixture.write(suite, json.dumps({
            "schema_version": "0.1", "suite_id": "old-business-module", "audience": "business",
            "cases": [{"case_id": "basic", "query": "用户能看到什么操作说明",
                       "expected_module_ids": [MODULE], "expected_unit_ids": [],
                       "required_phrases": ["这是用户能看到的操作说明"],
                       "required_unknown_phrases": [], "forbidden_phrases": [], "top_k": 3}],
        }, ensure_ascii=False))

        def call(action, *args):
            result = env.run_cli(action, *args)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        release = "formula-regression"
        call("publish", "--release-id", release, "--with-retrieval", "--retrieval-suite", str(suite))
        call("audit-release", "--release-id", release)
        call("retrieval-audit", "--release-id", release)
        for query, expression, applicability in (
            ("Weight estimate calculation original upper reduction", ESTIMATE, "If reduction is nonpositive"),
            ("Fee rounding calculation half-up summing", FEE, "using half-up before summing"),
        ):
            with self.subTest(query=query):
                result = call("retrieval-query", "--audience", "engineering", "--query", query, "--top-k", "3")
                self.assertEqual(result["release_id"], release)
                relevant = [h for h in result["hits"] if expression in h["text"]]
                self.assertTrue(any(applicability in hit["text"] for hit in relevant), result["hits"])
                business = call("retrieval-query", "--query", query)
                self.assertTrue(all(expression not in hit["text"] for hit in business["hits"]))

    def test_deleting_scope_evidence_and_example_together(self):
        self.spec.write_text("\n".join(s for s in self.spec.read_text().split("\n") if "| FACT-002 |" not in s))
        self.file.write_text(self.file.read_text().replace("lower equals reduction: 0.",""))
        self.card["answers"].pop(0)
        # Ordinary preflight is structural; it has no obligation to notice this.
        plain=self.env.run_cli("preflight","--module-id",MODULE)
        self.assertEqual(plain.returncode,0,plain.stderr)
        self.run_audit(True,"missing=['small']")
        self.inv["rules"].pop(0)
        self.run_audit(True,"inventory or configured commit changed")

    def test_wrong_denominator_and_rounding_with_all_ids_still_present(self):
        correct=self.file.read_text()
        for good,bad,key in (("6.4.","6.","estimate"),("0.02.","0.01.","fee")):
            with self.subTest(key=key):
                self.file.write_text(correct.replace(good,bad))
                self.run_audit(True,key+": candidate/readback differs")

    def test_stale_correct_examples_do_not_save_bad_expressions(self):
        correct = self.file.read_text()
        for key, good, bad, sample in (
            ("estimate-reading", ESTIMATE, BAD_ESTIMATE, "estimate using upper 10: 6.4."),
            ("fee-reading", FEE, BAD_FEE, "fee for two 0.05 items: 0.02."),
        ):
            with self.subTest(rule=key):
                self.assertIn(good, correct)
                self.file.write_text(correct.replace(good, bad))
                self.assertIn(sample, self.file.read_text())
                self.run_audit(True, key + ": candidate/readback differs")

    def test_two_different_inputs_with_the_same_answer_are_not_one_case(self):
        answers = {a["id"]: a for a in self.card["answers"]}
        rules = {r["id"]: r for r in self.inv["rules"]}
        # The positive-reduction upper bound and untouched estimate both happen to be 8.
        self.assertEqual(rules["keep"]["expected"], rules["upper"]["expected"])
        self.file.write_text(self.file.read_text().replace("estimate with nonpositive reduction: 8.", ""))
        correct = answers["keep"]["line_template"]
        answers["keep"]["line_template"] = answers["upper"]["line_template"]
        self.run_audit(True, "multiple rules reuse one result")

        # Freeze the case when it matters: even a previously unused line with
        # the right number cannot stand in for the missing input.
        rules["keep"]["example_template"] = correct
        self.pin = self.run_audit()["inventory_sha256"]
        self.file.write_text(self.file.read_text()+"another value: 8.\n")
        answers["keep"]["line_template"] = "another value: {answer}."
        self.run_audit(True, "differs from the source-frozen case")
        del answers["keep"]["line_template"]
        self.run_audit(True, "missing or ambiguous")
        self.file.write_text(self.file.read_text()+"estimate with nonpositive reduction: 8.\n")
        self.assertEqual(self.run_audit(True)["source_bound_examples"], 1)

    def test_same_table_row_is_ok_shared_result_must_be_predeclared(self):
        answers = {a["id"]: a for a in self.card["answers"]}
        rules = {r["id"]: r for r in self.inv["rules"]}
        self.file.write_text(self.file.read_text()+"| reduced upper / untouched estimate | 8 | 8 |\n")
        answers["upper"]["line_template"] = "| reduced upper / untouched estimate | {answer} | 8 |"
        answers["keep"]["line_template"] = "| reduced upper / untouched estimate | 8 | {answer} |"
        self.assertEqual(self.run_audit(True)["status"], "compared")
        # One final fee can distinguish both per-item rounding and whether both
        # items are counted. A source reviewer can deliberately approve the same case.
        rules["fee"]["example_template"] = answers["fee"]["line_template"]
        self.inv["rules"].append(dict(rules["fee"], id="fee-total", field="total",
                                      rule="sum all rounded items", question="Final charge including both rounded items?"))
        self.card["answers"].append(dict(answers["fee"], id="fee-total"))
        self.pin = self.run_audit()["inventory_sha256"]
        self.assertEqual(self.run_audit(True)["source_bound_examples"], 2)
        with self.subTest("changing a shared exemplar after freezing is detected"):
            rules["fee"]["example_template"] = "other fees: {answer}."
            self.run_audit(True, "inventory or configured commit changed")

    def test_templates_cannot_borrow_digits_from_a_different_result(self):
        answers = {a["id"]: a for a in self.card["answers"]}
        original = self.file.read_text()
        self.file.write_text(original.replace("upper after reduction: 8.", "")
                             .replace("estimate with nonpositive reduction: 8.", "")
                             + "One result: 88 kg.\n")
        answers["upper"]["line_template"] = "One result: {answer}8 kg."
        answers["keep"]["line_template"] = "One result: 8{answer} kg."
        self.run_audit(True, "partial numeric result")

        # A single wrong value should also fail, not only a reused result.
        for before, after in [("1", ""), ("-", ""), ("−", ""), ("0.", ""), ("", ".5"), ("", "e2")]:
            with self.subTest(before=before, after=after):
                self.file.write_text(original.replace("upper after reduction: 8.",
                                                      f"upper after reduction: {before}8{after}."))
                answers["upper"]["line_template"] = "upper after reduction: " + before + "{answer}" + after + "."
                self.run_audit(True, "upper: partial numeric result")

        self.file.write_text(original + "Range: 8-8 kg.\n")
        answers["upper"]["line_template"] = "Range: {answer}-8 kg."
        answers["keep"]["line_template"] = "Range: 8-{answer} kg."
        self.assertEqual(self.run_audit(True)["status"], "compared")

    def test_different_status_answers_cannot_reuse_overlapping_text(self):
        answers = {a["id"]: a for a in self.card["answers"]}
        rules = {r["id"]: r for r in self.inv["rules"]}
        self.file.write_text(self.file.read_text() + "Status: unsupported.\n")
        rules["upper"]["expected"] = "unsupported"
        rules["keep"]["expected"] = "supported"
        answers["upper"]["line_template"] = "Status: {answer}."
        answers["keep"]["line_template"] = "Status: un{answer}."
        self.pin = self.run_audit()["inventory_sha256"]
        self.run_audit(True, "multiple rules reuse one result")
        self.card["answers"].reverse()
        self.run_audit(True, "multiple rules reuse one result")

    def test_pinned_numeric_slot_cannot_crop_an_incorrect_literal(self):
        rule = next(r for r in self.inv["rules"] if r["id"] == "estimate")
        answer = next(a for a in self.card["answers"] if a["id"] == "estimate")
        rule["example_template"] = answer["line_template"]
        self.pin = self.run_audit()["inventory_sha256"]
        self.file.write_text(self.file.read_text().replace("upper 10: 6.4.", "upper 10: 16.4."))
        answer["line_template"] = answer["line_template"].replace("{answer}", "1{answer}")
        self.run_audit(True, "differs from the source-frozen case")
        del answer["line_template"]
        self.run_audit(True, "estimate: candidate/readback differs")

    def test_denies_wrapper_only_stale_revisions_and_unknowns(self):
        spec=self.spec.read_text()
        anchor=self.inv["rules"][1]["anchors"]
        self.spec.write_text(spec.replace(anchor[0]+" |",anchor[1]+" |"))
        self.run_audit(True,"does not cite the inventoried decisive line")
        self.spec.write_text(spec)
        self.file.write_text(self.file.read_text().replace("source_revisions: backend=","source_revisions: backend=bad"))
        self.run_audit(True,"source_revisions")
        self.inv["unknowns"]=["remote dispatch not available"]
        self.pin=self.run_audit()["inventory_sha256"]
        self.run_audit(True,"source chain is incomplete")

    def test_one_result_cannot_be_split_by_moving_padding(self):
        answers = {a["id"]: a for a in self.card["answers"]}
        self.file.write_text(self.file.read_text() + "Same result:\t  8　 kg\n")
        answers["upper"]["line_template"] = "Same result:\t  {answer}　 kg"
        answers["keep"]["line_template"] = "Same result:{answer}kg"
        self.run_audit(True, "multiple rules reuse one result")
        # Both map to the same literal, but only the source reviewer can approve sharing.
        for rule in self.inv["rules"]:
            if rule["id"] in {"upper", "keep"}:
                rule["example_template"] = answers[rule["id"]]["line_template"]
        self.pin = self.run_audit()["inventory_sha256"]
        self.run_audit(True, "multiple rules reuse one result")

    def attach_estimate_support(self, key="estimate"):
        rule = next(r for r in self.inv["rules"] if r["id"] == key)
        answer = next(a for a in self.card["answers"] if a["id"] == key)
        # The estimate is computed at line 19, before writing the new upper at 20.
        rule["anchors"].append("backend:fictional.py:20")
        rule["support"] = [
            {"id": "formula", "anchor": "backend:fictional.py:19"},
            {"id": "order", "anchor": "backend:fictional.py:20"},
        ]
        answer["support"] = [
            {"id": "order", "fact_id": "FACT-004", "quote": "written after the estimate"},
            {"id": "formula", "fact_id": "FACT-003", "quote": ESTIMATE},
        ]
        return rule, answer

    def test_field_evidence_is_opt_in_and_does_not_disclose_the_answer_key(self):
        self.assertNotIn("field_evidence", self.run_audit(True))
        rule, answer = self.attach_estimate_support("estimate-reading")
        self.run_audit(True, "inventory or configured commit changed")
        frozen = self.run_audit()
        question = next(q for q in frozen["questions"] if q["id"] == "estimate-reading")
        self.assertEqual(question["support_ids"], ["formula", "order"])
        self.assertNotIn("backend:", json.dumps(question))
        self.assertNotIn(rule["expected"], json.dumps(question))
        self.pin = frozen["inventory_sha256"]
        report = self.run_audit(True)
        record, = report["field_evidence"]
        self.assertFalse(report["semantic_completeness_proven"])
        self.assertEqual(record["body_sha256"], answer["body_sha256"])
        body = fixture.core.parse_frontmatter(self.file)[1]
        quotes = [body[p["start"]:p["end"]] for p in record["positions"]]
        self.assertEqual(quotes, [ESTIMATE, "written after the estimate"])
        self.assertNotIn(ESTIMATE, json.dumps(report))
        del rule["support"]
        self.run_audit(True, "inventory or configured commit changed")

    def test_correct_result_without_each_field_source_does_not_pass(self):
        _, answer = self.attach_estimate_support()
        self.pin = self.run_audit()["inventory_sha256"]
        self.assertEqual(self.run_audit(True)["status"], "compared")
        order, formula = answer["support"]
        for bad, error in (
            ([formula], "missing=['order']"),
            ([order, formula, dict(order, id="extra")], "extra=['extra']"),
            ([formula, formula], "duplicate rule-audit id"),
            ([dict(order, fact_id="FACT-003"), formula], "order: missing field evidence"),
            ([order, dict(formula, quote="not in this file")], "formula: field quote missing"),
            ([dict(order, quote=ESTIMATE), formula], "overlapping field evidence"),
            ([dict(order, quote="reduction / upper_original"), formula], "overlapping field evidence"),
            ([order, dict(formula, quote="estimate")], "formula: field quote missing or ambiguous"),
            ([order, dict(formula, quote="module_id: " + MODULE)], "formula: field quote missing"),
        ):
            with self.subTest(bad=bad):
                answer["support"] = bad
                self.run_audit(True, error)
        answer["support"] = [order, formula]
        self.spec.write_text(self.spec.read_text().replace("backend:fictional.py:20 | 方法与源码.md",
                                                            "backend:fictional.py:20 | 功能概览.md"))
        self.run_audit(True, "order: missing field evidence")

    def test_field_evidence_cannot_substitute_for_computing_the_right_value(self):
        self.attach_estimate_support()
        self.pin = self.run_audit()["inventory_sha256"]
        self.file.write_text(self.file.read_text().replace("upper 10: 6.4.", "upper 10: 6."))
        self.run_audit(True, "estimate: candidate/readback differs")
        self.file.write_text(self.file.read_text().replace("upper 10: 6.", "upper 10: 6.4."))
        self.inv["unknowns"] = ["unavailable contract"]
        self.pin = self.run_audit()["inventory_sha256"]
        self.run_audit(True, "source chain is incomplete")

    def test_support_freeze_rejects_ambiguous_or_unpinned_inputs(self):
        rule, _ = self.attach_estimate_support()
        formula, order = rule["support"]
        rule["anchors"].append("backend:fictional.py:18-20")
        for bad, error in (
            ([], "nonempty rule-audit list"),
            ([order], "include the decisive source line"),
            ([order, order], "duplicate rule-audit id"),
            ([formula, dict(order, anchor="backend:fictional.py:18-20")], "pinpoint"),
            ([formula, dict(order, anchor="backend:fictional.py:13")], "pinpoint"),
        ):
            with self.subTest(bad=bad):
                rule["support"] = bad
                self.run_audit(err=error)

    def test_reader_quote_and_field_positions_cannot_be_swapped(self):
        self.attach_estimate_support()
        rule, answer = self.attach_estimate_support("estimate-reading")
        self.pin = self.run_audit()["inventory_sha256"]
        # Two inputs for the same field and obligations may reuse a proof.
        self.assertEqual(len(self.run_audit(True)["field_evidence"]), 2)
        answer["support"][1]["quote"] = FEE
        self.run_audit(True, "reader quote must match")
        answer["support"][1]["quote"] = ESTIMATE
        rule["field"] = "another-output"
        self.pin = self.run_audit()["inventory_sha256"]
        self.run_audit(True, "overlapping field evidence")
