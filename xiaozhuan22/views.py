import os,re,io,secrets,logging

from django.db.models import Max
from django.core.paginator import Paginator
from io import BytesIO
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from functools import lru_cache
from django.http import JsonResponse,FileResponse,HttpResponse
from django.shortcuts import render, redirect
from django.urls import reverse
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from fontTools.ttLib import TTFont
from fontTools import subset
try:
    import uharfbuzz as hb
except ImportError:  # 依赖缺失时退回纯 Python 子集化
    hb = None
from pypinyin import pinyin, Style
from utils.word_desp import get_word_des
from webapp_2 import settings
from xiaozhuan22.models import History, SpeechClip
from xiaozhuan22.font_index import get_index, is_single_hanzi
from docx import Document
from docx.shared import Cm, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from PIL import Image, ImageDraw, ImageFont
from django.utils import timezone

logger = logging.getLogger(__name__)

# 历史页每页条数
_HISTORY_PAGE_SIZE = 40

# 字体子集磁盘缓存目录：同一字再次查询时直接读缓存，不再解析字体
_FONT_SUBSET_CACHE_DIR = os.path.join(settings.BASE_DIR, '.cache', 'font_subsets')



# 缓存字体解析结果
_font_cmap_cache = {}
def get_font_cmap(font_path):
    if font_path not in _font_cmap_cache:
        try:
            font = TTFont(font_path)
            cmap = set()
            for table in font['cmap'].tables:
                if table.isUnicode():
                    cmap.update(table.cmap.keys())
            _font_cmap_cache[font_path] = cmap
        except Exception as e:
            logger.warning("解析字体失败 %s: %s", font_path, e)
            _font_cmap_cache[font_path] = set()
    return _font_cmap_cache[font_path]

# 缓存字体目录下的文件名列表
_font_files_cache = []
def get_all_fonts():
    global _font_files_cache
    if not _font_files_cache:
        font_dir = os.path.join(settings.BASE_DIR, 'static', 'font')
        if os.path.exists(font_dir):
            _font_files_cache = [
                f for f in os.listdir(font_dir)
                if f.lower().endswith(('.ttf', '.otf'))
            ]
    return _font_files_cache


def _resolve_font_path(filename):
    """按字体目录白名单解析字体路径，避免读取字体目录以外的文件"""
    if not filename or filename not in get_all_fonts():
        return None
    return os.path.join(settings.BASE_DIR, 'static', 'font', filename)


def _fonts_for_char(char):
    """返回收录该字的字体文件名列表。

    优先使用离线索引（manage.py build_font_index 生成），索引缺失或与
    当前字体目录不一致时，回退到逐个解析字体 cmap。
    """
    available = get_all_fonts()
    cached = get_index()
    if cached is not None:
        indexed_fonts, mapping = cached
        if set(indexed_fonts) == set(available):
            return [
                indexed_fonts[i]
                for i in mapping.get(char, ())
                if i < len(indexed_fonts) and indexed_fonts[i] in available
            ]

    font_dir = os.path.join(settings.BASE_DIR, 'static', 'font')
    return [
        filename for filename in available
        if ord(char) in get_font_cmap(os.path.join(font_dir, filename))
    ]

def _subset_cache_path(font_path, char):
    """子集缓存路径，字体文件更新后自动换目录，避免用到旧缓存"""
    stem = os.path.splitext(os.path.basename(font_path))[0]
    try:
        stamp = int(os.path.getmtime(font_path))
    except OSError:
        stamp = 0
    return os.path.join(_FONT_SUBSET_CACHE_DIR, f'{stem}-{stamp}', f'{ord(char):X}.ttf')


# HarfBuzz 的 Face 对象复用，避免每次请求重新读取字体文件
_hb_face_cache = {}


def _harfbuzz_subset(font_path, char):
    """用 HarfBuzz（C++ 实现）生成单字子集，单字体耗时约 1–2ms"""
    face = _hb_face_cache.get(font_path)
    if face is None:
        face = hb.Face(hb.Blob.from_file_path(font_path))
        _hb_face_cache[font_path] = face

    subset_input = hb.SubsetInput()
    subset_input.flags = hb.SubsetFlags.NO_HINTING
    subset_input.unicode_set.add(ord(char))
    return bytes(subset_input.subset(face).blob.data)


