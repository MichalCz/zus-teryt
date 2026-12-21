import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import audit_zus as audit


class Sheet:
    def __init__(self, blocks):
        self.rows = []
        for title, rule in blocks:
            self.rows.extend([(title, ''), ('Adres', 'Zasięg terytorialny'), ('', rule), ('', '')])
        self.nrows = len(self.rows)

    def cell_value(self, row, col):
        return self.rows[row][0 if col == 0 else 1]


class Book:
    def __init__(self, blocks):
        self.sheet = Sheet(blocks)

    def sheet_names(self):
        return ['zus_jednostki']

    def sheet_by_index(self, index):
        return self.sheet


class AuditTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.workbook = self.path / 'book.xls'
        self.workbook.write_bytes(b'workbook')
        self.zus = self.path / 'zus.sqlite'
        self.teryt = self.path / 'teryt.sqlite'
        self.postcodes = self.path / 'postcodes.sqlite'
        with closing(sqlite3.connect(self.zus)) as db, db:
            db.executescript('CREATE TABLE import_sources(key,sha256); CREATE TABLE zus_offices(name);')
            db.execute('INSERT INTO import_sources VALUES (?,?)', ('workbook', audit.sha256(self.workbook)))
            db.executemany('INSERT INTO zus_offices VALUES (?)', [('ZUS Oddział A',), ('ZUS Oddział B',)])
        with closing(sqlite3.connect(self.teryt)) as db, db:
            db.executescript('CREATE TABLE terc(woj,pow,gmi,rodz,nazwa); CREATE TABLE simc(woj,pow,gmi,rodz_gmi,rm,nazwa,sym);')
            db.executemany('INSERT INTO terc VALUES (?,?,?,?,?)', [('01','01','01','3','Alpha'), ('01','01','02','2','Twin'), ('01','01','03','2','Twin')])
            db.executemany('INSERT INTO simc VALUES (?,?,?,?,?,?,?)', [('01','01','01','4','96','City','100'), ('01','01','01','5','00','Village','101'), ('01','01','02','2','00','Village','102')])
        with closing(sqlite3.connect(self.postcodes)) as db, db:
            db.execute('CREATE TABLE postcode_teryt(postcode,terc,simc,address_count)')
            db.executemany('INSERT INTO postcode_teryt VALUES (?,?,?,?)', [('11-111','0101013','100',1), ('11-111','0101013','101',2), ('22-222','0101022','102',1), ('33-333','0101013','102',1)])

    def run_audit(self, blocks, book=None):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        with patch.object(audit.xlrd, 'open_workbook', return_value=book or Book(blocks)):
            audit.build(db, self.workbook, self.zus, self.teryt, self.postcodes)
        return db

    def test_scopes_ambiguity_and_inconsistent_triple(self):
        db = self.run_audit([('ZUS Oddział A', 'Gminy: Alpha, Twin,'), ('ZUS Oddział A', 'Miasta: City,')])
        self.assertEqual(db.execute('SELECT * FROM postcode_results ORDER BY postcode').fetchall(), [('11-111','resolved','ZUS Oddział A'), ('22-222','unresolved',None), ('33-333','unresolved',None)])
        self.assertEqual(db.execute("SELECT count(*) FROM candidates WHERE name='Twin' AND status='blocked'").fetchone()[0], 2)

    def test_conflict_qualifier_and_unknown_parent_block(self):
        db = self.run_audit([('ZUS Oddział A', 'Gminy: Alpha,'), ('ZUS Oddział B', 'Miasto: City,'), ('ZUS child (podlega pod: missing)', 'Gminy: Alpha (part),')])
        self.assertEqual(db.execute("SELECT status FROM mapping_results WHERE simc='100'").fetchone()[0], 'blocked')
        self.assertEqual(db.execute("SELECT status FROM rules WHERE title LIKE 'ZUS child%'").fetchone()[0], 'uncertain_parent')
        db = self.run_audit([('ZUS Oddział A', 'Gminy: Alpha,'), ('ZUS Oddział B', 'Miasto: City,')])
        self.assertEqual(db.execute("SELECT status FROM mapping_results WHERE simc='100'").fetchone()[0], 'conflict')

    def test_unbounded_rule_makes_every_result_provisional(self):
        db = self.run_audit([('ZUS Oddział A', 'Gminy: Alpha,'), ('ZUS Oddział A', 'Gminy: Alpha (oraz: Foo, Bar),')])
        self.assertEqual(db.execute('SELECT DISTINCT status,branch FROM postcode_results').fetchall(), [('provisional',None)])
        self.assertEqual(db.execute('SELECT DISTINCT status,branch FROM mapping_results').fetchall(), [('provisional',None)])
        self.assertEqual(db.execute("SELECT count(*) FROM rules WHERE status='provisional'").fetchone()[0], 1)

    def reviewed_book(self, raw=audit.REVIEWED_CELL, next_cell=audit.REVIEWED_NEXT):
        book = Book([('ZUS Oddział A', raw), ('ZUS Oddział A', 'Gminy: Alpha,')])
        book.sheet.rows[3] = ('', next_cell)
        book.sheet.rows[:0] = [('', '')] * (audit.REVIEWED_ROW - 3)
        book.sheet.nrows = len(book.sheet.rows)
        return book

    def add_reviewed_targets(self):
        with closing(sqlite3.connect(self.teryt)) as db, db:
            for index, name in enumerate(audit.REVIEWED_TARGETS):
                db.execute('INSERT INTO terc VALUES (?,?,?,?,?)', ('02', '01', f'{index + 1:02}', '3', name))
            # A second exact namesake is also a blocker.
            db.execute('INSERT INTO terc VALUES (?,?,?,?,?)', ('02', '02', '01', '2', 'Bydgoszcz'))
            db.executemany('INSERT INTO simc VALUES (?,?,?,?,?,?,?)', [
                ('02','01','01','4','96','Bydgoszcz','201'),
                ('02','01','01','5','00','Village','202'),
                ('02','02','01','2','00','Village','203')])
        with closing(sqlite3.connect(self.postcodes)) as db, db:
            db.executemany('INSERT INTO postcode_teryt VALUES (?,?,?,?)', [
                ('44-444','0201014','201',1), ('55-555','0201015','202',1),
                ('66-666','0202012','203',1)])

    def test_reviewed_exception_blocks_all_namesakes_and_components_only(self):
        self.add_reviewed_targets()
        with patch.object(audit, 'REVIEWED_SHA', audit.sha256(self.workbook)):
            db = self.run_audit([], self.reviewed_book())
        self.assertEqual(db.execute("SELECT status,raw FROM rules WHERE row=252").fetchone(), ('reviewed_blockers', audit.REVIEWED_CELL))
        self.assertEqual(db.execute("SELECT count(*) FROM candidates WHERE rule_id=(SELECT id FROM rules WHERE row=252) AND status='blocked'").fetchone()[0], 10)
        self.assertEqual(db.execute("SELECT DISTINCT status FROM mapping_results WHERE postcode IN ('44-444','55-555','66-666')").fetchall(), [('blocked',)])
        self.assertEqual(db.execute("SELECT status,branch FROM postcode_results WHERE postcode='11-111'").fetchone(), ('resolved','ZUS Oddział A'))

    def test_exception_requires_digest_exact_cells_and_all_targets(self):
        self.add_reviewed_targets()
        db = self.run_audit([], self.reviewed_book())
        self.assertEqual(db.execute('SELECT DISTINCT status FROM postcode_results').fetchall(), [('provisional',)])
        with patch.object(audit, 'REVIEWED_SHA', audit.sha256(self.workbook)):
            for book in (self.reviewed_book(raw=audit.REVIEWED_CELL.replace('Dobrcz', 'Dobrcze')),
                         self.reviewed_book(next_cell='Miasta: Inne,')):
                db = self.run_audit([], book)
                self.assertEqual(db.execute('SELECT DISTINCT status FROM postcode_results').fetchall(), [('provisional',)])
            with closing(sqlite3.connect(self.teryt)) as teryt, teryt:
                teryt.execute("DELETE FROM terc WHERE nazwa='Dobrcz'")
            db = self.run_audit([], self.reviewed_book())
            self.assertEqual(db.execute('SELECT DISTINCT status FROM postcode_results').fetchall(), [('provisional',)])
            self.assertEqual(db.execute("SELECT name,status FROM candidates WHERE name='Dobrcz'").fetchone(), ('Dobrcz', 'unmatched'))

    def test_workbook_hash_required(self):
        self.workbook.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            self.run_audit([])


if __name__ == '__main__':
    unittest.main()
