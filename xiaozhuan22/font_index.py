# -*- coding: utf-8 -*-
"""离线字库索引：避免运行期反复解析上百 MB 的字体文件。

索引由 `manage.py build_font_index` 生成，结构为：
    {"fonts": ["字体A.ttf", ...], "index": {"一": [0, 1], ...}}
其中 index 的 value 是字体在 fonts 列表中的下标。
"""
import json
import os

from django.conf import settings

INDEX_PATH = os.path.join(settings.BASE_DIR, 'xiaozhuan22', 'data', 'font_index.json')

# 汉字码点范围（基本区、扩展 A、兼容汉字、扩展 B 及以后）
CJK_RANGES = (
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0x20000, 0x2FA1F),
)

_cache = {'mtime': None, 'value': None}


def is_hanzi(ch):
    """判断单个字符是否属于汉字"""
    cp = ord(ch)
    return any(low <= cp <= high for low, high in CJK_RANGES)


def is_single_hanzi(raw):
    """校验并返回单个汉字，非法输入返回 None"""
    char = (raw or '').strip()
    if len(char) != 1:
        return None
    return char if is_hanzi(char) else None


def get_index():
    """返回 (fonts, char_map)；索引缺失或损坏时返回 None。

    char_map 的 value 是字体下标元组，调用方需自行过滤已不存在的字体。
    """
    try:
        mtime = os.path.getmtime(INDEX_PATH)
    except OSError:
        return None

    if _cache['mtime'] == mtime:
        return _cache['value']

    try:
        with open(INDEX_PATH, encoding='utf-8') as f:
            raw = json.load(f)
        fonts = list(raw['fonts'])
        index = {char: tuple(positions) for char, positions in raw['index'].items()}
    except (OSError, ValueError, KeyError, TypeError):
        _cache.update(mtime=mtime, value=None)
        return None

    _cache.update(mtime=mtime, value=(fonts, index))
    return _cache['value']
