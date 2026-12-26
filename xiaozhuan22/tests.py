import os
import unittest
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase

from xiaozhuan22.models import History

FONT_DIR = settings.BASE_DIR / 'static' / 'font'
FONT_FILES = [
    name for name in os.listdir(FONT_DIR) if name.lower().endswith(('.ttf', '.otf'))
] if FONT_DIR.exists() else []
HAS_FONTS = bool(FONT_FILES)


@unittest.skipUnless(HAS_FONTS, '缺少字体文件，跳过依赖字库的测试')
class ConvertViewTests(TestCase):
    def test_convert_returns_info_and_fonts(self):
        data = self.client.get('/xiaozhuan22/convert', {'char': '一'}).json()
        self.assertEqual(data['code'], 200)
        self.assertEqual(data['info']['unicode'], 'U+4E00')
        self.assertTrue(data['fonts'])
        self.assertTrue(all(f['url'].startswith('/xiaozhuan22/get_subset_font/') for f in data['fonts']))

    def test_convert_rejects_invalid_input(self):
        for value in ('一二', 'abc', '', '，'):
            self.assertEqual(
                self.client.get('/xiaozhuan22/convert', {'char': value}).json()['code'], 400
            )

    def test_repeated_query_stores_each_record(self):
        self.client.get('/xiaozhuan22/convert', {'char': '一'})
        self.client.get('/xiaozhuan22/convert', {'char': '一'})
        self.assertEqual(History.objects.filter(char='一').count(), 2)

    def test_navigation_skips_consecutive_duplicates(self):
        for char in ('一', '二', '二', '三'):
            self.client.get('/xiaozhuan22/convert', {'char': char})

        self.assertEqual(History.objects.filter(char='二').count(), 2)

        data = self.client.get(
            '/xiaozhuan22/convert', {'char': '三', 'action': 'prev'}
        ).json()
        self.assertEqual(data['char'], '二')

        data = self.client.get(
            '/xiaozhuan22/convert', {'char': '二', 'action': 'prev'}
        ).json()
        self.assertEqual(data['char'], '一')
        self.assertFalse(data['has_prev'])
        self.assertTrue(data['has_next'])

    def test_history_page_renders(self):
        self.client.get('/xiaozhuan22/convert', {'char': '一'})
        self.assertEqual(self.client.get('/xiaozhuan22/historyUI').status_code, 200)

    def test_font_endpoint_blocks_path_traversal(self):
        for name in ('../../db.sqlite3', '../font/乱痕小篆.ttf', r'c:\windows\win.ini'):
            data = self.client.get(
                '/xiaozhuan22/get_subset_font/', {'char': '一', 'font': name}
            ).json()
            self.assertEqual(data['code'], 404)

    def test_font_endpoint_rejects_bad_char(self):
        data = self.client.get(
            '/xiaozhuan22/get_subset_font/', {'char': '一二', 'font': FONT_FILES[0]}
        ).json()
        self.assertEqual(data['code'], 400)

    def test_font_endpoint_returns_valid_subset(self):
        from fontTools.ttLib import TTFont
        from io import BytesIO

        resp = self.client.get(
            '/xiaozhuan22/get_subset_font/', {'char': '一', 'font': FONT_FILES[0]}
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'font/ttf')

        font = TTFont(BytesIO(resp.content))
        covered = any(
            table.isUnicode() and ord('一') in table.cmap for table in font['cmap'].tables
        )
        self.assertTrue(covered)
        self.assertLess(font['maxp'].numGlyphs, 10)


class ExportLimitTests(TestCase):
    def test_export_rejects_too_many_chars(self):
        resp = self.client.post('/xiaozhuan22/export-word', {'chars': '一' * 1001})
        self.assertEqual(resp.status_code, 413)
        self.assertEqual(resp.json()['code'], 413)

    def test_upload_rejects_oversize_file(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        with patch('xiaozhuan22.views._MAX_UPLOAD_BYTES', 10):
            upload = SimpleUploadedFile('demo.docx', b'0' * 11)
            resp = self.client.post('/xiaozhuan22/extract-document', {'file': upload})
        self.assertEqual(resp.status_code, 413)
