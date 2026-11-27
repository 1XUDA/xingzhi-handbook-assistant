# -*- coding: utf-8 -*-
"""验证「同题干多选项集」的裁决：同一道题干，四组不同选项要各答各的。

题库里 `学生在考试中有下列（ ）行为之一者，应当认定为考试作弊。` 现在有
四组选项集（不同场次抽到的选项不一样），答案分别不同：

  组1  exam_2026-11-26  参与团伙/第二次违反/考后发现有作弊嫌疑/其他以不正当手段   → ABCD
  组2  少一个「为」字的 stem（另一个 key）→ 走自己的条目，不受影响
  组3  doc 组          抢夺窃取/故意销毁/其他以不正当手段/将与考试内容相关…      → 有 override
  组4  本次录入         第二次违反/考后发现有作弊嫌疑/参与团伙/其他特别严重的作弊行为 → ABC

判定口径是 bridge.pick_variant（按屏幕选项挑版本），不是 engine.handle 的
第一条命中 —— 后者对同题干必然只认第一条，多版本场景下会给错版本。

用法：python tools\\test_variant.py
"""
import json
import os
import pathlib
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
APP = os.path.dirname(HERE)
if APP not in sys.path:
    sys.path.insert(0, APP)

from core.engine_bridge import EngineBridge, pick_variant

STEM = '学生在考试中有下列（ ）行为之一者，应当认定为考试作弊。'

GROUPS = [
    ('组1 11-26实录', ['参与团伙作弊的', '第二次违反考场规则的',
                       '考后发现有作弊嫌疑并查实的',
                       '其他以不正当手段获得或者试图获得试题答案、考试成绩的'], 'ABCD'),
    ('组3 doc版', ['抢夺、窃取他人试卷、答卷或者胁迫他人为自己抄袭提供方便的；',
                   '故意销毁试卷、答卷或者考试材料的；',
                   '其他以不正当手段获得或者试图获得试题答案、考试成绩的；',
                   '将与考试内容相关的文字材料或者存储有与考试内容相关资料的电子设备'
                   '带入考场并将其放在考生可及范围之内的；'], None),
    ('组4 本次录入', ['第二次违反考场规则的', '考后发现有作弊嫌疑并查实的',
                      '参与团伙作弊的', '其他特别严重的作弊行为的'], 'ABC'),
]


def main():
    cfg = json.loads(pathlib.Path(os.path.join(APP, 'config.json')).read_text(encoding='utf-8'))
    bridge = EngineBridge(cfg['exam_project_dir'], cfg.get('serial', ''),
                          log=lambda *_a, **_k: None).load()
    eng = bridge.engine
    key = eng.norm(STEM)
    vers = [b for b in bridge.bank if b.get('key') == key]
    print('题库同题干版本数：%d' % len(vers))
    for b in vers:
        print('  source=%-16s answer=%s' % (b.get('source'), (b.get('answer') or '')[:70]))

    ok = True
    for name, opts, expect in GROUPS:
        pick = pick_variant(eng, bridge.bank, STEM, opts, bridge.overrides)
        if not pick:
            print('[FAIL] %s → 没有一版能落到这组选项上' % name)
            ok = False
            continue
        letters, entry = pick
        need = len([p for p in (entry.get('answer') or '').split('|') if p])
        good = (len(letters) == need) and (expect is None or letters == expect)
        ok = ok and good
        print('[%s] %-14s → %s（%d/%d 项，版本 source=%s）'
              % ('OK ' if good else 'FAIL', name, letters, len(letters), need,
                 entry.get('source')))

    # 组2：stem 少一个「为」，key 不同，必须还能单独命中自己那条（不被版本裁决影响）
    stem2 = '学生在考试中有下列（ ）行为之一者，应当认定考试作弊。'
    opts2 = ['抢夺、窃取他人试卷、答卷或者胁迫他人为自己抄袭提供方便的；',
             '故意销毁试卷、答卷或者考试材料的；',
             '其他以不正当手段获得或者试图获得试题答案、考试成绩的；',
             '将与考试内容相关的文字材料或者存储有与考试内容相关资料的电子设备'
             '带入考场并将其放在考生可及范围之内的；']
    r2 = eng.handle({'stem': stem2, 'options': opts2}, bridge.bank, bridge.overrides)
    good2 = bool(r2.get('ok')) and r2.get('complete', False)
    ok = ok and good2
    print('[%s] %-14s → letters=%s complete=%s source=%s'
          % ('OK ' if good2 else 'FAIL', '组2 少「为」字', r2.get('letters'),
             r2.get('complete'), r2.get('source')))

    # 反向：换一组和任何答案都对不上的选项，不能被硬套
    pick_bad = pick_variant(eng, bridge.bank, STEM,
                            ['完全不相关的第一项', '完全不相关的第二项',
                             '完全不相关的第三项', '完全不相关的第四项'],
                            bridge.overrides)
    good3 = pick_bad is None
    ok = ok and good3
    print('[%s] %-14s → %s' % ('OK ' if good3 else 'FAIL', '无关选项拒绝裁决',
                               'None（正确）' if pick_bad is None else pick_bad[0]))

    # 接线验证：answer_current 因多选少一项 HOLD 之后，decide 必须能自行改判。
    # 这条覆盖的是 bridge 里的 retry 分支（pick_variant 本身上面已经验过）。
    opts4 = GROUPS[2][1]
    q4 = {'pos': '当前第60 题; 共85题', 'type': '多选', 'stem': STEM,
          'options': [{'letter': chr(65 + i), 'text': t, 'x': 300,
                       'y': 900 + 120 * i} for i, t in enumerate(opts4)]}
    def fake_answer(*args, **kwargs):
        bridge.last_q = q4
        return {'pos': q4['pos'], 'type': '多选', 'stem': STEM, 'options': opts4,
                'result': {'ok': True, 'letters': 'ABC', 'complete': False, 'score': 1.0},
                'hold': 'incomplete multi-select, not tapped'}
    bridge._exam.answer_current = fake_answer
    out = bridge.decide(do_tap=False)
    good4 = (out.get('result', {}).get('letters') == 'ABC'
             and not out.get('hold')
             and out['result'].get('complete'))
    ok = ok and good4
    print('[%s] %-14s → letters=%s hold=%s complete=%s'
          % ('OK ' if good4 else 'FAIL', 'HOLD 后自动改判',
             out.get('result', {}).get('letters'), out.get('hold'),
             out.get('result', {}).get('complete')))

    bridge._exam.answer_current = lambda *_a, **_k: {
        'result': {'ok': True, 'letters': 'AB', 'complete': True}}
    ok = ok and bridge.decide()['result']['letters'] == 'AB'
    print('[OK ] 旧版首次正常命中直接使用，不触发版本重判')

    print('VARIANT PASS' if ok else 'VARIANT FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
