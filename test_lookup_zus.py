import contextlib
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest

import lookup_zus as lookup


class LookupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'audit #1.sqlite'
        with sqlite3.connect(self.path) as db:
            db.executescript('''
                CREATE TABLE postcode_results (postcode TEXT PRIMARY KEY, status TEXT, branch TEXT);
                CREATE TABLE mapping_results (postcode TEXT, terc TEXT, simc TEXT,
                    address_count INTEGER, status TEXT, branch TEXT);
                INSERT INTO postcode_results VALUES ('16-400', 'resolved', 'ZUS Oddział w Białymstoku');
                INSERT INTO postcode_results VALUES ('16-401', 'partial', NULL);
                INSERT INTO postcode_results VALUES ('16-402', 'resolved', '  ');
                INSERT INTO mapping_results VALUES ('16-401', '2001011', '1234567', 5,
                    'resolved', 'ZUS Oddział w Białymstoku');
                INSERT INTO mapping_results VALUES ('16-401', '2001022', '7654321', 2,
                    'unresolved', NULL);
            ''')

    def run_cli(self, postcode, *options, path=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = lookup.main([postcode, '--audit', str(path or self.path), *options])
        return code, out.getvalue(), err.getvalue()

    def test_resolved_and_normalization(self):
        for value in ('16-400', '16400'):
            with self.subTest(value=value):
                code, out, err = self.run_cli(value)
                self.assertEqual(code, 0)
                self.assertIn('status=resolved', out)
                self.assertIn('ZUS Oddział w Białymstoku', out)
                self.assertEqual(err, '')

    def test_partial_explanation_is_not_assignment(self):
        code, out, _ = self.run_cli('16-401', '--explain')
        self.assertEqual(code, 1)
        self.assertIn('16-401: status=partial\n', out)
        self.assertIn('TERC=2001011, SIMC=1234567, addresses=5, status=resolved, branch=ZUS', out)
        self.assertIn('TERC=2001022, SIMC=7654321, addresses=2, status=unresolved', out)

    def test_blank_resolved_branch_and_unobserved(self):
        self.assertEqual(self.run_cli('16-402')[0], 1)
        code, out, _ = self.run_cli('16-999', '--explain')
        self.assertEqual(code, 1)
        self.assertIn('not observed', out)
        self.assertIn('none', out)

    def test_missing_database_does_not_create_it(self):
        path = self.path.parent / 'missing.sqlite'
        code, _, err = self.run_cli('16-400', path=path)
        self.assertEqual(code, 2)
        self.assertIn('Rebuild', err)
        self.assertFalse(path.exists())

    def test_bad_input(self):
        for value in ('１６４００', '١٦٤٠٠', '16 400', '1-6400', '16-400 ', ''):
            with self.subTest(value=value):
                code, _, err = self.run_cli(value)
                self.assertEqual(code, 2)
                self.assertIn('postcode', err)

    def test_invalid_database_and_schema(self):
        for contents in (b'not sqlite', b''):
            with self.subTest(contents=contents):
                path = self.path.parent / 'bad.sqlite'
                path.write_bytes(contents)
                self.assertEqual(self.run_cli('16-400', path=path)[0], 2)


if __name__ == '__main__':
    unittest.main()
