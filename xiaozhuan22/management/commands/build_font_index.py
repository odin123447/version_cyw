# -*- coding: utf-8 -*-
"""扫描 static/font 下的字体，生成离线字库索引。"""
import json
import os

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from xiaozhuan22.font_index import INDEX_PATH, is_hanzi
from xiaozhuan22.views import get_all_fonts, get_font_cmap


class Command(BaseCommand):
    help = '扫描 static/font 生成字库索引（char -> 字体列表）'

    def add_arguments(self, parser):
        parser.add_argument('--output', default=INDEX_PATH, help='索引输出路径')

    def handle(self, *args, **options):
        fonts = get_all_fonts()
        if not fonts:
            self.stderr.write('未找到任何字体文件，请检查 static/font')
            return

        font_dir = os.path.join(settings.BASE_DIR, 'static', 'font')

        positions = {}
        for idx, filename in enumerate(fonts):
            cmap = get_font_cmap(os.path.join(font_dir, filename))
            for cp in cmap:
                ch = chr(cp)
                if is_hanzi(ch):
                    positions.setdefault(ch, []).append(idx)
            self.stdout.write(f'  {filename}: {len(cmap)} 个码点')

        payload = {
            'generated_at': timezone.now().isoformat(timespec='seconds'),
            'fonts': fonts,
            'index': {ch: positions[ch] for ch in sorted(positions)},
        }

        out_path = options['output']
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, separators=(',', ':'))

        self.stdout.write(self.style.SUCCESS(
            f'索引生成完成：{len(positions)} 个汉字，输出到 {out_path}'
        ))
