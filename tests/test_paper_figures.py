import unittest
from unittest.mock import Mock

from paperpusher.paper_figures import caption_blocks, caption_key, reconcile


class FigureInventory(unittest.TestCase):
    def test_mixed_chart_text_appendix_and_inline_reference(self):
        texts = ["axis label", "Figure A.1 | Ablation results.", "A second line.",
                 "Figure 4. The method also performs well."]
        page = Mock()
        page.get_text.return_value = {"blocks": [{"lines": [
            {"spans": [{"text": text}], "bbox": (0, i, 10, i+1)}
            for i, text in enumerate(texts)]}]}
        captions = list(caption_blocks(page))
        self.assertEqual(len(captions), 1)
        self.assertEqual(caption_key({"caption": captions[0][4]}), "A.1")

    def test_partial_html_does_not_replace_pdf_inventory(self):
        pdf = [{"url": "page1", "caption": "Figure 1 | Vector drawing"},
               {"url": "page2", "caption": "Figure A1 | Appendix"}]
        html = [{"url": "bitmap", "caption": "Figure 1: Vector drawing"},
                {"url": "extra", "caption": "Figure S2: Supplement"}]
        self.assertEqual(reconcile(pdf, html), pdf + [html[1]])
