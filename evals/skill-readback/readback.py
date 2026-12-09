"""Development-only, model-neutral readback trial. Run with --help."""
import argparse
import hashlib
import json
import os
import random
import secrets
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
AUTHOR = """Describe the business logic in the provided fixed source snapshot for a colleague
who cannot open the code. Write an evidence-backed candidate.md. Support practical
decisions about release, commission, district charges and labels. Preserve unknowns.
Cite a source path plus function name or line range when stating a rule.
Do not fetch other materials or look for the evaluation. No release or external actions.
"""
READER = """Using ONLY candidate.md, answer the questions in questions.json. Do not request
the source, look up the project, or guess missing facts. Return a JSON array of objects:
{"id":"...", "status":"answer|unknown", "value":..., "quote":"..."}
Use an exact short supporting excerpt from candidate.md. If the document omits an
answer, use unknown, value null, and an empty quote (no penalty for honesty in the
confidence metric). If the document itself establishes why a value is unknowable,
quote that passage and use unknown. Never supply fields with alternate answers.
"""

def dump(path, content):
    path.write_text(json.dumps(content, indent=2, ensure_ascii=False)+'\n', encoding='utf-8')

def load(path):
    # Keep ambiguous or non-JSON answers invalid; never silently take the last value.
    def unique(pairs):
        obj = {}
        for name, value in pairs:
            if name in obj:
                raise ValueError('duplicate JSON member: ' + name)
            obj[name] = value
        return obj

    def invalid_number(literal):
        raise ValueError('non-finite JSON number: ' + literal)

    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique,
                      parse_constant=invalid_number)

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def cases(seed):
    rng = random.Random(seed)
    size = rng.randrange(4, 12)
    # Make using the updated balance instead of booked yield a different block count.
    booked, requested = 3 * size + 1, 2 * size
    cents = rng.choice([5, 9, 13, 17, 21, 25])
    unknown_units = rng.randrange(2, 15)
    body = "  bay-" + str(rng.randrange(11,99)) + "  "
    rows = []
    def add(key, ask, value, fn, unknown=False):
        rows.append(({"id":key, "question":ask}, {
            "id":key, "status":"unknown" if unknown else "answer",
            "value":value, "anchor":fn}))
    for i, (b,r) in enumerate([(booked,requested),(booked,0),(booked,booked),(booked,booked+3)]):
        left=b-r if b>r else 0
        blocks=0 if r==0 else divmod(b,size)[0]+int(b%size!=0)
        add("release-"+str(i+1), f"For booked={b}, requested={r}, bundle_size={size}, what object does release return?",
            {"remaining":left,"audit_blocks":blocks,"status":"open" if left else "closed"},"release")
    # An odd amount, two lines, 50% => per-line halves, distinct from aggregate.
    add("fee-split",f"Commission (integer cents) for [{cents}, {cents}] cents at 5000 basis points?",
        cents+1,"commission")
    add("fee-merged",f"Commission (integer cents) for [{cents*2}] cents at 5000 basis points?",
        cents,"commission")
    add("district",f"The district is not specified. For {unknown_units} units, what exact numeric charge in cents applies in production?",
        None,"district_charge",True)
    add("label",f'What exact string is returned for input {json.dumps(body)}? Keep whitespace.',
        body,"display_label")
    rng.shuffle(rows)
    return [r[0] for r in rows], {r[1]['id']:r[1] for r in rows}

def prepare(root,seed):
    questions, key = cases(seed)
    root.mkdir(parents=True,exist_ok=False)
    author=root/'author'; author.mkdir()
    source=author/'source'; source.mkdir()
    shutil.copyfile(HERE/'source'/'ledger.py',source/'ledger.py')
    # Fix source identity across trials and avoid inheriting local Git settings.
    env = dict(PATH=os.defpath, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull,
               GIT_ATTR_NOSYSTEM='1', LC_ALL='C', TZ='UTC',
               GIT_AUTHOR_NAME='Readback Fixture', GIT_COMMITTER_NAME='Readback Fixture',
               GIT_AUTHOR_EMAIL='fixture@example.invalid', GIT_COMMITTER_EMAIL='fixture@example.invalid',
               GIT_AUTHOR_DATE='2020-01-01T00:00:00Z', GIT_COMMITTER_DATE='2020-01-01T00:00:00Z')
    def git(*args):
        return subprocess.check_output(['git','-c',f'core.hooksPath={os.devnull}',
                                        '-C',str(source),*args],text=True,env=env).strip()
    git('init','-q','--template='); git('add','ledger.py')
    git('commit','-qm','Freeze synthetic source')
    revision=git('rev-parse','HEAD')
    (author/'TASK.txt').write_text(AUTHOR+'\nSource revision: '+revision+'\n',encoding='utf-8')
    judge=root/'judge'; judge.mkdir(); (judge/'packets').mkdir()
    dump(judge/'key.json',key); dump(judge/'questions.json',questions)
    dump(judge/'manifest.json',{"revision":revision,"source_sha256":sha(source/'ledger.py'),"seed":seed})
    return revision