def _fonttools_subset(font_path, char):
    """纯 Python 的 fontTools 子集化，仅在 HarfBuzz 不可用或失败时兜底"""
    options = subset.Options()
    options.drop_tables += ['vhea', 'vmtx', 'VORG']
    font = subset.load_font(font_path, options)
    subsetter = subset.Subsetter(options=options)
    subsetter.populate(text=char)
    subsetter.subset(font)
    buf = io.BytesIO()
    font.save(buf)
    return buf.getvalue()


@lru_cache(maxsize=1024)
def _build_subset_font(font_path, char):
    """生成并缓存单个汉字的字体子集，返回字节数据"""
    cache_path = _subset_cache_path(font_path, char)
    try:
        with open(cache_path, 'rb') as f:
            return f.read()
    except OSError:
        pass

    if hb is not None:
        try:
            data = _harfbuzz_subset(font_path, char)
        except Exception:
            logger.exception("HarfBuzz 子集化失败，改用 fontTools: %s", font_path)
            data = _fonttools_subset(font_path, char)
    else:
        data = _fonttools_subset(font_path, char)

    try:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        tmp_path = f'{cache_path}.{secrets.token_hex(4)}.tmp'
        with open(tmp_path, 'wb') as f:
            f.write(data)
        os.replace(tmp_path, cache_path)
    except OSError as e:
        logger.warning("写入字体子集缓存失败 %s: %s", cache_path, e)

    return data


def get_subset_font(request):
    char = is_single_hanzi(request.GET.get("char"))
    font_filename = request.GET.get("font", "").strip()

    if not char or not font_filename:
        return JsonResponse({"code": 400, "msg": "缺少参数或字符不合法"})

    font_path = _resolve_font_path(font_filename)
    if font_path is None:
        return JsonResponse({"code": 404, "msg": "原字体文件不存在"})

    if font_filename not in _fonts_for_char(char):
        return JsonResponse({"code": 404, "msg": "该字体未收录此字"})

    try:
        data = _build_subset_font(font_path, char)
        response = HttpResponse(data, content_type='font/ttf')
        response['Cache-Control'] = 'public, max-age=31536000'
        return response

    except Exception:
        logger.exception("字体子集化失败 %s", font_filename)
        return JsonResponse({"code": 500, "msg": "字体子集化失败"}, status=500)

def UI(request):
    return render(request, 'xiaozhuanUI.html')

