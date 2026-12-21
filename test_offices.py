import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import openpyxl

import import_tax_offices as tax
import import_zus as zus
from import_common import Snapshot, Unchanged
from office_helpers import download
from test_import_common import Response


class OfficeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_scoped_discovery_and_unchanged(self):
        landing = zus.LANDING_URL
        html = b'<a href="/wrong">Pobierz baze .xls</a><div class="zus-branches-results-download"><a href="/file">Pobierz baz\xc4\x99 *.xls</a></div>'
        source = 'https://www.zus.pl/file'
        snapshot = Snapshot(self.root)
        with patch.object(snapshot, 'probe', side_effect=[Response(html, url=landing), Response(b'workbook', url=source)]):
            path = download(snapshot, landing, 'zus-branches-results-download', None,
                            lambda text: 'pobierz bazę' in text and '.xls' in text, 'zus.pl')
        self.assertEqual(path.read_bytes(), b'workbook')
        self.assertEqual(snapshot.notes['landing_page'], landing)
        previous = snapshot.sources
        snapshot = Snapshot(self.root, previous)
        with patch.object(snapshot, 'probe', side_effect=[Response(html, url=landing), Response(b'workbook', url=source)]):
            with self.assertRaises(Unchanged):
                download(snapshot, landing, 'zus-branches-results-download', None,
                         lambda text: 'pobierz bazę' in text and '.xls' in text, 'zus.pl')

    def test_discovery_rejects_ambiguous_and_foreign(self):
        for html in (b'<div class="scope"><a href="/a">xlsx</a><a href="/b">xlsx</a></div>',
                     b'<div class="scope"><a href="https://zus.pl/a">xlsx</a></div>'):
            snapshot = Snapshot(self.root)
            with patch.object(snapshot, 'probe', return_value=Response(html, url=tax.LANDING_URL)):
                with self.assertRaises(ValueError):
                    download(snapshot, tax.LANDING_URL, 'scope', None, lambda t: 'xlsx' in t, 'gov.pl')

    def tax_workbook(self, rows):
        book = openpyxl.Workbook()
        book.active.title = 'Arkusz1'
        book.active.append(tax.HEADERS)
        for row in rows:
            book.active.append(row)
        path = self.root / 'book.xlsx'
        book.save(path)
        return path

    def test_tax_filters_and_preserves_codes(self):
        row = ['region', 'US', 'Urząd', '00-001', 'Miasto', 'Ulica', '1', 'Miasto', '', '', '', '0020', '']
        other = row.copy()
        other[1] = 'UCS'
        with patch.object(tax, 'MIN_OFFICES', 1):
            self.assertEqual(tax.parse(self.tax_workbook([other, row])), [tuple(row)])
            bad = row.copy()
            bad[11] = ''
            with self.assertRaisesRegex(ValueError, 'Incomplete'):
                tax.parse(self.tax_workbook([bad]))
            with self.assertRaisesRegex(ValueError, 'duplicate'):
                tax.parse(self.tax_workbook([row, row]))
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            tax.parse(self.tax_workbook([row]))

    def test_zus_blocks_and_schema(self):
        rows = [['ZUS Oddział w A', ''], ['Adres', 'Telefony'], ['00-001 A', ''], ['ul. B 1', '']]

        class Sheet:
            nrows = len(rows)
            ncols = 2

            def cell_value(self, row, col):
                return rows[row][col]

        class Book:
            def sheet_names(self):
                return ['zus_jednostki']

            def sheet_by_index(self, index):
                return Sheet()

        with patch.object(zus.xlrd, 'open_workbook', return_value=Book()), patch.object(zus, 'MIN_OFFICES', 1):
            self.assertEqual(zus.parse('unused'), [('ZUS Oddział w A', '00-001', 'A', 'ul. B 1')])
            rows[2][0] = 'invalid'
            with self.assertRaisesRegex(ValueError, 'Invalid'):
                zus.parse('unused')

    def test_build_writes_text_columns(self):
        row = ['region', 'US', 'Urząd', '00-001', 'Miasto', 'Ulica', '1', 'Miasto', '', '', '', '0020', '']
        path = self.tax_workbook([row])
        with sqlite3.connect(':memory:') as db, patch.object(tax, 'download', return_value=path), patch.object(tax, 'MIN_OFFICES', 1):
            tax.build(db, None, None)
            self.assertEqual(db.execute('SELECT code, typeof(code) FROM tax_offices').fetchone(), ('0020', 'text'))


if __name__ == '__main__':
    unittest.main()
