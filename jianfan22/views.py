import logging

from django.http import JsonResponse
from django.core.paginator import Paginator
from django.shortcuts import render, redirect

from jianfan22 import converter
from jianfan22.models import History

logger = logging.getLogger(__name__)

# 历史页每个方向每页条数
_HISTORY_PAGE_SIZE = 60

# Create your views here.


def UI(request):
    return render(request, 'jianfanUI.html')


def _save_history(request, text, results, mode, convert_type):
    """保存历史记录，失败不影响主流程。"""
    try:
        if not request.session.session_key:
            request.session.create()
        History.objects.create(
            input=text,
            output=results,
            mode=mode,
            convert_type=convert_type,
            session_key=request.session.session_key,
        )
    except Exception:
        logger.exception("保存简繁转换历史失败")


def convert(request):
    """统一转换入口。

    type=single：单字查询，返回全部候选；
    type=text：文本转换，返回单个结果。
    """
    text = request.GET.get("text", "").strip()
    mode = request.GET.get("mode", "s2t")
    convert_type = request.GET.get("type", "text")

    if mode not in converter.MODES:
        return JsonResponse({"code": 400, "msg": "mode参数错误", "result": []})

    if convert_type == "single":
        return _convert_single(request, text, mode)
    if convert_type == "text":
        return _convert_text(request, text, mode)
    return JsonResponse({"code": 400, "msg": "type参数错误", "result": []})


def _convert_single(request, text, mode):
    if not converter.is_cjk_char(text):
        return JsonResponse({
            "code": 400,
            "msg": "单字模式一次只能输入一个汉字",
            "result": [],
        })

    detected = converter.detect(text)
    if mode == "s2t" and detected == "trad":
        return JsonResponse({
            "code": 400,
            "msg": "当前为「简体 → 繁体」模式，该字是繁体字，请切换模式",
            "result": [],
        })
    if mode == "t2s" and detected == "simp":
        return JsonResponse({
            "code": 400,
            "msg": "当前为「繁体 → 简体」模式，该字是简体字，请切换模式",
            "result": [],
        })

    results = converter.convert_char(text, mode)
    if not results:
        return JsonResponse({
            "code": 200,
            "msg": "该字为简繁同形字，无需转换",
            "result": [],
        })
    _save_history(request, text, results, mode, "single")
    return JsonResponse({"code": 200, "msg": "ok", "result": results})


def _convert_text(request, text, mode):
    if not text:
        return JsonResponse({"code": 400, "msg": "请输入待转换文字", "result": []})

    detected = converter.detect(text)
    if mode == "s2t" and detected in ("trad", "mixed"):
        return JsonResponse({
            "code": 400,
            "msg": "当前为「简体 → 繁体」模式，输入内容包含繁体字，请切换模式或修改输入",
            "result": [],
        })
    if mode == "t2s" and detected in ("simp", "mixed"):
        return JsonResponse({
            "code": 400,
            "msg": "当前为「繁体 → 简体」模式，输入内容包含简体字，请切换模式或修改输入",
            "result": [],
        })

    result = converter.convert_text(text, mode)
    _save_history(request, text, [result], mode, "text")
    return JsonResponse({"code": 200, "msg": "ok", "result": result})


def historyUI(request):
    current_session = request.session.session_key

    if current_session:
        s2t_qs = History.objects.filter(mode='s2t', session_key=current_session).order_by('-create_time')
        t2s_qs = History.objects.filter(mode='t2s', session_key=current_session).order_by('-create_time')
    else:
        s2t_qs = t2s_qs = History.objects.none()

    s2t_page = Paginator(s2t_qs, _HISTORY_PAGE_SIZE).get_page(request.GET.get('s2t_page'))
    t2s_page = Paginator(t2s_qs, _HISTORY_PAGE_SIZE).get_page(request.GET.get('t2s_page'))

    context = {
        's2t_datas': s2t_page.object_list,
        't2s_datas': t2s_page.object_list,
        's2t_page_obj': s2t_page,
        't2s_page_obj': t2s_page,
        's2t_total': s2t_page.paginator.count,
        't2s_total': t2s_page.paginator.count,
    }
    return render(request, 'jianfanHistoryList.html', context=context)


def delete_history(request):
    if request.method == "POST":
        current_session = request.session.session_key
        if current_session:
            # 只删自己的
            History.objects.filter(session_key=current_session).delete()
    return redirect("jianfan22:historyUI")
