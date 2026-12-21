"""Import PRG address-point postcode mappings.

Deflate64 archives require Info-ZIP unzip with Deflate64 and ZIP64 support.
SIMC is stored as empty text when absent. Postcodes are stored as NN-NNN.
"""

from collections import Counter
from contextlib import contextmanager
import re
import struct
import subprocess
import zipfile

from import_common import run

SOURCE_URL = 'https://opendata.geoportal.gov.pl/prg/adresy/PunktyAdresowe/POLSKA.zip'
LANDING_URL = 'https://www.geoportal.gov.pl/pl/dane/panstwowy-rejestr-granic-prg/'
MEMBER = 'PRG_PunktyAdresowe_POLSKA.dbf'
BATCH_SIZE = 50000
REQUIRED_FIELDS = ('KOD_POCZT', 'TERYT_GMI', 'ID_SIMC')


@contextmanager
def member_stream(path):
    with zipfile.ZipFile(path) as archive:
        matches = [info for info in archive.infolist() if info.filename == MEMBER]
        if len(matches) != 1 or matches[0].is_dir():
            raise ValueError(f'expected exactly one {MEMBER} member')
        info = matches[0]
        if info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            with archive.open(info) as stream:
                yield stream
                while stream.read(1024 * 1024):
                    pass
            return
        if info.compress_type != 9:
            raise ValueError(f'unsupported DBF compression method: {info.compress_type}')
        try:
            process = subprocess.Popen(['unzip', '-p', str(path), MEMBER], stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL)
        except FileNotFoundError as exc:
            raise ValueError('Deflate64 requires Info-ZIP unzip with ZIP64 support') from exc
        try:
            yield process.stdout
            # Consume any DBF trailer so unzip verifies the complete member and its CRC.
            while process.stdout.read(1024 * 1024):
                pass
            process.stdout.close()
            if process.wait() != 0:
                raise ValueError('unzip failed to decode or verify the DBF member (Deflate64/ZIP64 required)')
        finally:
            if process.poll() is None:
                process.terminate()
            process.stdout.close()
            process.wait()


def read_exact(stream, size):
    data = stream.read(size)
    if len(data) != size:
        raise ValueError('truncated DBF')
    return data


def import_dbf(db, stream):
    header = read_exact(stream, 32)
    count, header_length, record_length = struct.unpack_from('<IHH', header, 4)
    if header_length < 33 or (header_length - 33) % 32:
        raise ValueError('invalid DBF header length')
    descriptors = read_exact(stream, header_length - 32)
    if descriptors[-1:] != b'\r':
        raise ValueError('invalid DBF field terminator')
    fields = {}
    offset = 1
    for pos in range(0, len(descriptors) - 1, 32):
        field = descriptors[pos:pos + 32]
        try:
            name = field[:11].split(b'\0', 1)[0].decode('ascii')
        except UnicodeDecodeError as exc:
            raise ValueError('invalid DBF field name') from exc
        width = field[16]
        if not name or not width or name in fields:
            raise ValueError('invalid or duplicate DBF field')
        fields[name] = (offset, width, field[11:12])
        offset += width
    if offset != record_length or any(name not in fields or fields[name][2] != b'C' for name in REQUIRED_FIELDS):
        raise ValueError('unexpected DBF schema')
    slices = [slice(fields[name][0], fields[name][0] + fields[name][1]) for name in REQUIRED_FIELDS]
    db.execute('CREATE TABLE postcode_teryt (postcode TEXT NOT NULL, terc TEXT NOT NULL, simc TEXT NOT NULL, address_count INTEGER NOT NULL, PRIMARY KEY (postcode, terc, simc)) WITHOUT ROWID')
    sql = ('INSERT INTO postcode_teryt VALUES (?, ?, ?, ?) ON CONFLICT(postcode, terc, simc) '
           'DO UPDATE SET address_count = address_count + excluded.address_count')
    batch = Counter()
    stats = Counter(records=count)
    for _ in range(count):
        row = read_exact(stream, record_length)
        if row[0:1] == b'*':
            stats['deleted'] += 1
            continue
        if row[0:1] != b' ':
            raise ValueError('invalid DBF deletion marker')
        postcode, terc, simc = (row[part].strip() for part in slices)
        if not re.fullmatch(rb'[0-9]{2}-[0-9]{3}', postcode) or not re.fullmatch(rb'[0-9]{7}', terc):
            stats['excluded_postcode_or_terc'] += 1
            continue
        if simc and not re.fullmatch(rb'[0-9]{7}', simc):
            stats['excluded_invalid_simc'] += 1
            continue
        if not simc:
            stats['missing_simc'] += 1
        batch[(postcode.decode('ascii'), terc.decode('ascii'), simc.decode('ascii'))] += 1
        stats['included'] += 1
        if stats['included'] % BATCH_SIZE == 0:
            db.executemany(sql, ((*key, value) for key, value in batch.items()))
            batch.clear()
    db.executemany(sql, ((*key, value) for key, value in batch.items()))
    if not stats['included']:
        raise ValueError('DBF has no usable postcode mappings')
    stats['mappings'] = db.execute('SELECT count(*) FROM postcode_teryt').fetchone()[0]
    stats['duplicates'] = stats['included'] - stats['mappings']
    return stats


def build(db, snapshot, args):
    archive = snapshot.fetch(SOURCE_URL, key='prg')
    if archive is None or snapshot.same('prg'):
        snapshot.unchanged()
    if archive is None:
        raise ValueError('forced import cannot use an empty response')
    with member_stream(archive) as stream:
        stats = import_dbf(db, stream)
    snapshot.note('landing_url', LANDING_URL)
    for name in ('records', 'included', 'mappings', 'duplicates', 'deleted',
                 'excluded_postcode_or_terc', 'excluded_invalid_simc', 'missing_simc'):
        snapshot.note(name, stats[name])


if __name__ == '__main__':
    run('postcodes', build)
