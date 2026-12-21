"""Look up ZUS branches in the locally built audit database."""

import argparse
from contextlib import closing
from pathlib import Path
import re
import sqlite3
import sys


DEFAULT_AUDIT = Path(__file__).resolve().parent / 'data' / 'zus_audit.sqlite'


def normalize_postcode(value):
    if not re.fullmatch(r'[0-9]{2}-?[0-9]{3}', value):
        raise ValueError('postcode must be five ASCII digits, optionally formatted NN-NNN')
    digits = value.replace('-', '')
    return digits[:2] + '-' + digits[2:]


def main(argv=None):
    parser = argparse.ArgumentParser(description='Look up a ZUS branch in the local audit')
    parser.add_argument('postcode', help='Polish postcode (NN-NNN or NNNNN)')
    parser.add_argument('--audit', type=Path, default=DEFAULT_AUDIT, help='path to the audit SQLite database')
    parser.add_argument('--explain', action='store_true', help='show local mappings behind the result')
    args = parser.parse_args(argv)
    try:
        postcode = normalize_postcode(args.postcode)
        if not args.audit.is_file():
            print(f'Audit database not found: {args.audit}. Rebuild the local ZUS audit database.', file=sys.stderr)
            return 2
        uri = args.audit.resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True)) as db:
            # Validate both tables even when explanations were not requested.
            db.execute('SELECT postcode, terc, simc, address_count, status, branch FROM mapping_results LIMIT 0')
            row = db.execute(
                'SELECT status, branch FROM postcode_results WHERE postcode = ?', (postcode,)
            ).fetchone()
            mappings = []
            if args.explain:
                mappings = db.execute(
                    'SELECT terc, simc, address_count, status, branch '
                    'FROM mapping_results WHERE postcode = ? ORDER BY terc, simc', (postcode,)
                ).fetchall()
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f'Lookup failed: {exc}', file=sys.stderr)
        return 2

    if row is None:
        print(f'{postcode}: not observed')
    else:
        status, branch = row
        print(f'{postcode}: status={status}' + (f', branch={branch}' if branch else ''))
    if args.explain:
        print('Local mappings:')
        if not mappings:
            print('  none')
        for terc, simc, count, status, branch in mappings:
            print(f'  TERC={terc}, SIMC={simc}, addresses={count}, status={status}'
                  + (f', branch={branch}' if branch else ''))
    return 0 if row and row[0] == 'resolved' and isinstance(row[1], str) and row[1].strip() else 1


if __name__ == '__main__':
    sys.exit(main())
