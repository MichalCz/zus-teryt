"""Offline, conservative audit of workbook coverage against PRG mappings."""

import argparse
from collections import defaultdict
from contextlib import closing
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import tempfile

import xlrd

DATA = Path('data')
PARENT = re.compile(r'^(.*?) \(podlega pod: (.*?)\)$')
SCOPE = re.compile(r'^(Gminy|Miasta|Miasto):\s*(.*)$', re.DOTALL)
REVIEWED_SHA = 'a6eb3449cdc6a730869721ef483931a26e888ef912674d202137aef61402b2a3'
REVIEWED_ROW = 252
REVIEWED_CELL = ('Gminy: Siernieczek (oraz gminy: Białe Błota, Dąbrowa Chełmińska, '
                 'Dobrcz, Koronowo, Nowa Wieś Wielka, Osielsko, Sicienko, Solec Kujawski.),')
REVIEWED_NEXT = 'Miasta: Bydgoszcz,'
REVIEWED_TARGETS = ('Bydgoszcz', 'Białe Błota', 'Dąbrowa Chełmińska', 'Dobrcz',
                    'Koronowo', 'Nowa Wieś Wielka', 'Osielsko', 'Sicienko', 'Solec Kujawski')


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def ro(path):
    return sqlite3.connect(f'{Path(path).resolve().as_uri()}?mode=ro', uri=True)


def family(code):
    return code[:6] + ('3' if code[6:] in ('3', '4', '5') else code[6:])


def classify(branches, blocked):
    if blocked:
        return 'blocked', None
    if len(branches) > 1:
        return 'conflict', None
    if len(branches) == 1:
        return 'resolved', next(iter(branches))
    return 'unmatched', None


