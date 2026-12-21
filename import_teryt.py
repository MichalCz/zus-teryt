"""Import the current official GUS TERC, SIMC and ULIC full registers."""

import codecs
import csv
from html.parser import HTMLParser
from pathlib import Path
import shutil
from urllib.parse import urlencode, urljoin
import zipfile

from import_common import run

SOURCE_URL = ('https://eteryt.stat.gov.pl/eTeryt/rejestr_teryt/udostepnianie_danych/'
              'baza_teryt/uzytkownicy_indywidualni/pobieranie/pliki_pelne.aspx')
DATE_FIELD = 'ctl00$body$TBData'
REGISTRIES = {
    'terc': ('WOJ POW GMI RODZ NAZWA NAZDOD STAN_NA', ('WOJ', 'NAZWA', 'STAN_NA')),
    'simc': ('WOJ POW GMI RODZ_GMI RM MZ NAZWA SYM SYMPOD STAN_NA', ('WOJ', 'POW', 'GMI', 'SYM', 'NAZWA', 'STAN_NA')),
    'ulic': ('WOJ POW GMI RODZ_GMI SYM SYM_UL CECHA NAZWA_1 NAZWA_2 STAN_NA', ('WOJ', 'POW', 'GMI', 'SYM', 'SYM_UL', 'NAZWA_1', 'STAN_NA')),
}


class Form(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.active = False
        self.action = None
        self.fields = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form' and attrs.get('id') == 'form1':
            if attrs.get('method', '').lower() != 'post':
                raise ValueError('GUS form does not use POST')
            self.active = True
            self.action = attrs.get('action')
        elif self.active and tag == 'input' and attrs.get('name'):
            if attrs.get('type', '').lower() == 'hidden' or attrs['name'] == DATE_FIELD:
                self.fields[attrs['name']] = attrs.get('value', '')

    def handle_endtag(self, tag):
        if tag == 'form' and self.active:
            self.active = False


def download(snapshot, registry):
    # Each postback starts from fresh state in the same cookie-aware session.
    with snapshot.probe(SOURCE_URL) as response:
        form = Form()
        form.feed(response.read().decode('utf-8-sig'))
        action = urljoin(response.geturl(), form.action or '')
    if not form.action or not form.fields.get('__VIEWSTATE') or not form.fields.get(DATE_FIELD):
        raise ValueError('GUS form is missing required state or date')
    form.fields.update(__EVENTTARGET=f'ctl00$body$B{registry.upper()}UrzedowyPobierz',
                       __EVENTARGUMENT='')
    return snapshot.fetch(action, key=registry, method='POST',
                          data=urlencode(form.fields).encode('utf-8'),
                          headers={'Content-Type': 'application/x-www-form-urlencoded'},
                          conditional=False)


def csv_member(archive, registry, staging):
    with zipfile.ZipFile(archive) as zf:
        members = [info for info in zf.infolist() if not info.is_dir() and info.filename.lower().endswith('.csv')]
        if len(members) != 1:
            raise ValueError(f'{registry}: expected exactly one CSV member')
        path = Path(staging) / f'{registry}.csv'
        with zf.open(members[0]) as source, path.open('wb') as target:
            shutil.copyfileobj(source, target)
    return path


def encoding(path):
    decoder = codecs.getincrementaldecoder('utf-8-sig')()
    try:
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                decoder.decode(block)
            decoder.decode(b'', final=True)
        return 'utf-8-sig'
    except UnicodeDecodeError:
        return 'cp1250'


def import_csv(db, registry, path):
    columns, required = REGISTRIES[registry]
    columns = columns.split()
    db.execute(f'CREATE TABLE {registry} ({", ".join(c.lower() + " TEXT NOT NULL" for c in columns)})')
    with path.open(encoding=encoding(path), newline='') as stream:
        rows = csv.reader(stream, delimiter=';')
        try:
            header = next(rows)
        except StopIteration:
            raise ValueError(f'{registry}: empty CSV') from None
        while header and not header[-1].strip():
            header.pop()
        header = [name.strip().lstrip('\ufeff').upper() for name in header]
        # Current GUS TERC files spell the documented NAZDOD field NAZWA_DOD.
        if registry == 'terc':
            header = ['NAZDOD' if name == 'NAZWA_DOD' else name for name in header]
        if header != columns:
            raise ValueError(f'{registry}: unexpected CSV header: {header}')
        sql = f'INSERT INTO {registry} VALUES ({", ".join("?" for _ in columns)})'
        count = 0
        for line, row in enumerate(rows, 2):
            if not row:
                continue
            while len(row) > len(columns) and not row[-1].strip():
                row.pop()
            if len(row) != len(columns) or any(not row[columns.index(col)].strip() for col in required):
                raise ValueError(f'{registry}: invalid row {line}')
            db.execute(sql, row)
            count += 1
    if not count:
        raise ValueError(f'{registry}: CSV has no rows')
    return count


def build(db, snapshot, args):
    paths = {}
    for name in REGISTRIES:
        archive = download(snapshot, name)
        paths[name] = csv_member(archive, name, snapshot.staging)
        snapshot.record(f'{name}_csv', SOURCE_URL, paths[name])
    if all(snapshot.same(f'{name}_csv') for name in REGISTRIES):
        snapshot.unchanged()
    for name, path in paths.items():
        snapshot.note(f'{name}_rows', import_csv(db, name, path))
    db.execute('CREATE INDEX terc_codes ON terc (woj, pow, gmi, rodz)')
    db.execute('CREATE INDEX simc_sym ON simc (sym)')
    db.execute('CREATE INDEX simc_codes ON simc (woj, pow, gmi, rodz_gmi)')
    db.execute('CREATE INDEX ulic_sym ON ulic (sym, sym_ul)')
    db.execute('CREATE INDEX ulic_codes ON ulic (woj, pow, gmi, rodz_gmi)')


if __name__ == '__main__':
    run('teryt', build)
