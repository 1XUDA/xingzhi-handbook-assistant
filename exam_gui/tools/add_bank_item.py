# -*- coding: utf-8 -*-
"""把一道题写进题库 out/bank.json（主库，不是 override）。

用法：
  python tools\\add_bank_item.py --file work\\new_q.json
  python tools\\add_bank_item.py --file work\\new_q.json --dry-run

new_q.json 格式（--answer 可以写字母，也可以写答案文本，用 | 分隔）：
  {"stem": "学生在考试中有下列（ ）行为之一者，应当认定为考试作弊。",
   "type": "多选",
   "answer": "ABC",
   "opts": ["第二次违反考场规则的", "考后发现有作弊嫌疑并查实的",
            "参与团伙作弊的", "其他特别严重的作弊行为的"]}

为什么answer 允许写字母：题库里 answer 存的是**选项文本**而不是字母
（answer.py 判定时把文本映射回字母，顺序变了也不影响），手写文本容易和
选项差一个字，写字母由脚本去查 opts，两边必然一致。

写之前会把 bank.json 备份成 bank.json.bak_时间戳，写用 mkstemp + os.replace，
中途断电不会留下半个 JSON。写完立刻用真引擎查一遍，确认能命中且字母正确。
"""
import argparse
import difflib
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.realpath(__file__))
APP = os.path.dirname(HERE)

LETTERS = 'ABCDEFGH'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _atomic_json(path, data):
    """先写同目录临时文件再 os.replace：同分区内替换是原子的。"""
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, suffix='.tmp')
    os.close(fd)
    pathlib.Path(tmp).write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, path)


