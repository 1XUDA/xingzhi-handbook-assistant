"""Print the merged question bank to stdout.

  python -I -X utf8 export_bank.py csv  > 题库_合并版.csv
  python -I -X utf8 export_bank.py json > 题库_合并版.json
"""
import csv
import re
import io
import json
import os
import sys
from collections import Counter

TYPE_ORDER = {'单选': 0, '多选': 1, '判断': 2, '填空': 3, '简答': 4}
LETTERS = ['A', 'B', 'C', 'D', 'E', 'F']


def load_rows():
    with open('out/bank.json', encoding='utf-8') as f:
        bank = json.load(f)
    ovr = {}
    if os.path.isfile('overrides.json'):
        with open('overrides.json', encoding='utf-8') as f:
            ovr = json.load(f)
    rows = []
    for key, v in bank.items():
        answers = [p for p in (v.get('answer') or '').split('|') if p]
        fixed = ovr.get(key)
        note = ''
        if fixed:
            answers = [p for p in fixed['answer'].split('|') if p]
            note = fixed.get('note', '')
        stem = v.get('stem', '')
        # 去掉爬取残渣："X您的答案：所在章： 第N篇 知识点： 基础知识M" 前缀
        if '知识点：' in stem:
            stem = re.split(r'知识点：[\s　]*基础知识[\s　]*\d*', stem)[-1]
        rows.append({
            'stem': stem,
            'type': v.get('type', ''),
            'options': v.get('opts') or [],
            'answers': answers,
            'source': 'override' if fixed else v.get('source', ''),
            'note': note,
        })
    # 按答案/选项纠正题型：判断类被误标成单选的很多
    for r in rows:
        opts = [o for o in r['options']]
        ans = r['answers']
        if opts and set(opts) <= {'正确', '错误', '对', '错'}:
            r['type'] = '判断'
        elif len(ans) > 1 and all(a in ('正确', '错误') for a in ans):
            r['type'] = '判断'
    # 人工修正里 bank 没有的条目，作为独立题补进来
    seen = {r['stem'] for r in rows}
    for key, fixed in ovr.items():
        if key in bank:
            continue
        rows.append({'stem': key, 'type': '判断',
                     'options': ['正确', '错误'],
                     'answers': [p for p in fixed['answer'].split('|') if p],
                     'source': 'override', 'note': fixed.get('note', '')})
    # 丢掉解析残渣：题干过短或数字占比过高的条目
    def ok(r):
        s = r['stem']
        digits = sum(c.isdigit() for c in s)
        return len(s) >= 6 and not (len(s) > 10 and digits / len(s) > 0.6)
    rows = [r for r in rows if ok(r)]
    rows.sort(key=lambda r: (TYPE_ORDER.get(r['type'], 9), r['stem']))
    return rows


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else 'csv'
    # csv.writer 已经输出 \r\n；stdout 若再按 text mode 转换会变成 \r\r\n，
    # 每条记录后多一个空行。关掉 newline 转换。
    sys.stdout.reconfigure(encoding='utf-8', newline='')
    rows = load_rows()
    if mode == 'json':
        sys.stdout.write(json.dumps(rows, ensure_ascii=False, indent=1))
        return
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['序号', '题型', '题干'] + [f'选项{l}' for l in LETTERS]
               + ['正确答案', '答案文本', '来源', '备注'])
    for i, r in enumerate(rows, 1):
        opts = r['options']
        w.writerow([i, r['type'], r['stem']]
                   + [opts[j] if j < len(opts) else '' for j in range(len(LETTERS))]
                   + ['/'.join(r['answers']), '、'.join(r['answers']),
                      r['source'], r['note']])
    sys.stdout.write(buf.getvalue())
    sys.stderr.write('rows %d %s\n' % (len(rows), dict(Counter(r['type'] for r in rows))))


if __name__ == '__main__':
    main()
