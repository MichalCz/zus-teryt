import io
import sqlite3
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import zipfile

import import_postcodes as adapter
from import_common import Unchanged


def dbf(rows, fields=None):
    fields = fields or [('KOD_POCZT', 6), ('TERYT_GMI', 20), ('ID_SIMC', 20)]
    header = bytearray(32)
    header[0] = 3
    struct.pack_into('<IHH', header, 4, len(rows), 33 + len(fields) * 32,
                     1 + sum(width for _, width in fields))
    descriptors = bytearray()
    for name, width in fields:
        field = bytearray(32)
        field[:len(name)] = name.encode('ascii')
        field[11] = ord('C')
        field[16] = width
        descriptors.extend(field)
    body = bytearray()
    for deleted, values in rows:
        body.extend(b'*' if deleted else b' ')
        for value, (_, width) in zip(values, fields):
            body.extend(value.encode('ascii').ljust(width, b' '))
    return bytes(header + descriptors + b'\r' + body + b'\x1a')


class PostcodeTests(unittest.TestCase):
    def test_aggregate_and_exclusions(self):
        rows = [(False, ('01-234', '0201011', '0000001'))] * 2 + [
            (False, ('01-234', '0201011', '')),
            (True, ('01-234', '0201011', '0000001')),
            (False, ('wrong', '0201011', '0000001')),
            (False, ('01-234', '123', '0000001')),
            (False, ('01-234', '0201011', 'bad'))]
        with sqlite3.connect(':memory:') as db, patch.object(adapter, 'BATCH_SIZE', 1):
            stats = adapter.import_dbf(db, io.BytesIO(dbf(rows)))
            self.assertEqual(db.execute('SELECT * FROM postcode_teryt ORDER BY simc').fetchall(),
                             [('01-234', '0201011', '', 1), ('01-234', '0201011', '0000001', 2)])
            self.assertEqual(dict(stats), dict(records=7, included=3, mappings=2, duplicates=1,
                deleted=1, excluded_postcode_or_terc=2, excluded_invalid_simc=1, missing_simc=1))

    def test_bad_schema_empty_and_truncated(self):
        valid = dbf([(False, ('01-234', '0201011', '0000001'))])
        cases = [dbf([], [('OTHER', 6)]), dbf([]), valid[:-3]]
        for data in cases:
            with self.subTest(data=data), sqlite3.connect(':memory:') as db, self.assertRaises(ValueError):
                adapter.import_dbf(db, io.BytesIO(data))

    def test_zip_and_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'fixture.zip'
            with zipfile.ZipFile(path, 'w', compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr(adapter.MEMBER, dbf([(False, ('01-234', '0201011', ''))]))
            class Snapshot:
                def __init__(self, value, same=False):
                    self.value, self.equal, self.notes = value, same, {}
                def fetch(self, url, key):
                    return self.value
                def same(self, key):
                    return self.equal
                def unchanged(self):
                    raise Unchanged()
                def note(self, key, value):
                    self.notes[key] = value
            snapshot = Snapshot(path)
            with sqlite3.connect(':memory:') as db:
                adapter.build(db, snapshot, None)
                self.assertEqual(snapshot.notes['included'], 1)
            for value, equal in ((None, False), (path, True)):
                with sqlite3.connect(':memory:') as db, self.assertRaises(Unchanged):
                    adapter.build(db, Snapshot(value, equal), None)

    def test_wrong_member(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'bad.zip'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('other.dbf', b'')
            with self.assertRaises(ValueError), adapter.member_stream(path):
                pass


if __name__ == '__main__':
    unittest.main()