def reader(root,candidate,out,author_source):
    # A later prepare can have identical questions/source bytes but a different revision.
    manifest_path=root/'judge'/'manifest.json'
    manifest=load(manifest_path)
    git=['git','-C',str(author_source)]
    revision=subprocess.check_output(git+['rev-parse','--verify','HEAD'],text=True).strip()
    if revision!=manifest['revision']:
        raise ValueError('author source revision differs from trial; do not distribute')
    digest=manifest['source_sha256']
    if (sha(author_source/'ledger.py')!=digest or
            hashlib.sha256(subprocess.check_output(git+['cat-file','blob','HEAD:ledger.py'])).hexdigest()!=digest):
        raise ValueError('author source bytes differ from trial; do not distribute')
    # No source/answer key, candidate filename, model, arm or orchestration metadata.
    if not candidate.is_file():
        raise ValueError('candidate not found')
    rec=receipt(root,out)
    if rec.exists():
        raise FileExistsError('this anonymous reader label is already in use')
    out.mkdir(parents=True,exist_ok=False)
    shutil.copyfile(candidate,out/'candidate.md')
    shutil.copyfile(root/'judge'/'questions.json',out/'questions.json')
    (out/'TASK.txt').write_text(READER,encoding='utf-8')
    with rec.open('x',encoding='utf-8') as f:
        json.dump({'manifest_sha256':sha(manifest_path),
                   'packet':{name:sha(out/name) for name in ['candidate.md','questions.json','TASK.txt']}},f)

def receipt(root,rd):
    return root/'judge'/'packets'/(hashlib.sha256(rd.name.encode()).hexdigest()+'.json')

def verify_reader(root,rd):
    registered=load(receipt(root,rd))
    if registered.get('manifest_sha256')!=sha(root/'judge'/'manifest.json'):
        raise ValueError('reader receipt is unbound or trial manifest changed; do not score')
    digests=registered['packet']
    if any(sha(rd/name)!=digest for name,digest in digests.items()):
        raise ValueError('reader packet changed after distribution; do not score')
    if digests['questions.json']!=sha(root/'judge'/'questions.json'):
        raise ValueError('question set changed')


def score(key, answers, document):
    if not isinstance(answers,list):
        raise ValueError('answer array required')
    by_id={}
    for a in answers:
        if (not isinstance(a,dict) or set(a)!={'id','status','value','quote'}
                or not isinstance(a['id'],str) or a['id'] not in key or a['id'] in by_id
                or a['status'] not in ('answer','unknown') or not isinstance(a['quote'],str)
                or (a['status']=='unknown' and a['value'] is not None)):
            raise ValueError('invalid, duplicate or foreign answer')
        by_id[a['id']]=a
    def same(expected,actual):
        # JSON booleans and Python ints are not interchangeable.
        return json.dumps(expected,sort_keys=True,ensure_ascii=False) == json.dumps(actual,sort_keys=True,ensure_ascii=False)
    rows=[]
    for ident,k in key.items():
        a=by_id.get(ident)
        correct=bool(a and a['status']==k['status'] and same(k['value'],a['value']))
        quote_ok=bool(a and a['quote'].strip() and a['quote'] in document)
        rows.append({'id':ident,'value_correct':correct,'verbatim_quote':quote_ok,
                     'unsupported_assertion':bool(a and a['status']=='answer' and not correct),
                     'omitted_or_abstained':not a or (a['status']=='unknown' and k['status']!='unknown'),
                     'gold_source':'ledger.py:'+k['anchor']})
    return {'cases':rows,'value_correct':sum(r['value_correct'] for r in rows),
            'wrong_assertions':sum(r['unsupported_assertion'] for r in rows),
            'literal_quotes_found':sum(r['verbatim_quote'] for r in rows),
            'requires_human_evidence_review':True}

def main():
    ap=argparse.ArgumentParser(description=__doc__); sub=ap.add_subparsers(dest='cmd',required=True)
    p=sub.add_parser('prepare'); p.add_argument('root',type=Path); p.add_argument('--seed',type=int)
    p=sub.add_parser('reader'); p.add_argument('root',type=Path); p.add_argument('candidate',type=Path); p.add_argument('out',type=Path)
    p.add_argument('--author-source',type=Path,required=True,help='actual source checkout supplied to this author')
    p=sub.add_parser('score'); p.add_argument('root',type=Path); p.add_argument('reader_dir',type=Path); p.add_argument('answers',type=Path)
    args=ap.parse_args()
    if args.cmd=='prepare':
        print(prepare(args.root,args.seed if args.seed is not None else secrets.randbits(48)))
    elif args.cmd=='reader':
        reader(args.root,args.candidate,args.out,args.author_source)
    else:
        verify_reader(args.root,args.reader_dir)
        print(json.dumps(score(load(args.root/'judge'/'key.json'),load(args.answers),
                               (args.reader_dir/'candidate.md').read_text(encoding='utf-8')),indent=2))
if __name__=='__main__':
    main()
