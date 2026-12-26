# -*- coding: utf-8 -*-
"""jianfan22 自建简繁转换引擎。

数据来源：jianfan22/data/conv_data.json（由 build_data.py 从 OpenCC 词典提取生成）。
运行时不再依赖 opencc / zhconv，匹配逻辑完全自写。

设计要点：
1. 单字查询（convert_char）：保留“一简多繁 / 一繁多简”的全部候选，
   例如「发」-> ['發', '髮']，解决单字只出第一个结果的问题。
2. 文本转换（convert_text）：短语优先、最长正向匹配，用上下文消歧，
   例如「头发发财」-> 「頭髮發財」。
3. 简/繁检测（detect）：基于自建的 simp_only / trad_only 集合。
"""
import json
import os

MODES = ('s2t', 't2s')

_DATA = None


def _load():
    global _DATA
    if _DATA is not None:
        return _DATA

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'conv_data.json')
    with open(path, encoding='utf-8') as f:
        data = json.load(f)

    data['simp_set'] = set(data['simp_only'])
    data['trad_set'] = set(data['trad_only'])

    # 为文本转换预计算短语前缀集合与最长短语长度
    data['_prefix'] = {}
    data['_maxlen'] = {}
    for mode, phrase_key in (('s2t', 's2t_phrase'), ('t2s', 't2s_phrase')):
        phrase_map = data[phrase_key]
        prefix = set()
        maxlen = 0
        for word in phrase_map:
            n = len(word)
            if n > maxlen:
                maxlen = n
            for i in range(1, n + 1):
                prefix.add(word[:i])
        data['_prefix'][mode] = prefix
        data['_maxlen'][mode] = maxlen

    _DATA = data
    return _DATA


def is_cjk_char(ch):
    """判断是否为单个 CJK 汉字。"""
    return isinstance(ch, str) and len(ch) == 1 and '\u4e00' <= ch <= '\u9fff'


def detect(text):
    """判断文本简繁属性。

    返回：'simp'（纯简体）、'trad'（纯繁体）、'mixed'（混合）、'unknown'（无法判断）。
    """
    data = _load()
    has_simp = has_trad = False
    for ch in text:
        if ch in data['simp_set']:
            has_simp = True
        elif ch in data['trad_set']:
            has_trad = True
    if has_simp and has_trad:
        return 'mixed'
    if has_simp:
        return 'simp'
    if has_trad:
        return 'trad'
    return 'unknown'


def convert_char(ch, mode):
    """单字转换：返回该字对应的、与输入不同的全部候选（列表）。

    简繁同形字（无变化）返回空列表，由调用方提示“无需转换”。
    """
    data = _load()
    char_key = 's2t_char' if mode == 's2t' else 't2s_char'
    variants = data[char_key].get(ch, [])
    return [v for v in variants if v != ch]


def convert_text(text, mode):
    """文本转换：短语优先的最长正向匹配，返回单个结果字符串。"""
    data = _load()
    phrase_map = data['s2t_phrase' if mode == 's2t' else 't2s_phrase']
    char_map = data['s2t_char' if mode == 's2t' else 't2s_char']
    prefix = data['_prefix'][mode]
    maxlen = data['_maxlen'][mode]

    out = []
    n = len(text)
    pos = 0
    while pos < n:
        frag = text[pos]
        matched = None
        end = pos
        i = pos
        # 从当前位置开始，尽量向最长短语扩展
        while i < n and frag in prefix:
            if frag in phrase_map:
                matched = phrase_map[frag]
                end = i + 1
            i += 1
            frag = text[pos:i + 1]
            # 提前终止：超出最长短语长度不可能再命中
            if i - pos >= maxlen:
                break

        if matched is not None:
            out.append(matched)
            pos = end
        else:
            ch = text[pos]
            variants = char_map.get(ch)
            out.append(variants[0] if variants else ch)
            pos += 1

    return ''.join(out)
