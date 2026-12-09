import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import readback

spec = importlib.util.spec_from_file_location('ledger',readback.HERE/'source'/'ledger.py')
ledger = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ledger)

class ReadbackTest(unittest.TestCase):
    def test_oracle_against_fixed_source_and_mutants(self):
        for seed in range(20):
            questions,key=readback.cases(seed)
            self.assertEqual(8,len(questions))
            for q in questions:
                ident,text=q['id'],q['question']
                if ident.startswith('release'):
                    b,r,s=map(int,re.findall(r'\d+',text))
                    self.assertEqual(key[ident]['value'],ledger.release(b,r,s))
                    if ident=='release-1':
                        self.assertNotEqual(key[ident]['value']['audit_blocks'],(max(0,b-r)+s-1)//s)
                elif ident.startswith('fee'):
                    amounts=json.loads(text[text.index('['):text.index(']')+1])
                    self.assertEqual(key[ident]['value'],ledger.commission(amounts,5000))
                elif ident=='label':
                    raw=json.loads(text.split('input ',1)[1].split('? Keep',1)[0])
                    self.assertEqual(key[ident]['value'],ledger.display_label(raw))
                    self.assertNotEqual(raw,raw.strip())
            self.assertNotEqual(key['fee-split']['value'],key['fee-merged']['value'])
            self.assertNotEqual(key['fee-split']['value'],2 * round(key['fee-merged']['value']/2))
            self.assertEqual(key['district']['status'],'unknown')
            self.assertNotEqual(ledger.district_charge(3,{'district_rate_cents':2}),
                                ledger.district_charge(3,{'district_rate_cents':9}))
    def test_scoring_does_not_equate_quote_presence_to_evidence(self):
        _,key=readback.cases(31); doc='Irrelevant text'
        answers=[dict(id=k,status=v['status'],value=v['value'],quote=doc) for k,v in key.items()]
        report=readback.score(key,answers,doc)
        self.assertEqual((8,8,True),(report['value_correct'],report['literal_quotes_found'],report['requires_human_evidence_review']))
        answers=[a for a in answers if a['id']!='release-4']
        for a in answers:
            if a['id']=='district': a.update(status='answer',value=0)
            if a['id']=='label': a.update(status='unknown',value=None,quote='')
            if a['id']=='fee-split': a['quote']='invented quote'
        report=readback.score(key,answers,doc)
        self.assertEqual(5,report['value_correct']); self.assertEqual(1,report['wrong_assertions'])
        self.assertEqual(2,sum(r['omitted_or_abstained'] for r in report['cases']))
        self.assertEqual(5,report['literal_quotes_found'])
    def test_score_cli_rejects_ambiguous_json_before_scoring(self):
        with tempfile.TemporaryDirectory() as tmp:
            t=Path(tmp); run=t/'fixture'; rd=t/'reader'
            readback.prepare(run,17)
            doc=t/'candidate.md'; doc.write_text('Evidence.',encoding='utf-8')
            readback.reader(run,doc,rd,run/'author'/'source')
            key=readback.load(run/'judge'/'key.json')
            fee=str(key['fee-split']['value'])
            prefix='[{"id":"fee-split","status":"answer","quote":"Evidence.","value":'
            nested=json.dumps(key['release-1']['value'])
            # Last-wins decoding would turn both contradictory rows into correct answers.
            invalid=[
                (prefix+'-1,"value":'+fee+'}]','duplicate JSON member'),
                ('[{"id":"release-1","status":"answer","quote":"Evidence.","value":'
                 +nested.replace('{','{"remaining":-1,',1)+'}]','duplicate JSON member'),
                (prefix+'NaN}]','non-finite JSON number'),
            ]
            answers=t/'answers.json'
            for raw,reason in invalid:
                with self.subTest(reason=reason,raw=raw):
                    answers.write_text(raw,encoding='utf-8')
                    proc=subprocess.run([sys.executable,str(readback.HERE/'readback.py'),
                                         'score',str(run),str(rd),str(answers)],
                                        capture_output=True,text=True)
                    self.assertNotEqual(proc.returncode,0)
                    self.assertIn(reason,proc.stderr)
                    self.assertEqual('',proc.stdout)

    def test_bad_schema_and_types(self):
        _,key=readback.cases(8)
        q=dict(id='fee-merged',status='answer',value=True,quote='yes')
        self.assertEqual(0,readback.score(key,[q],'yes')['value_correct'])
        for rows in [[q,q],[dict(q,id='bogus')],[dict(q,status='unknown')],[dict(q,extra=1)],{}]:
            with self.assertRaises(ValueError): readback.score(key,rows,'yes')
    def test_role_packets_through_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            t=Path(tmp); run=t/'fixture'; rd=t/'reader'
            cli=[sys.executable,str(readback.HERE/'readback.py')]
            pinned=subprocess.check_output(cli+['prepare',str(run),'--seed','18'],text=True).strip()
            repo=run/'author'/'source'
            files=subprocess.check_output(['git','-C',str(repo),'ls-files'],text=True)
            self.assertEqual('ledger.py\n',files)
            self.assertEqual(pinned,subprocess.check_output(['git','-C',str(repo),'rev-parse','HEAD'],text=True).strip())
            self.assertEqual({'TASK.txt','source'},{p.name for p in (run/'author').iterdir()})
            self.assertNotIn('questions.json',(run/'author'/'TASK.txt').read_text())
            c=t/'variant-name.md'; c.write_text('No claim')
            subprocess.run(cli+['reader',str(run),str(c),str(rd),'--author-source',str(repo)],check=True)
            self.assertEqual({'candidate.md','TASK.txt','questions.json'},{p.name for p in rd.iterdir()})
            self.assertTrue(all(set(q)=={'id','question'} for q in readback.load(rd/'questions.json')))
            answers=t/'answers.json'; answers.write_text('[]')
            result=json.loads(subprocess.check_output(cli+['score',str(run),str(rd),str(answers)]))
            self.assertEqual(0,result['value_correct'])
            self.assertTrue(result['requires_human_evidence_review'])
            with self.assertRaises(FileExistsError): readback.reader(run,c,rd,repo)
            (rd/'candidate.md').write_text('Modified after grading began')
            with self.assertRaises(ValueError): readback.verify_reader(run,rd)

    def test_bind_actual_author_checkout_before_distribution_and_scoring(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); run=root/'trial'; source=run/'author'/'source'
            rev=readback.prepare(run,9); candidate=root/'candidate.md'; candidate.write_text('Report.')
            clone=root/'author-copy'
            subprocess.run(['git','clone','--quiet',str(source),str(clone)],check=True)
            readback.reader(run,candidate,root/'valid-reader',clone)
            subprocess.run(['git','-C',str(clone),'-c','user.name=Test','-c','user.email=test@example.invalid',
                            '-c','commit.gpgsign=false','commit','--allow-empty','-qm','Same source bytes'],check=True)
            with self.assertRaisesRegex(ValueError,'revision differs'):
                readback.reader(run,candidate,root/'wrong-reader',clone)
            self.assertFalse((root/'wrong-reader').exists())
            subprocess.run(['git','-C',str(clone),'checkout','-q','--detach',rev],check=True)
            (clone/'ledger.py').write_text('# modified working source')
            with self.assertRaisesRegex(ValueError,'bytes differ'):
                readback.reader(run,candidate,root/'dirty-reader',clone)
            self.assertFalse((root/'dirty-reader').exists())
            rd=root/'valid-reader'
            readback.verify_reader(run,rd)
            rec=readback.receipt(run,rd); saved=readback.load(rec)
            readback.dump(rec,saved['packet'])  # Legacy receipts never checked the author's source.
            with self.assertRaisesRegex(ValueError,'unbound'):
                readback.verify_reader(run,rd)
            readback.dump(rec,saved)
            path=run/'judge'/'manifest.json'; data=readback.load(path); data['revision']='different'
            readback.dump(path,data)
            with self.assertRaisesRegex(ValueError,'manifest changed'):
                readback.verify_reader(run,rd)

    def test_source_commit_reproducible_with_unrelated_git_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            first=readback.prepare(root/'first',18)
            config=root/'gitconfig'
            config.write_text('[commit]\n\tgpgsign = true\n',encoding='utf-8')
            with patch.dict(os.environ,{'GIT_CONFIG_GLOBAL':str(config),
                                        'GIT_AUTHOR_DATE':'2026-01-01T00:00:00Z'}):
                second=readback.prepare(root/'second',18)
            self.assertEqual(first,second)
            for p in ('manifest.json','questions.json','key.json'):
                self.assertEqual((root/'first'/'judge'/p).read_bytes(),
                                 (root/'second'/'judge'/p).read_bytes())

if __name__=='__main__':
    unittest.main()
