"""Discovery and source handling shared by the office imports."""

from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit


class Links(HTMLParser):
    def __init__(self, scope, anchor_class=None):
        super().__init__(convert_charrefs=True)
        self.scope = scope
        self.anchor_class = anchor_class
        self.stack = []
        self.current = None
        self.links = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        scoped = any(self.stack) or self.scope in attrs.get('class', '').split()
        if tag not in ('area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'):
            self.stack.append(scoped)
        if tag == 'a' and scoped and (not self.anchor_class or self.anchor_class in attrs.get('class', '').split()):
            self.current = [attrs.get('href', ''), attrs.get('aria-label', '')]

    def handle_endtag(self, tag):
        if tag == 'a' and self.current is not None:
            self.links.append(self.current)
            self.current = None
        if self.stack:
            self.stack.pop()

    def handle_data(self, data):
        if self.current is not None:
            self.current[1] += data


def official(url, domain):
    parts = urlsplit(url)
    host = (parts.hostname or '').lower()
    if (parts.scheme != 'https' or parts.username is not None or parts.password is not None
            or parts.port not in (None, 443) or not (host == domain or host.endswith('.' + domain))):
        raise ValueError(f'Unexpected office source URL: {url}')
    return url


def download(snapshot, landing, scope, anchor_class, match, domain):
    with snapshot.probe(landing) as response:
        official(response.geturl(), domain)
        html = response.read().decode('utf-8')
    parser = Links(scope, anchor_class)
    parser.feed(html)
    urls = {official(urljoin(landing, href), domain) for href, text in parser.links
            if href and match(text.replace('\u200b', '').casefold())}
    if len(urls) != 1:
        raise ValueError(f'Expected one workbook link on {landing}, found {len(urls)}')
    url = urls.pop()
    snapshot.note('landing_page', landing)
    path = snapshot.fetch(url, key='workbook')
    official(snapshot.sources['workbook']['final_url'], domain)
    if path is None or snapshot.same('workbook'):
        snapshot.unchanged()
    if path is None:
        raise ValueError('Forced import requires workbook contents')
    return path