def build(out, workbook, zus_path, teryt_path, postcodes_path):
    digest = sha256(workbook)
    with closing(ro(zus_path)) as zus:
        source = zus.execute("SELECT sha256 FROM import_sources WHERE key='workbook'").fetchone()
        if not source or source[0] != digest:
            raise ValueError('workbook SHA-256 does not match ZUS import source')
        offices = {r[0] for r in zus.execute('SELECT name FROM zus_offices')}
    book = xlrd.open_workbook(str(workbook))
    if book.sheet_names() != ['zus_jednostki']:
        raise ValueError('unexpected workbook sheets')
    sheet = book.sheet_by_index(0)
    blocks = [i for i in range(1, sheet.nrows - 2)
              if sheet.cell_value(i, 0) == 'Adres' and sheet.cell_value(i, 2) == 'Zasięg terytorialny']
    if not blocks:
        raise ValueError('no coverage blocks')
    titles = {str(sheet.cell_value(i - 1, 0)).strip() for i in blocks}
    roots = {title for title in titles if re.match(r'^ZUS (?:[IVX]+ )?Oddział ', title)
             and not PARENT.fullmatch(title)} & offices

    out.executescript('''
        CREATE TABLE provenance (key TEXT PRIMARY KEY, sha256 TEXT NOT NULL);
        CREATE TABLE rules (id INTEGER PRIMARY KEY, row INTEGER, title TEXT, branch TEXT, scope TEXT, raw TEXT, status TEXT);
        CREATE TABLE candidates (rule_id INTEGER, name TEXT, unit_type TEXT, unit_code TEXT, status TEXT);
        CREATE TABLE postcode_results(postcode TEXT PRIMARY KEY, status TEXT, branch TEXT);
        CREATE TABLE mapping_results(postcode TEXT, terc TEXT, simc TEXT, address_count INTEGER, status TEXT, branch TEXT);
    ''')
    out.executemany('INSERT INTO provenance VALUES (?,?)', [(key, sha256(path)) for key, path in
        [('workbook', workbook), ('zus', zus_path), ('teryt', teryt_path), ('postcodes', postcodes_path)]])

    municipalities = defaultdict(set)
    cities = defaultdict(set)
    simc_units = {}
    with closing(ro(teryt_path)) as teryt:
        for woj, pow_, gmi, rodz, name in teryt.execute('SELECT woj,pow,gmi,rodz,nazwa FROM terc'):
            if rodz in ('1', '2', '3'):
                municipalities[name].add(woj + pow_ + gmi + rodz)
        for woj, pow_, gmi, rodz, rm, name, sym in teryt.execute('SELECT woj,pow,gmi,rodz_gmi,rm,nazwa,sym FROM simc'):
            code = woj + pow_ + gmi + rodz
            simc_units[sym] = code
            if rm == '96' and rodz in ('1', '4'):
                cities[name].add((sym, code))

    evidence = defaultdict(set)
    blockers = set()
    provisional = False
    for i in blocks:
        title = str(sheet.cell_value(i - 1, 0)).strip()
        parent = PARENT.fullmatch(title)
        parent_name = parent.group(2).strip() if parent else None
        branch = parent_name if parent_name in roots else title if title in roots else None
        for j in (i + 1, i + 2):
            raw_cell = str(sheet.cell_value(j, 2))
            raw = raw_cell.strip()
            if not raw:
                continue
            match = SCOPE.fullmatch(raw)
            scope = match.group(1) if match else None
            body = match.group(2) if match else raw
            # Nested lists or unrecognized scope cannot be bounded safely.
            unbounded = not match or bool(re.search(r'\([^)]*,', body))
            reviewed = (digest == REVIEWED_SHA and j + 1 == REVIEWED_ROW
                        and raw == REVIEWED_CELL and j + 1 < sheet.nrows
                        and str(sheet.cell_value(j + 1, 2)).strip() == REVIEWED_NEXT)
            if reviewed:
                missing = [name for name in REVIEWED_TARGETS if not municipalities.get(name)]
                unbounded = bool(missing)
            if unbounded:
                provisional = True
            status = ('provisional' if unbounded else 'reviewed_blockers' if reviewed
                      else 'parsed' if branch else 'uncertain_parent')
            cursor = out.execute('INSERT INTO rules(row,title,branch,scope,raw,status) VALUES (?,?,?,?,?,?)',
                                 (j + 1, title, branch, scope, raw_cell, status))
            rule_id = cursor.lastrowid
            if reviewed:
                for name in REVIEWED_TARGETS:
                    found = municipalities.get(name, set())
                    if not found:
                        out.execute('INSERT INTO candidates VALUES (?,?,?,?,?)', (rule_id, name, 'terc', None, 'unmatched'))
                    for code in sorted(found):
                        out.execute('INSERT INTO candidates VALUES (?,?,?,?,?)', (rule_id, name, 'terc', code, 'blocked'))
                        blockers.add(('terc', code))
                continue
            if unbounded:
                continue
            for token in body.split(','):
                token = token.strip()
                if not token:
                    continue
                # Qualifiers are not interpreted; their exact base name only blocks.
                qualified = bool(re.search(r'[():]|\s-\s', token))
                base = re.split(r'\s*\(|\s+-\s+|\)', token, maxsplit=1)[0].strip()
                if not base:
                    provisional = True
                    continue
                found = municipalities.get(base, set()) if scope == 'Gminy' else cities.get(base, set())
                ambiguous = len(found) > 1
                candidate_status = ('unmatched' if not found else 'blocked' if qualified or ambiguous or not branch else 'definite')
                if not found:
                    out.execute('INSERT INTO candidates VALUES (?,?,?,?,?)', (rule_id, token, scope, None, candidate_status))
                for unit in sorted(found):
                    code = unit if scope == 'Gminy' else unit[0]
                    key = ('terc' if scope == 'Gminy' else 'simc', code)
                    out.execute('INSERT INTO candidates VALUES (?,?,?,?,?)', (rule_id, token, key[0], code, candidate_status))
                    if candidate_status == 'definite':
                        evidence[key].add(branch)
                    else:
                        blockers.add(key)

    with closing(ro(postcodes_path)) as postcodes:
        current = None
        group = []
        def finish():
            if current is None:
                return
            branches = {branch for status, branch in group if status == 'resolved'}
            if provisional:
                status, branch = 'provisional', None
            elif any(status != 'resolved' for status, _ in group):
                status, branch = 'unresolved', None
            else:
                status, branch = classify(branches, False)
            out.execute('INSERT INTO postcode_results VALUES (?,?,?)', (current, status, branch))
        for postcode, terc, simc, count in postcodes.execute('SELECT postcode,terc,simc,address_count FROM postcode_teryt ORDER BY postcode'):
            if postcode != current:
                finish()
                current, group = postcode, []
            valid = len(terc) == 7 and simc in simc_units and family(terc) == family(simc_units[simc])
            keys = [('terc', family(terc)), ('simc', simc)] if valid else []
            branches = set().union(*(evidence[key] for key in keys)) if keys else set()
            status, branch = classify(branches, not valid or any(key in blockers for key in keys))
            group.append((status, branch))
            if provisional:
                status, branch = 'provisional', None
            out.execute('INSERT INTO mapping_results VALUES (?,?,?,?,?,?)', (postcode, terc, simc, count, status, branch))
        finish()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workbook', type=Path, required=True)
    for name in ('zus', 'teryt', 'postcodes'):
        parser.add_argument('--' + name, type=Path, default=DATA / (name + '.sqlite'))
    parser.add_argument('--output', type=Path, default=DATA / 'zus_audit.sqlite')
    args = parser.parse_args()
    if args.output.resolve() in {args.workbook.resolve(), args.zus.resolve(), args.teryt.resolve(), args.postcodes.resolve()}:
        parser.error('output must differ from every input')
    temp = None
    try:
        with tempfile.NamedTemporaryFile(prefix='.zus-audit-', suffix='.sqlite', dir=args.output.parent, delete=False) as file:
            temp = Path(file.name)
        with closing(sqlite3.connect(temp)) as out, out:
            build(out, args.workbook, args.zus, args.teryt, args.postcodes)
        os.replace(temp, args.output)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
