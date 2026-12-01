from __future__ import annotations

import hashlib
import json
import runpy
import subprocess
import unittest
from decimal import Decimal
from pathlib import Path

import test_knowledge as fixture

MODULE = "example.order.query"
SOURCE = Path(__file__).resolve().parents[2] / "conformance/source-rule-audit/fictional.py"
D = Decimal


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
        # Protect formula-only regressions even if a worked example is accidentally left stale.
        # This tiny reader understands exactly two sentences from OUR fixture; not a production parser.
        lines.append("Scale the estimate using the original upper limit.")
        self.inv["rules"].append(dict(id="estimate-reading", field="estimate", rule="original denominator",
                                      anchors=[anchor("estimate = estimate")], question="Compute estimate from formula alone: 8, 10, reduction 2.",
                                      expected="6.4", check="reader"))
        self.card["answers"].append(dict(id="estimate-reading", fact_id="FACT-003", file=self.file.name))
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
                if a["id"] == "estimate-reading":
                    line = next(l for l in self.file.read_text().splitlines() if l.startswith("Scale the estimate using"))
                    denominator = {"Scale the estimate using the original upper limit.": D(10),
                                   "Scale the estimate using the reduced upper limit.": D(8)}[line]
                    a.update(quote=line, observed=str(D(8)*(1-D(2)/denominator)).rstrip("0").rstrip("."))
            (root/"card.json").write_text(json.dumps(self.card))
            args += ["--expect-inventory-sha256",self.pin,"--readback",str(root/"card.json")]
        result=self.env.run_cli("rule-audit",*args)
        if err:
            self.assertNotEqual(result.returncode,0)
            self.assertIn(err,result.stderr)
            return None
        self.assertEqual(result.returncode,0,result.stderr)
        return json.loads(result.stdout)

    def test_fixed_oracle_roundtrip_and_blind_questions(self):
        questions=self.run_audit()["questions"]
        self.assertNotIn("expected",questions[0])
        report=self.run_audit(True)
        self.assertEqual((report["rules_compared"],report["literal_examples_compared"]),(9,7))
        self.assertFalse(report["semantic_completeness_proven"])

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

    def test_stale_correct_example_does_not_save_a_bad_formula_in_blind_readback(self):
        self.file.write_text(self.file.read_text().replace("using the original upper limit.", "using the reduced upper limit."))
        self.assertIn("estimate using upper 10: 6.4.", self.file.read_text())
        self.run_audit(True,"estimate-reading: candidate/readback differs")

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
