import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

from aslite import db
import figures
from reading import image_path


def write_pdf(path, pages):
    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(600,800)
        fonts = DictionaryObject()
        fonts[NameObject('/F1')] = DictionaryObject({NameObject('/Type'):NameObject('/Font'),
            NameObject('/Subtype'):NameObject('/Type1'), NameObject('/BaseFont'):NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):fonts})
        stream = DecodedStreamObject()
        stream.set_data(('0 0 1 rg 90 500 200 150 re f BT /F1 11 Tf 70 460 Td ' +
                         ' 0 -18 Td '.join(f'({line}) Tj' for line in text.splitlines()) + ' ET').encode())
        page[NameObject('/Contents')] = writer._add_object(stream)
    writer.write(path)


class FiguresTest(unittest.TestCase):
    def test_bilingual_categories(self):
        self.assertEqual(figures.classify('模型整体架构')[0], '架构图')
        self.assertEqual(figures.classify('消融实验')[0], '消融图')
        self.assertIsNone(figures.classify('Details of the kitchen setup'))

    def test_extract_vectors_and_ignore_mentions(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(db,'DATA',Path(folder)):
            path = Path(folder)/'test.pdf'
            write_pdf(path, ['See Figure 1: Evaluation results', 'Figure 2: Model architecture.',
                             'Fig. 3. Performance results', 'Figure 4: Ablation of the model architecture'])
            items = figures.extract(42, path)
            self.assertEqual([f['page'] for f in items], [2,3,4])
            for item in items:
                self.assertFalse(item['overview'])
                with Image.open(image_path(42,item['url'].split('/')[-1])) as img:
                    self.assertLess(img.height, img.width)
                    self.assertEqual(img.getpixel((img.width//3, img.height//2)), (0,0,255,255))
