# -*- coding: utf-8 -*-
"""一次性数据提取脚本：把 OpenCC / zhconv 的词典整理成自建数据文件。

运行方式（项目根目录）：
    .venv\\Scripts\\python.exe jianfan22/build_data.py

产出 jianfan22/data/conv_data.json，运行时不再依赖 opencc / zhconv。
"""
import json
import os

import opencc
import zhconv


def load_map(path, as_list):
    """读取 OpenCC 的 tab 分隔词典。

    as_list=True 时，把 value 按空格拆成多个候选（用于单字一简多繁/一繁多简）；
    as_list=False 时保留原始 value（用于短语一对一）。
    """
    result = {}
    with open(path, encoding='utf-8') as f:
        for line in f:
            line = line.rstrip('\n')
            if not line or '\t' not in line:
                continue
            key, value = line.split('\t', 1)
            if as_list:
                result[key] = [v for v in value.split(' ') if v]
            else:
                result[key] = value
    return result


def main():
    base = os.path.dirname(os.path.abspath(__file__))
    data_dir = os.path.join(base, 'data')
    os.makedirs(data_dir, exist_ok=True)

    oc_dict = os.path.join(os.path.dirname(opencc.__file__), 'dictionary')

    s2t_char = load_map(os.path.join(oc_dict, 'STCharacters.txt'), as_list=True)
    t2s_char = load_map(os.path.join(oc_dict, 'TSCharacters.txt'), as_list=True)
    s2t_phrase = load_map(os.path.join(oc_dict, 'STPhrases.txt'), as_list=False)
    t2s_phrase = load_map(os.path.join(oc_dict, 'TSPhrases.txt'), as_list=False)

    # 简/繁检测集合沿用 MediaWiki 已维护的 SIMPONLY / TRADONLY
    zh_path = os.path.join(os.path.dirname(zhconv.__file__), 'zhcdict.json')
    with open(zh_path, encoding='utf-8') as f:
        zh = json.load(f)

    data = {
        's2t_char': s2t_char,
        't2s_char': t2s_char,
        's2t_phrase': s2t_phrase,
        't2s_phrase': t2s_phrase,
        'simp_only': list(zh['SIMPONLY']),
        'trad_only': list(zh['TRADONLY']),
    }

    out_path = os.path.join(data_dir, 'conv_data.json')
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))

    print('生成完成:', out_path)
    print('s2t_char 条数:', len(s2t_char))
    print('t2s_char 条数:', len(t2s_char))
    print('s2t_phrase 条数:', len(s2t_phrase))
    print('t2s_phrase 条数:', len(t2s_phrase))
    print('检测集合 简/繁:', len(data['simp_only']), '/', len(data['trad_only']))


if __name__ == '__main__':
    main()
