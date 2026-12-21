"""Import the official ZUS office directory workbook."""

import re

import xlrd

from import_common import run
from office_helpers import download

LANDING_URL = 'https://www.zus.pl/o-zus/kontakt/oddzialy-inspektoraty-biura-terenowe'
MIN_OFFICES = 250
POSTAL_CITY = re.compile(r'^(\d{2}-\d{3})\s+(.+)$')


def parse(path):
    book = xlrd.open_workbook(str(path))
    if book.sheet_names() != ['zus_jednostki']:
        raise ValueError('Unexpected ZUS workbook sheets')
    sheet = book.sheet_by_index(0)
    offices = []
    titles = 0
    for i in range(sheet.nrows):
        first = str(sheet.cell_value(i, 0)).strip()
        if first.startswith('ZUS '):
            titles += 1
        if first != 'Adres':
            continue
        if i < 1 or i + 2 >= sheet.nrows or sheet.ncols < 2 or sheet.cell_value(i, 1) != 'Telefony':
            raise ValueError('Unexpected ZUS address block')
        name = str(sheet.cell_value(i - 1, 0)).strip()
        address = str(sheet.cell_value(i + 1, 0)).strip()
        street = str(sheet.cell_value(i + 2, 0)).strip()
        match = POSTAL_CITY.fullmatch(address)
        if not name.startswith('ZUS ') or not match or not street:
            raise ValueError(f'Invalid ZUS office block at row {i + 1}')
        offices.append((name, match.group(1), match.group(2), street))
    if len(offices) < MIN_OFFICES or len(offices) != titles or len(set(offices)) != len(offices):
        raise ValueError(f'Incomplete or duplicate ZUS directory: {len(offices)} offices, {titles} titles')
    return offices


def build(db, snapshot, args):
    path = download(snapshot, LANDING_URL, 'zus-branches-results-download', None,
                    lambda text: 'pobierz bazę' in text and '.xls' in text, 'zus.pl')
    offices = parse(path)
    db.execute('CREATE TABLE zus_offices (name TEXT NOT NULL, postal_code TEXT NOT NULL, city TEXT NOT NULL, address TEXT NOT NULL)')
    db.executemany('INSERT INTO zus_offices VALUES (?, ?, ?, ?)', offices)


if __name__ == '__main__':
    run('zus', build)
