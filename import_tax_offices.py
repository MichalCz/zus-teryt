"""Import tax offices from the official KAS contact workbook."""

import openpyxl

from import_common import run
from office_helpers import download

LANDING_URL = 'https://www.gov.pl/web/kas/dane-teleadresowe-jednostek-kas'
MIN_OFFICES = 350
HEADERS = ('WOJEWÓDZTWO', 'TYP', 'NAZWA URZĘDU', 'KOD', 'MIASTO', 'ULICA',
           'NR BUDYNKU / LOKALU', 'POCZTA', 'NR TELEFONU   wraz z nr kierunkowym',
           'NR FAXU', 'ADRES E-MAIL URZĘDU', 'KOD JEDNOSTKI', 'ADRESY STRON BIP JEDNOSTEK KAS')


def text(value):
    return '' if value is None else str(value).strip()


def parse(path):
    with open(path, 'rb') as stream:
        book = openpyxl.load_workbook(stream, read_only=True, data_only=True)
        try:
            if book.sheetnames != ['Arkusz1']:
                raise ValueError('Unexpected KAS workbook sheets')
            rows = book.active.iter_rows(values_only=True)
            header = next(rows, ())
            if tuple(text(value) for value in header[:len(HEADERS)]) != HEADERS:
                raise ValueError('Unexpected KAS workbook headers')
            offices = []
            for row in rows:
                if not any(value is not None for value in row):
                    continue
                if len(row) < len(HEADERS) or not text(row[1]):
                    raise ValueError('Incomplete KAS row')
                if text(row[1]) not in ('US', 'WUS'):
                    continue
                values = tuple(text(value) for value in row[:len(HEADERS)])
                if any(not values[i] for i in (0, 1, 2, 3, 4, 6, 11)):
                    raise ValueError(f'Incomplete KAS tax office: {values[2]}')
                offices.append(values)
            if len(offices) < MIN_OFFICES or len({row[11] for row in offices}) != len(offices):
                raise ValueError(f'Incomplete or duplicate tax office directory: {len(offices)}')
            return offices
        finally:
            book.close()


def build(db, snapshot, args):
    path = download(snapshot, LANDING_URL, 'article-area__article', 'file-download',
                    lambda text: 'dane' in text and 'teleadresowe' in text and '.xlsx' in text, 'gov.pl')
    offices = parse(path)
    db.execute('CREATE TABLE tax_offices (voivodeship TEXT NOT NULL, type TEXT NOT NULL, name TEXT NOT NULL, postal_code TEXT NOT NULL, city TEXT NOT NULL, street TEXT NOT NULL, building TEXT NOT NULL, post_office TEXT NOT NULL, phone TEXT NOT NULL, fax TEXT NOT NULL, email TEXT NOT NULL, code TEXT NOT NULL, website TEXT NOT NULL)')
    db.executemany('INSERT INTO tax_offices VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', offices)


if __name__ == '__main__':
    run('tax_offices', build)
