"""Saved copies from the Wayback Machine: polite requests, an index of what we hold, resume, best capture.

Nothing here knows a forum software; the platform module says what each address is.
DATA/raw/ keeps the answers as they came, DATA/index.tsv their address, capture time, size and sha256.
"""
import collections, hashlib, html, os, re, sys, time, urllib.error, urllib.parse as U, urllib.request

import forumlib as F

UA = 'file-archiver/1.0'
GAP = float(os.environ.get('FORUM_GAP', '4.5'))
PATIENCE = (60, 120, 180, 300, 600, 600, 900, 900, 900)


def say(*a):
    print(time.strftime('%T'), *a, flush=True)


class Stopped(Exception):
    pass


def offline(body):
    return b'Temporarily Offline' in body[:3000] or b'<title>429 Too Many' in body[:500]


def challenge(body):
    head = body[:2000]
    return (b'window.location.replace' in head and b'<title>Loading' in head) or b'<title>Just a moment' in head


def sniff(body):
    if body[:3] == b'\xff\xd8\xff':
        return 'image/jpeg'
    if body[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image/png'
    if body[:6] in (b'GIF87a', b'GIF89a'):
        return 'image/gif'
    h = body[:600].lstrip().lower()
    if h.startswith((b'<?xml', b'<!doctype', b'<html')) and b'<svg' not in h:
        return 'text/html'
    return 'application/octet-stream'


class Web:
    """One request every few seconds; waits when the archive is busy or offline."""

    def __init__(self):
        self.last = 0.0

    def get(self, url, limit=40 << 20, patience=PATIENCE):
        """(final address, content type, bytes), or None when there is no answer for it."""
        for wait in (*patience, None):
            time.sleep(max(0, GAP - (time.time() - self.last)))
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=200) as r:
                    body = r.read(limit + 1)
                    self.last = time.time()
                    if len(body) > limit:
                        say('too big, skipped', url)
                        return None
                    if not offline(body):
                        return r.geturl(), r.headers.get('Content-Type', ''), body
                    why = 'offline page'
            except urllib.error.HTTPError as e:
                self.last = time.time()
                if e.code not in (429, 500, 502, 503, 504):
                    say('no:', e.code, url)
                    return None
                why = str(e.code)
            except Exception as e:
                self.last, why = time.time(), type(e).__name__
            if wait is None:
                raise Stopped(f'the archive keeps answering "{why}". Run the same command again later; it goes on where it stopped.')
            say('busy:', why, '- waiting', wait, 's')
            time.sleep(wait)


def stem(url):
    u = U.urlsplit(url)
    q = '_'.join(sorted(p for p in u.query.split('&') if not p.lower().startswith(('sid=', 'phpsessid='))))
    s = re.sub(r'[^A-Za-z0-9]+', '_', u.path.strip('/') + '_' + q)
    return s[:90] + '-' + hashlib.sha256(url.encode()).hexdigest()[:8]


class Held:
    """What is already on disk, and the captures that turned out unusable."""

    def __init__(self, data):
        self.raw = os.path.join(data, 'raw')
        self.index = os.path.join(data, 'index.tsv')
        self.bad_file = os.path.join(data, 'unusable.txt')
        os.makedirs(self.raw, exist_ok=True)
        self.urls, self.versions = {}, {}
        if os.path.exists(self.index):
            with open(self.index, encoding='utf-8') as f:
                for line in f:
                    row = line.rstrip('\n').split('\t')
                    if len(row) == 6 and row[0] != 'file':
                        self.urls[row[1]] = self.versions[row[1], row[2]] = row
        self.bad = set(open(self.bad_file).read().splitlines()) if os.path.exists(self.bad_file) else set()

    def body(self, row):
        with open(os.path.join(self.raw, row[0]), 'rb') as f:
            return f.read()

    def keep(self, name, url, ts, body, mime):
        with open(os.path.join(self.raw, name), 'wb') as f:
            f.write(body)
        row = [name, url, ts, str(len(body)), hashlib.sha256(body).hexdigest(), mime.split(';')[0]]
        new = not os.path.exists(self.index)
        with open(self.index, 'a', encoding='utf-8') as f:
            if new:
                f.write('file\turl\ttimestamp\tsize\tsha256\ttype\n')
            f.write('\t'.join(row) + '\n')
        self.urls[url] = self.versions[url, ts] = row

    def unusable(self, key):
        self.bad.add(key)
        with open(self.bad_file, 'a') as f:
            f.write(key + '\n')


