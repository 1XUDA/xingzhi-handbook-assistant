"""Build the merged override table from official exam answers.

Reads out/official_answers.json (scraped from the graded detail page), matches
each row to a bank entry, and prints the merged overrides JSON on stdout.
No file is written here: the caller redirects stdout into out/overrides_build.json.

  python -I -X utf8 build_overrides.py > out/overrides_build.json
"""
import difflib
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))


def load_answer_module():
    spec = importlib.util.spec_from_file_location('ansmod', os.path.join(HERE, 'answer.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    a = load_answer_module()
    bank = a.load_bank()
    with open(os.path.join(HERE, 'out', 'official_answers.json'), encoding='utf-8') as f:
        official = json.load(f)
    with open(os.path.join(HERE, 'overrides.json'), encoding='utf-8') as f:
        ov = json.load(f)

    rep = []
    for q, kind, letters, ans_text, stem in official:
        sn = a.norm(stem)
        best, score = None, 0.0
        for b in bank:
            r = difflib.SequenceMatcher(None, sn, b['key']).ratio()
            if r > score:
                score, best = r, b
        answer = '|'.join(a.norm(p) for p in ans_text.split('|') if p)
        if best and score >= 0.85:
            key = best['key']
            old = ov.get(key, {}).get('answer') or best['answer']
            ov[key] = {'answer': answer, 'note': '2026-11-25 考试详情官方答案 Q%d' % q}
            status = 'OK' if a.norm(old) == a.norm(answer) else 'FIX'
            rep.append((status, q, score, best['stem'][:30], a.norm(old)[:22], answer[:22]))
        else:
            ov[sn] = {'answer': answer,
                      'note': '2026-11-25 考试详情官方答案 Q%d（题库未收录）' % q}
            rep.append(('NEW', q, score, stem[:30], '-', answer[:22]))

    sys.stderr.write('overrides total %d | FIX %d NEW %d OK %d\n' % (
        len(ov), sum(1 for r in rep if r[0] == 'FIX'),
        sum(1 for r in rep if r[0] == 'NEW'), sum(1 for r in rep if r[0] == 'OK')))
    for r in rep:
        if r[0] != 'OK':
            sys.stderr.write('%s Q%-3d %.2f %-30s 旧:%-22s 新:%s\n'
                             % (r[0], r[1], r[2], r[3], r[4], r[5]))
    json.dump(ov, sys.stdout, ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