def convert(request):
    action = request.GET.get("action", "")
    if not request.session.session_key:
        request.session.create()
    current_session = request.session.session_key

    # 按查询时间从旧到新；导航时跳过连续重复的字，非连续重复仍保留
    history_chars = []
    for ch in (
        History.objects
        .filter(session_key=current_session)
        .order_by("create_time", "id")
        .values_list("char", flat=True)
    ):
        if not history_chars or history_chars[-1] != ch:
            history_chars.append(ch)

    switched = False
    at_boundary = ""
    started_from_blank = False
    nav_index = None

    # 页面刚打开时只查询按钮状态，不返回具体字
    if action == "status":
        return JsonResponse({
            "code": 200,
            "has_prev": bool(history_chars),
            "has_next": False,
        })

    char = is_single_hanzi(request.GET.get("char"))
    if not char and action == "prev":
        # 空白状态点“上一个”：从最近一次查询的字开始
        if not history_chars:
            return JsonResponse({"code": 404, "msg": "暂无查询历史"})
        nav_index = len(history_chars) - 1
        char = history_chars[nav_index]
        switched = True
        started_from_blank = True
    elif not char:
        return JsonResponse({"code": 400, "msg": "请输入单个汉字"})

    # ==== 上一个 / 下一个：有边界，不循环 ====
    if action in ("prev", "next") and not started_from_blank:
        # 优先用前端回传的导航下标定位，兼容同一个字在历史中多次出现
        raw_index = request.GET.get("index")
        if raw_index is not None:
            try:
                nav_index = int(raw_index)
            except (TypeError, ValueError):
                nav_index = None
        if (nav_index is None or not 0 <= nav_index < len(history_chars)
                or history_chars[nav_index] != char):
            # 回退：取该字最后一次出现的位置
            if char in history_chars:
                nav_index = len(history_chars) - 1 - history_chars[::-1].index(char)
            else:
                nav_index = None

        if nav_index is not None:
            if action == "next":
                if nav_index < len(history_chars) - 1:
                    nav_index += 1
                    char = history_chars[nav_index]
                    switched = True
                else:
                    at_boundary = "next"
            else:
                if nav_index > 0:
                    nav_index -= 1
                    char = history_chars[nav_index]
                    switched = True
                else:
                    at_boundary = "prev"
        elif history_chars:
            # 当前字不在历史里（例如历史被清空），按方向跳到端点
            nav_index = 0 if action == "next" else len(history_chars) - 1
            char = history_chars[nav_index]
            switched = True

    py_list = pinyin(char, style=Style.TONE)
    pinyin_str = py_list[0][0] if py_list else "无"
    unicode_code = f"U+{ord(char):04X}"

    word_data = get_word_des(char)
    stroke_raw = str(word_data.get("strokes", "")).strip()
    if not stroke_raw or stroke_raw == "—" or stroke_raw == "None":
        stroke = "暂无笔画信息，该字信息待完善"
    else:
        stroke = stroke_raw
    radical_raw = str(word_data.get("radicals", "")).strip()
    if not radical_raw or radical_raw == "—" or radical_raw == "None":
        radical = "暂无部首信息，该字信息待完善"
    else:
        radical = radical_raw
    description = word_data.get("description", "暂无简介。")

    font_dir = os.path.join(settings.BASE_DIR, 'static', 'font')
    if not os.path.exists(font_dir):
        return JsonResponse({"code": 500, "msg": "找不到字体文件夹"})

    matched_fonts = []
    for filename in _fonts_for_char(char):
        font_name = os.path.splitext(filename)[0]
        matched_fonts.append({
            "name": font_name,
            "url": f"/xiaozhuan22/get_subset_font/?char={char}&font={filename}"
        })

    if not matched_fonts:
        return JsonResponse({"code": 404, "msg": f"所有字库中暂未收录【{char}】"})

    info = {
        "char": char,
        "pinyin": pinyin_str,
        "stroke": stroke,
        "radical": radical,
        "unicode": unicode_code,
        "description": description,
    }

    # ==== 只有主动查询才写历史，翻页不写 ====
    # ==== 每次主动查询都记一条历史；翻页不写 ====
    if action not in ("prev", "next"):
        History.objects.create(
            session_key=current_session,
            char=char,
            info=info,
        )
        # 当前字已作为最新一条写入；连续重复时导航中仍是同一条
        if history_chars and history_chars[-1] == char:
            nav_index = len(history_chars) - 1
        else:
            history_chars.append(char)
            nav_index = len(history_chars) - 1

    pos = nav_index if nav_index is not None else 0
    has_prev = pos > 0
    has_next = action in ("prev", "next") and pos < len(history_chars) - 1

    return JsonResponse({
        "code": 200,
        "char": char,
        "info": info,
        "fonts": matched_fonts,
        "switched": switched,
        "at_boundary": at_boundary,
        "has_prev": has_prev,
        "has_next": has_next,
        "nav_index": nav_index,
    })

def historyUI(request):
    current_session = request.session.session_key
    history_qs = (
        History.objects.filter(session_key=current_session).order_by('-create_time')
        if current_session else History.objects.none()
    )
    page_obj = Paginator(history_qs, _HISTORY_PAGE_SIZE).get_page(request.GET.get('page'))

    # 给每一条记录匹配一套用于展示的字体
    for data in page_obj.object_list:
        data.matched_font_url = None
        data.font_name = None
        for filename in _fonts_for_char(data.char):
            data.matched_font_url = f"/static/font/{filename}"
            data.font_name = os.path.splitext(filename)[0]
            break

    context = {'datas': page_obj.object_list, 'page_obj': page_obj}
    return render(request, 'xiaozhuanHistoryList.html', context=context)

def delete_history(request):
    if request.method == "POST":
        current_session = request.session.session_key
        if current_session:
            # 只删自己的
            History.objects.filter(session_key=current_session).delete()
    return redirect("xiaozhuan22:historyUI")

# 批量导出小篆字形到 Word 文档
# 小篆字形的红色（较醒目、打印也清晰）
_XZ_RED = (200, 40, 40, 255)

# 单批最多渲染的字符数，超出后要求前端分批请求
_MAX_EXPORT_CHARS = 1000

# 上传文档大小上限（20MB）与可提取文字上限
_MAX_UPLOAD_BYTES = 20 * 1024 * 1024
_MAX_DOC_CHARS = 200000


@lru_cache(maxsize=32)
def _load_image_font(font_path, pixel_size):
    """缓存 PIL 字体对象，避免每个字都重新解析字体文件"""
    return ImageFont.truetype(font_path, pixel_size)


