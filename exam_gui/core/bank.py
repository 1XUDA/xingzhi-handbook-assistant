"""在主库中按题干与完整选项集定位存储键。"""
from collections import Counter


def storage_key(bank, stem, options, norm):
    key = norm(stem)
    option_set = Counter(norm(text) for text in options)
    same = [stored for stored, entry in bank.items()
            if norm(entry.get('stem') or '') == key
            and Counter(norm(text) for text in entry.get('opts') or []) == option_set]
    if len(same) > 1:
        raise ValueError('这组选项在题库中有重复记录，请先核对已有版本')
    if same:
        return same[0]
    if key not in bank:
        return key
    version = 2
    while (stored := '%s#v%d' % (key, version)) in bank:
        version += 1
    return stored
