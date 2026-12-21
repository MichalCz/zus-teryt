import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

import import_common as common


URL = 'https://www.gov.pl/data'


class Response(io.BytesIO):
    def __init__(self, body=b'data', status=200, headers=None, url=URL):
        super().__init__(body)
        self.status = status
        self.headers = headers or {}
        self.url = url

    def geturl(self):
        return self.url


class CommonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.output = self.root / 'out.sqlite'

    def invoke(self, build, *args, configure=None):
        with patch.object(sys, 'argv', ['importer', '--output', str(self.output), *args]):
            common.run('example', build, configure)

    def test_hash_304_force_and_preservation(self):
        requests = []
        responses = [Response(headers={'ETag': '"v1"', 'Last-Modified': 'yesterday'}),
                     HTTPError(URL, 304, 'Not Modified', {'ETag': '"v1"'}, io.BytesIO()),
                     Response(headers={'ETag': '"v1"'}), Response(), Response(b'new')]

        def open_request(opener, request):
            requests.append(request)
            result = responses.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        def build(db, snapshot, args):
            path = snapshot.fetch(URL, key='source')
            if path is None or snapshot.same('source'):
                snapshot.unchanged()
            db.execute('CREATE TABLE result (value TEXT)')
            db.execute('INSERT INTO result VALUES (?)', (path.read_text(),))
            snapshot.note('extra', 'note')

        with patch('urllib.request.OpenerDirector.open', open_request):
            self.invoke(build)
            original = self.output.read_bytes()
            self.invoke(build)
            self.assertEqual(self.output.read_bytes(), original)
            self.assertEqual(requests[1].get_header('If-none-match'), '"v1"')
            self.assertEqual(requests[1].get_header('If-modified-since'), 'yesterday')
            self.invoke(build)
            self.assertEqual(self.output.read_bytes(), original)
            self.invoke(build, '--force')
            self.assertIsNone(requests[3].get_header('If-none-match'))
            with sqlite3.connect(self.output) as db:
                self.assertEqual(db.execute('SELECT value FROM result').fetchone(), ('data',))
                self.assertEqual(db.execute("SELECT value FROM import_metadata WHERE key='extra'").fetchone(), ('note',))
                self.assertEqual(db.execute('SELECT url, length(sha256) FROM import_sources').fetchone(), (URL, 64))
            preserved = self.output.read_bytes()

            def failing(db, snapshot, args):
                snapshot.fetch(URL)
                raise RuntimeError('broken')

            with self.assertRaisesRegex(SystemExit, 'broken'):
                self.invoke(failing)
            self.assertEqual(self.output.read_bytes(), preserved)
            self.assertEqual(list(self.root.iterdir()), [self.output])

    def test_option_identity_and_no_sources(self):
        def configure(parser):
            parser.add_argument('--variant', default='a')

        def build(db, snapshot, args):
            if snapshot.previous('key'):
                snapshot.unchanged()
            path = self.root / 'input'
            path.write_bytes(args.variant.encode())
            snapshot.record('key', URL, path)
            db.execute('CREATE TABLE result (value TEXT)')
            db.execute('INSERT INTO result VALUES (?)', (args.variant,))

        self.invoke(build, configure=configure)
        self.invoke(build, '--variant', 'b', configure=configure)
        with sqlite3.connect(self.output) as db:
            self.assertEqual(db.execute('SELECT value FROM result').fetchone(), ('b',))
        original = self.output.read_bytes()
        with self.assertRaisesRegex(SystemExit, 'did not record'):
            self.invoke(lambda db, snapshot, args: None)
        self.assertEqual(self.output.read_bytes(), original)

    def test_official_boundary_and_redirect(self):
        snapshot = common.Snapshot(self.root)
        for url in ('http://gov.pl/x', 'https://gov.pl.evil.test/',
                    'https://evilgov.pl/', 'https://user@gov.pl/',
                    'https://gov.pl:444/', 'https://example.com/'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                snapshot.probe(url)
        handler = common._SafeRedirect()
        with self.assertRaises(ValueError):
            handler.redirect_request(Request(URL), None, 302, 'Found', {}, 'https://evil.test/')
        with patch.object(snapshot._opener, 'open', return_value=Response(url='https://zus.pl/')):
            with snapshot.probe('https://sub.zus.pl/') as response:
                self.assertEqual(response.geturl(), 'https://zus.pl/')

    def test_unexpected_304_and_invalid_record(self):
        snapshot = common.Snapshot(self.root)
        with patch.object(snapshot._opener, 'open', return_value=Response(status=304)):
            with self.assertRaisesRegex(ValueError, 'Unexpected 304'):
                snapshot.fetch(URL)
        path = self.root / 'input'
        path.write_bytes(b'data')
        with self.assertRaises(ValueError):
            snapshot.record('x', URL, path, final_url='https://evil.test/')


if __name__ == '__main__':
    unittest.main()
