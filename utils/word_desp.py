from functools import lru_cache

from xiaozhuan22.models import CharInfo


@lru_cache(maxsize=4096)
def get_word_des(char):
    """按字查询汉字资料，结果在进程内缓存。"""
    item = CharInfo.objects.filter(char=char).first()
    if item is None:
        return {}

    pinyin_str = ", ".join(item.pinyin) if isinstance(item.pinyin, list) else str(item.pinyin)
    return {
        "char": item.char,
        "strokes": item.strokes if item.strokes else "—",
        "radicals": item.radicals if item.radicals else "—",
        "pinyin": pinyin_str,
        "description": item.description,
    }
