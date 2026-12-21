import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs
from unittest.mock import patch
import zipfile

import import_teryt as adapter
from import_common import Snapshot, Unchanged


ROWS = {
    'terc': '02;01;01;1;Żary;gmina;2026-01-01',
    'simc': '02;01;01;1;01;1;Żary;0000001;0000001;2026-01-01',
    'ulic': '02;01;01;1;0000001;00001;ul.;Żółwia;;2026-01-01',
}


def fixtures(directory):
    paths = {}
    for name, (columns, _) in adapter.REGISTRIES.items():
        path = Path(directory) / (name + '.zip')
        text = columns.replace(' ', ';') + ';\n' + ROWS[name] + ';\n'
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr(name + '.csv', text.encode('cp1250' if name == 'simc' else 'utf-8-sig'))
        paths[name] = path
    return paths


class AdapterTests(unittest.TestCase):
    def test_import_and_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            paths = fixtures(temp)
            args = SimpleNamespace()
            snapshot = Snapshot(temp)
            def fake_download(current, name):
                current.record(name, adapter.SOURCE_URL, paths[name])
                return paths[name]
            with patch.object(adapter, 'download', side_effect=fake_download):
                with sqlite3.connect(':memory:') as db:
                    adapter.build(db, snapshot, args)
                    self.assertEqual(db.execute('select woj, nazwa from terc').fetchone(), ('02', 'Żary'))
                    self.assertEqual(db.execute('select sym from simc').fetchone(), ('0000001',))
                    self.assertEqual(db.execute('select sym_ul, nazwa_1 from ulic').fetchone(), ('00001', 'Żółwia'))
                with sqlite3.connect(':memory:') as db, self.assertRaises(Unchanged):
                    adapter.build(db, Snapshot(temp, snapshot.sources), args)

    def test_invalid_and_empty_csv(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'bad.csv'
            for content in ('wrong;header\n', adapter.REGISTRIES['terc'][0].replace(' ', ';') + '\n',
                            adapter.REGISTRIES['terc'][0].replace(' ', ';') + '\n;01;01;1;x;y;2026\n'):
                path.write_text(content, encoding='utf-8')
                with sqlite3.connect(':memory:') as db, self.assertRaises(ValueError):
                    adapter.import_csv(db, 'terc', path)

    def test_postback_uses_fresh_form_state(self):
        class Response(io.BytesIO):
            def geturl(self):
                return adapter.SOURCE_URL

        class FakeSnapshot:
            def probe(self, url):
                return Response(b'<form id="form1" method="post" action="./pliki_pelne.aspx">'
                                b'<input type="hidden" name="__VIEWSTATE" value="state">'
                                b'<input name="ctl00$body$TBData" value="18 grudnia 2026"></form>')

            def fetch(self, url, **kwargs):
                self.url, self.kwargs = url, kwargs
                return 'archive'

        snapshot = FakeSnapshot()
        self.assertEqual(adapter.download(snapshot, 'terc'), 'archive')
        self.assertEqual(snapshot.url, adapter.SOURCE_URL)
        self.assertFalse(snapshot.kwargs['conditional'])
        self.assertEqual(snapshot.kwargs['method'], 'POST')
        fields = parse_qs(snapshot.kwargs['data'].decode(), keep_blank_values=True)
        self.assertEqual(fields['__EVENTTARGET'], ['ctl00$body$BTERCUrzedowyPobierz'])
        self.assertEqual(fields['__EVENTARGUMENT'], [''])
        self.assertEqual(fields[adapter.DATE_FIELD], ['18 grudnia 2026'])
        self.assertEqual(fields['__VIEWSTATE'], ['state'])


if __name__ == '__main__':
    unittest.main()
