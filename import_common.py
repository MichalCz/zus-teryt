"""Shared, atomic import infrastructure for official Polish data sources."""

import argparse
import hashlib
import http.cookiejar
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, Request, build_opener


def _official(url):
    parts = urlsplit(url)
    host = (parts.hostname or '').lower()
    if (parts.scheme.lower() != 'https' or parts.username is not None
            or parts.password is not None or not any(
                host == domain or host.endswith('.' + domain)
                for domain in ('gov.pl', 'zus.pl'))):
        raise ValueError(f'Not an official HTTPS URL: {url}')
    # Accessing port also rejects malformed port numbers.
    if parts.port not in (None, 443):
        raise ValueError(f'Not an official HTTPS URL: {url}')
    return url


class _SafeRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _official(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Unchanged(Exception):
    """The previously published snapshot should be retained."""


class Snapshot:
    def __init__(self, staging, previous_sources=None, *, force=False):
        self.staging = Path(staging)
        self.force = force
        self._previous = previous_sources or {}
        self.sources = {}
        self.notes = {}
        self._opener = build_opener(_SafeRedirect(), HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def previous(self, key):
        source = self._previous.get(key)
        return dict(source) if source else None

    def same(self, key):
        current, previous = self.sources.get(key), self._previous.get(key)
        return bool(current and previous and current['sha256'] == previous['sha256'])

    def unchanged(self):
        if not self.force:
            raise Unchanged()

    def note(self, key, value):
        self.notes[str(key)] = str(value)

    def probe(self, url, *, method='GET', data=None, headers=None):
        _official(url)
        return self._opener.open(Request(url, data=data, headers=headers or {}, method=method))

    def record(self, key, url, path, *, final_url=None, etag=None, last_modified=None):
        _official(url)
        _official(final_url or url)
        digest = hashlib.sha256()
        with open(path, 'rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        self.sources[key] = dict(url=url, final_url=final_url or url, etag=etag,
                                 last_modified=last_modified, sha256=digest.hexdigest())

    def fetch(self, url, *, key=None, method='GET', data=None, headers=None, conditional=True):
        key = key or url
        _official(url)
        previous = self.previous(key)
        request_headers = dict(headers or {})
        # A validator only describes the same request URL, never another resource.
        eligible = conditional and not self.force and previous and previous['url'] == url
        if eligible:
            if previous.get('etag'):
                request_headers['If-None-Match'] = previous['etag']
            if previous.get('last_modified'):
                request_headers['If-Modified-Since'] = previous['last_modified']
        try:
            response = self.probe(url, method=method, data=data, headers=request_headers)
        except HTTPError as exc:
            if exc.code != 304:
                raise
            response = exc
        with response:
            final_url = response.geturl()
            _official(final_url)
            if response.status == 304:
                if not eligible or not previous.get('sha256'):
                    raise ValueError(f'Unexpected 304 without prior source digest: {url}')
                self.sources[key] = dict(previous, url=url, final_url=final_url,
                    etag=response.headers.get('ETag') or previous.get('etag'),
                    last_modified=response.headers.get('Last-Modified') or previous.get('last_modified'))
                return None
            with tempfile.NamedTemporaryFile(dir=self.staging, delete=False) as target:
                path = Path(target.name)
                for block in iter(lambda: response.read(1024 * 1024), b''):
                    target.write(block)
            self.record(key, url, path, final_url=final_url,
                        etag=response.headers.get('ETag'),
                        last_modified=response.headers.get('Last-Modified'))
            return path


def _load_previous(output, dataset, identity):
    if not output.exists():
        return {}
    try:
        with sqlite3.connect(f'{output.resolve().as_uri()}?mode=ro', uri=True) as db:
            metadata = dict(db.execute('SELECT key, value FROM import_metadata'))
            if metadata.get('dataset') != dataset or metadata.get('arguments') != identity:
                return {}
            rows = db.execute('SELECT key, url, final_url, etag, last_modified, sha256 FROM import_sources')
            return {key: dict(url=url, final_url=final_url, etag=etag,
                              last_modified=last_modified, sha256=sha256)
                    for key, url, final_url, etag, last_modified, sha256 in rows}
    except sqlite3.Error:
        return {}


def run(dataset, build, configure=None):
    parser = argparse.ArgumentParser(description=f'Import {dataset}')
    parser.add_argument('--output', type=Path, default=Path('data') / f'{dataset}.sqlite')
    parser.add_argument('--force', action='store_true')
    if configure:
        configure(parser)
    args = parser.parse_args()
    output = args.output
    identity = json.dumps({k: v for k, v in vars(args).items() if k not in ('output', 'force')},
                          sort_keys=True, default=str)
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        previous = _load_previous(output, dataset, identity)
        with tempfile.TemporaryDirectory(prefix='.import-', dir=output.parent) as temp:
            snapshot = Snapshot(temp, previous, force=args.force)
            database = Path(temp) / 'snapshot.sqlite'
            try:
                with sqlite3.connect(database) as db:
                    build(db, snapshot, args)
                    if not snapshot.sources:
                        raise ValueError('import did not record any sources')
                    db.execute('CREATE TABLE import_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
                    db.execute('CREATE TABLE import_sources (key TEXT PRIMARY KEY, url TEXT NOT NULL, final_url TEXT NOT NULL, etag TEXT, last_modified TEXT, sha256 TEXT NOT NULL)')
                    metadata = dict(snapshot.notes)
                    metadata.update(dataset=dataset, arguments=identity,
                                    imported_at=datetime.now(timezone.utc).isoformat())
                    db.executemany('INSERT INTO import_metadata VALUES (?, ?)', metadata.items())
                    db.executemany('INSERT INTO import_sources VALUES (?, ?, ?, ?, ?, ?)',
                                   [(key, source['url'], source['final_url'], source['etag'],
                                     source['last_modified'], source['sha256'])
                                    for key, source in snapshot.sources.items()])
                os.replace(database, output)
            except Unchanged:
                if not previous or not output.exists():
                    raise ValueError('cannot retain an unchanged snapshot without a matching previous import')
    except Exception as exc:
        raise SystemExit(f'{dataset} import failed: {exc}') from exc