def resolve_answer(raw, opts):
    """字母答案 → 选项文本；已经是文本的原样返回（去掉首尾空白）。"""
    parts = [p.strip() for p in str(raw).replace('|', ',').replace('，', ',')
             .split(',') if p.strip()]
    if not parts:
        raise SystemExit('answer 为空')
    # "ABC" / "A、B、C" 都会被拆成单字母；连写的情形先按字符摊平
    if len(parts) == 1 and 1 < len(parts[0]) <= len(opts) \
            and all(c.upper() in LETTERS for c in parts[0]):
        parts = list(parts[0])
    if all(len(p) == 1 and p.upper() in LETTERS for p in parts):
        out = []
        for p in parts:
            i = LETTERS.index(p.upper())
            if i >= len(opts):
                raise SystemExit('答案 %s 超出选项数 %d' % (p, len(opts)))
            out.append(opts[i])
        return '|'.join(out)
    for p in parts:
        if p not in opts:
            raise SystemExit('答案「%s」不在选项里：%s' % (p, opts))
    return '|'.join(parts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--file', required=True, help='题目 JSON 文件')
    ap.add_argument('--source', default='manual', help='来源标记，默认 manual')
    ap.add_argument('--override', action='store_true',
                    help='同时写两份 overrides（引擎里 override 优先级高于 bank）')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    cfg = json.loads(pathlib.Path(os.path.join(APP, 'config.json')).read_text(encoding='utf-8'))
    exam_dir = cfg['exam_project_dir']
    bank_path = os.path.join(exam_dir, 'out', 'bank.json')
    ovr_build = os.path.join(exam_dir, 'out', 'overrides_build.json')
    ovr_src = os.path.join(exam_dir, 'overrides.json')

    item = json.loads(pathlib.Path(args.file).read_text(encoding='utf-8'))
    stem = (item.get('stem') or '').strip()
    qtype = (item.get('type') or '单选').strip()
    opts = [str(o).strip() for o in (item.get('opts') or [])]
    if not stem or not opts:
        raise SystemExit('stem / opts 不能为空')
    answer = resolve_answer(item.get('answer'), opts)

    # norm 必须用 extract/answer.py 里那一份，键才能和运行时对上
    engine_mod = _load('_ans', os.path.join(exam_dir, 'answer.py'))
    key = engine_mod.norm(stem)

    bank = json.loads(pathlib.Path(bank_path).read_text(encoding='utf-8'))
    before = len(bank)

    # 相似题只提示不拦截：同一制度文件常有「第二次/第三次」这种一字之差的题，
    # 自动合并会把两道不同的题压成一条
    near = []
    for k, v in bank.items():
        if k == key:
            continue
        r = difflib.SequenceMatcher(None, key, k).ratio()
        if r >= 0.85:
            near.append((round(r, 3), k, (v.get('answer') or '')[:20]))
    near.sort(reverse=True)

    old = bank.get(key)
    entry = {'stem': stem, 'type': qtype, 'answer': answer,
             'opts': opts, 'source': args.source}

    print('[题目] %s' % stem)
    print('[选项] %s' % ' / '.join('%s.%s' % (LETTERS[i], o) for i, o in enumerate(opts)))
    print('[答案] %s  →  %s' % (item.get('answer'), answer))
    print('[键  ] %s（%d 字）' % (key, len(key)))

    # 同一题干配不同选项集 = 两个版本，必须共存：题库原来的 key 只取题干，
    # 后写的会盖掉先写的，另一版本下次就整题 HOLD（多选少选不算命中）。
    # 这里给第二个版本换一个 storage key，load_bank 加载时会用 norm(stem)
    # 重算回同一个 key，于是 bank 列表里两条并存，由 bridge 按屏幕选项裁决。
    #
    # 幂等：先按「题干 + 完整选项集」找已有条目，找到就是覆盖（重复执行不增生）。
    sys.path.insert(0, APP)
    from core.bank import storage_key

    storage = storage_key(bank, stem, opts, engine_mod.norm)
    old = bank.get(storage)
    if old is not None:
        print('[库  ] %d 条 → 该选项集已存在（%s），覆盖答案' % (before, storage))
        print('       旧: type=%s answer=%s' % (old.get('type'), old.get('answer')))
    elif storage != key:
        print('[库  ] %d 条 → 同题干不同选项集，新增版本 %s' % (before, storage))
    else:
        print('[库  ] %d 条 → 新增' % before)
    for r, k, a in near[:5]:
        print('[近似] %.3f  %s  (answer=%s)' % (r, k[:40], a))

    if args.dry_run:
        print('DRY-RUN：未落盘')
        return 0

    stamp = time.strftime('%Y%m%d_%H%M%S')
    shutil_backup = pathlib.Path(bank_path + '.bak_' + stamp)
    pathlib.Path(shutil_backup).write_bytes(pathlib.Path(bank_path).read_bytes())

    bank[storage] = entry
    _atomic_json(bank_path, bank)
    print('[写库] 已写入 bank.json（备份 %s）' % shutil_backup.name)

    if args.override and sum(engine_mod.norm(v.get('stem') or '') == key for v in bank.values()) > 1:
        # override 只按题干命中，两个版本共用会互相打架，这里直接拒绝
        print('[跳  ] 同题干多版本不写 override（只按题干命中，会盖掉另一版）')
    elif args.override:
        for p in (ovr_build, ovr_src):
            if not os.path.isfile(p):
                print('[跳  ] %s 不存在' % os.path.basename(p))
                continue
            pathlib.Path(p + '.bak_' + stamp).write_bytes(pathlib.Path(p).read_bytes())
            data = json.loads(pathlib.Path(p).read_text(encoding='utf-8'))
            data[key] = {'answer': answer, 'note': '手工录入 %s' % stamp}
            _atomic_json(p, data)
            print('[写库] 已写入 %s' % os.path.basename(p))

    # 写完用真引擎复验：读的是落盘后的文件，不信任内存里的那份。
    # 注意不能只调 engine.handle —— 同题干多版本时它取第一条，会命中别的版本；
    # 真正的判定口径是 bridge 的 pick_variant（按屏幕选项挑版本），走同一条。
    sys.path.insert(0, APP)
    from core.engine_bridge import EngineBridge, pick_variant
    bridge = EngineBridge(exam_dir, cfg.get('serial', ''), log=lambda *a, **k: None).load()
    variants = [b for b in bridge.bank if b.get('key') == key]
    print('[版本] 同题干共 %d 版' % len(variants))
    for b in variants:
        print('       source=%-16s answer=%s' % (b.get('source'), (b.get('answer') or '')[:60]))

    pick = pick_variant(bridge.engine, bridge.bank, stem, opts, bridge.overrides)
    if not pick:
        print('[复验] 按选项裁决失败：没有一版能完全落到这组选项上')
        print('VERIFY FAIL')
        return 1
    letters, entry = pick
    need = len([p for p in (entry.get('answer') or '').split('|') if p])
    res = bridge.engine.handle({'stem': stem, 'options': opts},
                               bridge.bank, bridge.overrides)
    print('[复验] 裁决 letters=%s（该版答案 %d 项，complete=%s）命中版本 source=%s'
          % (letters, need, len(letters) == need, entry.get('source')))
    print('[复验] handle 直命 letters=%s ok=%s complete=%s source=%s'
          % (res.get('letters'), res.get('ok'), res.get('complete'), res.get('source')))
    print('[库  ] %d 条' % len(json.loads(pathlib.Path(bank_path).read_text(encoding='utf-8'))))
    if not letters or len(letters) != need:
        print('VERIFY FAIL')
        return 1
    print('ADD PASS')
    return 0


if __name__ == '__main__':
    sys.exit(main())
