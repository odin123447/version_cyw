from django.test import TestCase

from jianfan22 import converter
from jianfan22.models import History


class ConverterTests(TestCase):
    def test_detect(self):
        self.assertEqual(converter.detect('头发'), 'simp')
        self.assertEqual(converter.detect('頭髮'), 'trad')
        self.assertEqual(converter.detect('头髮'), 'mixed')
        self.assertEqual(converter.detect('，。'), 'unknown')

    def test_is_cjk_char(self):
        self.assertTrue(converter.is_cjk_char('一'))
        self.assertFalse(converter.is_cjk_char('ab'))
        self.assertFalse(converter.is_cjk_char(''))

    def test_convert_char_keeps_all_variants(self):
        variants = converter.convert_char('发', 's2t')
        self.assertIn('發', variants)
        self.assertIn('髮', variants)
        self.assertNotIn('发', variants)

    def test_convert_char_same_form_returns_empty(self):
        self.assertEqual(converter.convert_char('一', 's2t'), [])

    def test_convert_text_uses_phrase_context(self):
        self.assertEqual(converter.convert_text('头发发财', 's2t'), '頭髮發財')
        self.assertEqual(converter.convert_text('頭髮發財', 't2s'), '头发发财')


class ConvertViewTests(TestCase):
    def test_text_convert_and_history(self):
        resp = self.client.get(
            '/jianfan22/convert', {'text': '头发发财', 'mode': 's2t', 'type': 'text'}
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['result'], '頭髮發財')
        self.assertEqual(History.objects.count(), 1)

    def test_single_convert_rejects_wrong_direction(self):
        resp = self.client.get(
            '/jianfan22/convert', {'text': '發', 'mode': 's2t', 'type': 'single'}
        )
        self.assertEqual(resp.json()['code'], 400)

    def test_bad_mode_and_type(self):
        self.assertEqual(
            self.client.get('/jianfan22/convert', {'text': '一', 'mode': 'x'}).json()['code'], 400
        )
        self.assertEqual(
            self.client.get('/jianfan22/convert', {'text': '一', 'type': 'x'}).json()['code'], 400
        )

    def test_history_page_renders(self):
        self.assertEqual(self.client.get('/jianfan22/historyUI').status_code, 200)