def cdx(web, data, cfg):
    """Every capture the archive lists for the forum's domain, kept in DATA/cdx-full.txt."""
    path = os.path.join(data, 'cdx-full.txt')
    if not (os.path.exists(path) and re.match(r'\d{14} ', open(path, errors='replace').read(20))):
        query = U.urlencode({'url': cfg['domain'], 'matchType': cfg.get('match', 'domain'), 'fl': 'timestamp,original,statuscode,mimetype,digest,length'})
        rows, resume = [], ''
        while True:
            r = web.get(f'https://web.archive.org/cdx/search/cdx?{query}&limit=100000&showResumeKey=true' + (f'&resumeKey={resume}' if resume else ''), limit=200 << 20)
            if not r:
                raise Stopped('the archive gave no list of captures')
            text = r[2].decode('utf-8', 'replace').rstrip('\n')
            resume = ''
            if '\n\n' in text:
                text, resume = text.rsplit('\n\n', 1)
            rows.append(text)
            say('captures listed:', sum(t.count('\n') + 1 for t in rows))
            if not resume:
                break
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(rows) + '\n')
    out = []
    with open(path, errors='replace') as f:
        for line in f:
            p = line.split()
            if len(p) == 6:
                out.append(dict(ts=p[0], url=p[1], code=p[2], mime=p[3], digest=p[4], length=int(p[5]) if p[5].isdigit() else 0))
    return out


def group(rows, platform, cfg):
    """{kind: {key: captures, newest first}} of the good captures that are pages or files of the forum."""
    hosts = {F.host(cfg['address']), *cfg.get('other_hosts', [])}
    found = collections.defaultdict(lambda: collections.defaultdict(list))
    for c in rows:
        if c['code'] != '200' or F.host(c['url']) not in hosts:
            continue
        kind = platform.kind_of(c['url'])
        if kind and kind[0] != 'skip':
            found[kind[0]][kind[1]].append(c)
    for keys in found.values():
        for v in keys.values():
            v.sort(key=lambda c: c['ts'], reverse=True)
    return found