@lru_cache(maxsize=512)
def _render_char_png_bytes(char, font_path, size, color):
    """渲染单个字形的 PNG 字节，重复字直接命中缓存"""
    try:
        font = _load_image_font(font_path, int(size * 0.82))
    except Exception as e:
        logger.warning("加载字体失败 %s: %s", font_path, e)
        return None

    # 白底 —— 在 Word 中显示、打印都稳定
    img = Image.new('RGB', (size, size), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    try:
        bbox = draw.textbbox((0, 0), char, font=font)
        w = bbox[2] - bbox[0]
        h = bbox[3] - bbox[1]
        x = (size - w) / 2 - bbox[0]
        y = (size - h) / 2 - bbox[1]
    except Exception:
        x, y = 0, 0

    draw.text((x, y), char, font=font, fill=color)

    buf = BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()


def _render_char_png(char, font_path, size=240, color=_XZ_RED):
    """把单个汉字用小篆字体渲染成 PNG 图片，返回 BytesIO"""
    data = _render_char_png_bytes(char, font_path, size, color)
    return BytesIO(data) if data else None


def _parse_color(value, default=_XZ_RED):
    """把 #RRGGBB 形式的颜色值转成 RGBA 元组，非法时使用默认色"""
    value = (value or "").strip().lstrip('#')
    if len(value) == 6:
        try:
            return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4)) + (255,)
        except ValueError:
            pass
    return default


def _normalize_text(raw, keep_punct=True):
    """去掉空白字符；keep_punct 为 False 时只保留汉字"""
    text = re.sub(r'\s+', '', raw)
    if not keep_punct:
        text = ''.join(c for c in text if '\u4e00' <= c <= '\u9fff')
    return text


def export_word(request):
    """
    批量导出小篆字形为 Word 文档（超过单批上限时自动分批渲染）
    GET / POST 参数：chars —— 待导出的文本
                     punct —— 是否保留标点符号（1 保留 / 0 不保留）
                     color —— 字形颜色（#RRGGBB，默认朱红）
    长文本建议使用 POST，避免超出 URL 长度限制
    """
    params = request.POST if request.method == "POST" else request.GET
    raw = params.get("chars", "").strip()
    if not raw:
        return JsonResponse({"code": 400, "msg": "请输入要导出的文本"})

    keep_punct = params.get("punct", "1") != "0"
    color = _parse_color(params.get("color"))

    # 过滤掉所有空白字符，按需保留标点符号
    text = _normalize_text(raw, keep_punct)
    if not text:
        msg = "未识别到有效字符" if keep_punct else "未识别到汉字（已关闭标点符号）"
        return JsonResponse({"code": 400, "msg": msg})

    if len(text) > _MAX_EXPORT_CHARS:
        return JsonResponse({
            "code": 413,
            "msg": f"单次最多导出 {_MAX_EXPORT_CHARS} 个字符，请分批导出",
        }, status=413)

    # 单批文本，前端负责按上限拆分后逐批请求
    speak_base = request.build_absolute_uri(reverse('xiaozhuan22:speak'))
    buf = _build_xiaozhuan_docx(
        list(text), keep_punct=keep_punct, color=color, speak_base=speak_base
    )
    if buf is None:
        return JsonResponse({"code": 500, "msg": "字体文件夹为空或不存在"})

    filename = f'小篆字形导出_{timezone.now().strftime("%Y%m%d_%H%M%S")}.docx'

    return FileResponse(
        buf,
        as_attachment=True,
        filename=filename,
        content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    )


def speak_page(request):
    """朗读页面：用浏览器语音朗读导出文档的内容"""
    token = request.GET.get('token', '').strip()
    clip = SpeechClip.objects.filter(token=token).first() if token else None
    if clip is None:
        return HttpResponse('朗读内容不存在或已失效', status=404)
    return render(request, 'speak.html', {
        'text': clip.text,
        'char_count': len(clip.text),
    })