class Fetch:
    def __init__(self, data, cfg, platform, limit=0):
        self.data, self.cfg, self.platform, self.limit = data, cfg, platform, limit
        self.web, self.held, self.got = Web(), Held(data), 0

    def best(self, caps, kind, label):
        """Try the captures of one thing, newest first, until one passes."""
        tried = 0
        for c in caps:
            if (c['url'], c['ts']) in self.held.versions:
                return self.held.body(self.held.versions[c['url'], c['ts']])
            key = c['ts'] + ' ' + c['url']
            if key in self.held.bad:
                continue
            if tried == 4 or (self.limit and self.got >= self.limit):
                return None
            tried += 1
            r = self.web.get(f"https://web.archive.org/web/{c['ts']}id_/{c['url']}")
            self.got += 1
            if r and not challenge(r[2]) and self.good(kind, r[2]):
                m = re.search(r'/web/(\d+)id_/', r[0])
                ts = m[1] if m else c['ts']
                url = r[0].split('id_/', 1)[1] if 'id_/' in r[0] else c['url']     # a redirect may change the session id
                if (url, ts) != (c['url'], c['ts']):
                    self.held.unusable(key)
                self.held.keep(stem(url) + '-' + ts, url, ts, r[2], sniff(r[2]))
                say('got', label, ts, len(r[2]))
                return r[2]
            self.held.unusable(key)
            say('unusable', label, c['ts'])
        return None

    def good(self, kind, body):
        if kind == 'attachment':
            return bool(body) and sniff(body) != 'text/html'
        return self.platform.valid(kind, body.decode('utf-8', 'replace'))

    def ids(self, kind, body, url):
        return {r[0] for r in self.platform.probe(kind, body.decode('utf-8', 'replace'), url).db.execute('select id from post')}

    def run(self):
        found = group(cdx(self.web, self.data, self.cfg), self.platform, self.cfg)
        say('to fetch:', ', '.join(f'{len(v)} {k}' for k, v in sorted(found.items())) or 'nothing this platform knows')
        order = lambda kind: sorted(found.get(kind, {}).items(), key=lambda kv: str(kv[0]) if kind == 'feed' else kv[0] or 0)
        seen = set()
        for key, v in order('index'):
            self.best(v, 'index', 'front page')
        for key, v in order('board'):
            self.best(v, 'board', f'board {key[0]} page {key[1]}')
        topics = order('topic')
        for i, (key, v) in enumerate(topics):
            body = self.best(v, 'topic', f'topic {key[0]} page {key[1]} ({i + 1}/{len(topics)})')
            if body:
                seen |= self.ids('topic', body, v[0]['url'])
        for key, v in order('feed'):
            if not any(c['url'] in self.held.urls for c in v):
                self.best(v, 'feed', f'feed {key}')
        for url, row in list(self.held.urls.items()):
            if (self.platform.kind_of(url) or ('',))[0] == 'feed':
                seen |= self.ids('feed', self.held.body(row), url)
        for p, v in order('post'):
            if p in seen:
                continue
            body = self.best(v, 'post', f'post {p}')
            if body:
                seen |= self.ids('topic', body, v[0]['url'])
        for key, v in order('print'):
            if key not in found.get('topic', {}):
                self.best(v, 'print', f'print view {key[0]} page {key[1]}')
        say('posts seen', len(seen))
        # board lists and the newest-posts feed changed over time: take every different version
        for kind in ('feed', 'board'):
            for key, v in order(kind):
                if kind == 'feed' and key != (None, None):
                    continue
                digests = set()
                for c in v:
                    if c['digest'] not in digests:
                        digests.add(c['digest'])
                        self.best([c], kind, f'{kind} {key} as of {c["ts"]}')
        held = {(self.platform.kind_of(u) or (0, 0))[1] for u, r in self.held.urls.items() if (self.platform.kind_of(u) or ('',))[0] == 'attachment' and r[5] != 'text/html'}
        for key, v in order('attachment'):   # the full file first, a thumbnail only if nothing else
            if key in held:
                continue
            v.sort(key=lambda c: (self.platform.is_thumbnail(c['url']), c['mime'] == 'text/html', -int(c['ts'])))
            self.best(v, 'attachment', f'attachment {key}')
        self.pictures()
        if self.limit and self.got >= self.limit:
            say(f'stopped at the limit of {self.limit} requests; run again to go on')
        else:
            say('done')

    def pictures(self):
        """Pictures shown inside posts, from the closest capture of each."""
        pics = set()
        for url, row in list(self.held.urls.items()):
            if (self.platform.kind_of(url) or ('',))[0] in ('topic', 'post', 'feed'):
                page = self.held.body(row).decode('utf-8', 'replace')
                for src in self.platform.pictures(page):
                    src = U.urljoin(url, html.unescape(src))
                    if re.search(r'/(?:smilies|smileys|smiles|emoticons|emoji|styles)/', src, re.I) or not src.startswith(('http://', 'https://')):
                        continue
                    if (self.platform.kind_of(src) or ('',))[0] != 'attachment' or F.host(src) != F.host(self.cfg['address']):
                        pics.add(src)
        say('pictures named in posts:', len(pics))
        for src in sorted(pics):
            if src in self.held.urls or 'pic ' + src in self.held.bad or (self.limit and self.got >= self.limit):
                continue
            r = self.web.get('https://web.archive.org/web/2015id_/' + U.quote(src, safe=':/?&=%+,;@()!*~$#-._'))
            self.got += 1
            m = r and re.search(r'/web/(\d+)id_/', r[0])
            if r and m and sniff(r[2]).startswith('image/'):
                self.held.keep('pic-' + stem(src), src, m[1], r[2], sniff(r[2]))
                say('got picture', src[:100])
            else:
                self.held.unusable('pic ' + src)