def _add_xiaozhuan_table(doc, char_list, font_dir, color):
    """把一批字符渲染成表格追加到文档，返回未收录的汉字列表"""
    # 表格：6 列
    COLS = 6
    rows = (len(char_list) + COLS - 1) // COLS
    table = doc.add_table(rows=rows, cols=COLS)
    table.style = 'Table Grid'
    table.alignment = WD_TABLE_ALIGNMENT.CENTER

    not_found = []

    for idx, char in enumerate(char_list):
        cell = table.cell(idx // COLS, idx % COLS)

        # 第一个段落
        p_img = cell.paragraphs[0]
        p_img.text = ""

        # 判断是不是汉字
        is_hanzi = ('\u4e00' <= char <= '\u9fff')

        if is_hanzi:
            # ================= 处理汉字 =================
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER

            img_buf = None
            for filename in _fonts_for_char(char):
                img_buf = _render_char_png(
                    char, os.path.join(font_dir, filename), color=color
                )
                if img_buf:
                    break

            if img_buf:
                run = p_img.add_run()
                run.add_picture(img_buf, width=Cm(2.1))
            else:
                not_found.append(char)
                run = p_img.add_run('—')
                _set_run_font(run, '宋体', color=(0xcc, 0xcc, 0xcc))

            # 汉字下方的楷书对照
            p_kai = cell.add_paragraph()
            p_kai.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r_kai = p_kai.add_run(char)
            _set_run_font(r_kai, '楷体', 9, (0x88, 0x88, 0x88))

        else:
            # ================= 处理标点符号 =================
            # 1. 单元格内容靠下对齐
            cell.vertical_alignment = WD_ALIGN_VERTICAL.BOTTOM
            # 2. 段落文字靠左对齐
            p_img.alignment = WD_ALIGN_PARAGRAPH.LEFT
            # 3. 左侧稍微缩进一点，不要紧贴边框（模拟正常书写）
            p_img.paragraph_format.left_indent = Cm(0.3)
            # 4. 底部留出一点点空白
            p_img.paragraph_format.space_after = Pt(5)

            # 渲染所选颜色的标点
            run = p_img.add_run(char)
            _set_run_font(run, '楷体', 28, color[:3])

            # 注意：这里刻意不添加下方的汉字对照 p_kai 段落

    return not_found


def _upgrade_docx_compatibility(doc):
    """将文档兼容模式设为 Word 2013+，避免 Word 打开时提示升级文件格式"""
    settings_el = doc.settings.element
    compat = settings_el.find(qn('w:compat'))
    if compat is None:
        compat = OxmlElement('w:compat')
        settings_el.append(compat)
    for item in compat.findall(qn('w:compatSetting')):
        if item.get(qn('w:name')) == 'compatibilityMode':
            item.set(qn('w:val'), '15')
            return
    item = OxmlElement('w:compatSetting')
    item.set(qn('w:name'), 'compatibilityMode')
    item.set(qn('w:uri'), 'http://schemas.microsoft.com/office/word')
    item.set(qn('w:val'), '15')
    compat.append(item)


def _add_hyperlink(paragraph, url, text):
    """向段落中添加可点击的超链接"""
    r_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    hyperlink = OxmlElement('w:hyperlink')
    hyperlink.set(qn('r:id'), r_id)
    run = OxmlElement('w:r')
    r_pr = OxmlElement('w:rPr')
    color = OxmlElement('w:color')
    color.set(qn('w:val'), '1A6FB5')
    r_pr.append(color)
    u = OxmlElement('w:u')
    u.set(qn('w:val'), 'single')
    r_pr.append(u)
    b = OxmlElement('w:b')
    r_pr.append(b)
    run.append(r_pr)
    t = OxmlElement('w:t')
    t.text = text
    t.set(qn('xml:space'), 'preserve')
    run.append(t)
    hyperlink.append(run)
    paragraph._p.append(hyperlink)


def _build_xiaozhuan_docx(char_list, source_label=None, keep_punct=True, color=_XZ_RED, speak_base=None):
    """把字符列表渲染成小篆 Word 文档，返回 BytesIO；字体不可用时返回 None"""
    font_dir = os.path.join(settings.BASE_DIR, 'static', 'font')
    if not os.path.exists(font_dir):
        return None

    if not get_all_fonts():
        return None

    # ---------- 创建 Word 文档 ----------
    doc = Document()
    _upgrade_docx_compatibility(doc)
    for section in doc.sections:
        section.left_margin = Cm(1.8)
        section.right_margin = Cm(1.8)
        section.top_margin = Cm(2)
        section.bottom_margin = Cm(2)

    # 标题
    title = doc.add_heading('', level=1)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r_title = title.add_run('小篆字形导出')
    _set_run_font(r_title, '黑体', 22, (0x1b, 0x24, 0x30))

    total = len(char_list)

    # 副标题
    info = doc.add_paragraph()
    info.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle = f'共 {total} 个字符　·　小篆字形{"与标点" if keep_punct else ""}以所选颜色呈现'
    if source_label:
        subtitle += f'　·　来源：{source_label}'
    r = info.add_run(subtitle)
    _set_run_font(r, '宋体', 10.5, (0x7d, 0x87, 0x98))

    # 朗读入口：保存文本并插入网页朗读链接
    if speak_base:
        token = secrets.token_hex(16)
        SpeechClip.objects.create(token=token, text=''.join(char_list))
        link_p = doc.add_paragraph()
        link_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _add_hyperlink(link_p, f'{speak_base}?token={token}', '🔊 朗读全文')
        hint = link_p.add_run('　（点击后自动在浏览器中朗读，需保持本地服务运行）')
        _set_run_font(hint, '宋体', 9, (0x99, 0x99, 0x99))

    doc.add_paragraph()

    not_found = _add_xiaozhuan_table(doc, char_list, font_dir, color)

    # 未收录说明
    if not_found:
        doc.add_paragraph()
        p = doc.add_paragraph()
        preview = "、".join(not_found[:50])
        extra = "" if len(not_found) <= 50 else " 等"
        r = p.add_run(
            f'注：{preview}{extra} 共 {len(not_found)} 个汉字在现有小篆字库中暂未收录，未在表格中渲染字形。'
        )
        _set_run_font(r, '宋体', 9, (0x99, 0x99, 0x99))

    # 页脚说明
    doc.add_paragraph()
    foot = doc.add_paragraph()
    foot.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = foot.add_run('本文件由「汉字字形信息管理系统」自动生成')
    _set_run_font(r, '宋体', 9, (0xbb, 0xbb, 0xbb))

    # ---------- 输出 ----------
    buf = BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf

def _set_run_font(run, font_name='宋体', size=None, color=None):
    """强制设置字体，包括中文字体（eastAsia），防止 Word 中汉字变成方块"""
    run.font.name = font_name
    run._element.rPr.rFonts.set(qn('w:eastAsia'), font_name)
    if size:
        run.font.size = Pt(size)
    if color:
        run.font.color.rgb = RGBColor(*color)


def _extract_docx_text(stream):
    """提取 Word 文档中的文字（正文段落 + 表格内容）"""
    doc = Document(stream)
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.extend(p.text for p in cell.paragraphs)
    return "\n".join(parts)


def _extract_pdf_text(stream):
    """提取 PDF 文档中的文字（扫描版 PDF 无文字层，无法提取）"""
    from pypdf import PdfReader
    reader = PdfReader(stream)
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def extract_document(request):
    """
    上传 Word / PDF 文档并提取文字，供前端按批逐个生成小篆 Word 文档
    POST 参数：file —— .docx 或 .pdf 文件
              punct —— 是否保留标点符号（1 保留 / 0 不保留）
    """
    if request.method != "POST":
        return JsonResponse({"code": 405, "msg": "请使用 POST 上传文档"})

    upload = request.FILES.get("file")
    if not upload:
        return JsonResponse({"code": 400, "msg": "请选择要上传的文档"})

    ext = os.path.splitext(upload.name)[1].lower()
    if ext not in (".docx", ".pdf"):
        return JsonResponse({"code": 400, "msg": "仅支持 .docx 或 .pdf 格式的文档"})

    if upload.size > _MAX_UPLOAD_BYTES:
        return JsonResponse({
            "code": 413,
            "msg": f"文档不能超过 {_MAX_UPLOAD_BYTES // 1024 // 1024}MB",
        }, status=413)

    try:
        raw = _extract_docx_text(upload) if ext == ".docx" else _extract_pdf_text(upload)
    except Exception as e:
        return JsonResponse({"code": 400, "msg": f"文档解析失败：{e}"})

    keep_punct = request.POST.get("punct", "1") != "0"
    text = _normalize_text(raw, keep_punct)
    if not text:
        msg = "文档中未识别到文字，若是扫描版 PDF 请改用 Word 文档" if keep_punct \
            else "文档中未识别到汉字（已关闭标点符号）"
        return JsonResponse({"code": 400, "msg": msg})

    if len(text) > _MAX_DOC_CHARS:
        return JsonResponse({
            "code": 413,
            "msg": f"文档文字过多（超过 {_MAX_DOC_CHARS} 字），请拆分后再上传",
        }, status=413)

    return JsonResponse({
        "code": 200,
        "text": text,
        "filename": os.path.basename(upload.name),
    })
