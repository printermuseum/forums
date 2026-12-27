"""What every platform shares: where saved pages come from, the store, merging and writing the format.

A platform is one module in this folder with a class that extends Platform. It says
which addresses are what (classify), and reads a board or topic page into the store.
"""
import codecs, datetime as dt, glob, gzip, json, os, re, sqlite3, sys, urllib.parse as U, zlib

import forumlib as F

WB = 'https://web.archive.org/web/'
UTC = dt.timezone.utc
SESSION = {'sid', 'phpsessid', 's', 'sessionid', 'session_id', 'session'}
MONTHS = 'january february march april may june july august september october november december'.split()


def _stray(e):
    """A Windows-1252 byte in a page that says nothing, or says UTF-8: read it as what it is."""
    return e.object[e.start:e.end].decode('cp1252', 'replace'), e.end


codecs.register_error('forum-stray', _stray)


def num(v):
    m = re.match(r'\d+', str(v if v is not None else ''))
    return int(m[0]) if m else None


def iso(d, zoned=True):
    text = d.replace(tzinfo=None).isoformat()
    return text + 'Z' if zoned else text


def from_stamp(seconds):
    try:
        return iso(dt.datetime.fromtimestamp(int(seconds), UTC))
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def parse_date(text, offset=0.0, now=None, day_first=False):
    """The dates forums write: 'Tue Dec 10, 2013 2:00 am', '10 December 2013 - 02:00 PM', '12-10-2013, 02:00 PM', ISO."""
    if not text:
        return None
    t = ' '.join(str(text).replace('\xa0', ' ').split())
    m = re.search(r'\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d)?(\.\d+)?(Z|[+-]\d\d:?\d\d)?', t)
    if m:
        s = re.sub(r'([+-]\d\d)(\d\d)$', r'\1:\2', m[0].replace('Z', '+00:00'))
        try:
            d = dt.datetime.fromisoformat(s)
        except ValueError:
            return None
        return iso(d.astimezone(UTC)) if d.tzinfo else iso(d, False)
    if now:     # 'Today, 10:00' and 'Yesterday' mean the day the page was saved
        for word, back in (('Today', 0), ('Yesterday', 1)):
            day = now - dt.timedelta(days=back)
            t = re.sub(r'\b%s\b(?: at)?,?' % word, f'{MONTHS[day.month - 1]} {day.day}, {day.year},', t, flags=re.I)
    short = [x[:3] for x in MONTHS]
    names = '|'.join(short)
    y = mo = d = None
    m = re.search(r'\b(%s)[a-z]*\.?,? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})' % names, t, re.I)
    if m:
        mo, d, y = short.index(m[1].lower()) + 1, int(m[2]), int(m[3])
    else:
        m = re.search(r'\b(\d{1,2})(?:st|nd|rd|th)? (%s)[a-z]*\.?,? (\d{4})' % names, t, re.I)
        if m:
            d, mo, y = int(m[1]), short.index(m[2].lower()) + 1, int(m[3])
        else:
            m = re.search(r'\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d\d)\b', t)
            if m:
                a, b, y = int(m[1]), int(m[2]), int(m[3])
                y += 2000 if y < 100 else 0
                d, mo = (a, b) if day_first or a > 12 else (b, a)
    if not y:
        return None
    clock = r'(\d{1,2}):(\d\d)(?::\d\d)?(?:\s*([ap])\.?m\.?)?'
    h = re.search(clock, t[m.end():], re.I) or re.search(clock, t[:m.start()], re.I)
    hour = minute = 0
    if h:
        hour, minute = int(h[1]), int(h[2])
        if h[3]:
            hour = hour % 12 + (12 if h[3].lower() == 'p' else 0)
    try:
        return iso(dt.datetime(y, mo, d, hour, minute) - dt.timedelta(hours=offset))
    except (ValueError, OverflowError):
        return None


# ---- addresses
def split(url):
    """(path, query as a dict) of an address."""
    u = U.urlsplit(url)
    return u.path, dict(U.parse_qsl(u.query, keep_blank_values=True))


def relative(url, base):
    """The address below the forum's root, with its query: 'viewtopic.php?t=4'. None if it is not under it."""
    u, b = U.urlsplit(url), U.urlsplit(base)
    root = b.path if b.path.endswith('/') else b.path.rsplit('/', 1)[0] + '/'
    path = u.path or '/'
    if not path.startswith(root):
        if path + '/' != root:
            return None
        path = root
    return path[len(root):] + ('?' + u.query if u.query else '')


class Doc:
    """One saved answer: where it was, when, and its bytes (on disk or in memory)."""

    def __init__(self, url, ts, mime, path=None, data=None, archived=True):
        self.url, self.ts, self.mime, self.path, self._data, self.archived = url, ts, mime, path, data, archived

    def data(self):
        if self._data is None:
            with open(self.path, 'rb') as f:
                return f.read()
        return self._data

    def text(self):
        raw = self.data()
        m = re.search(rb'charset=["\']?([A-Za-z0-9_-]+)', raw[:2000])
        enc = m[1].decode() if m else 'utf-8'
        if enc.lower() in ('iso-8859-1', 'latin1'):
            enc = 'cp1252'
        try:
            return raw.decode(enc, 'forum-stray' if enc.lower() in ('utf-8', 'utf8') else 'replace')
        except LookupError:
            return raw.decode('utf-8', 'forum-stray')


# ---- WARC (the live route, or any WARC file put into DATADIR/warc)
def warc_records(path):
    """Yields (headers, body) of every record, one at a time."""
    with (gzip.open if path.endswith('.gz') else open)(path, 'rb') as f:
        while True:
            line = f.readline()
            if not line:
                return
            if not line.startswith(b'WARC/'):
                continue
            head = {}
            for h in iter(f.readline, b''):
                if h in (b'\r\n', b'\n'):
                    break
                k, _, v = h.decode('utf-8', 'replace').partition(':')
                head[k.strip().lower()] = v.strip()
            yield head, f.read(int(head.get('content-length', 0)))


def http_body(block):
    """(status, headers, body) of a response record."""
    top, _, body = block.partition(b'\r\n\r\n')
    lines = top.decode('latin-1').split('\r\n')
    status = num((lines[0].split() + ['0', '0'])[1]) or 0
    head = {k.strip().lower(): v.strip() for k, _, v in (x.partition(':') for x in lines[1:])}
    if head.get('transfer-encoding', '').lower() == 'chunked':
        out, i = [], 0
        while True:
            j = body.find(b'\r\n', i)
            if j < 0:
                break
            try:
                n = int(body[i:j].split(b';')[0] or b'0', 16)
            except ValueError:      # already joined by the program that saved it
                out = [body]
                break
            if not n:
                break
            out.append(body[j + 2:j + 2 + n])
            i = j + 4 + n
        body = b''.join(out)
    enc = head.get('content-encoding', '').lower()
    if (enc in ('gzip', 'x-gzip') and body[:2] == b'\x1f\x8b') or enc == 'deflate':
        body = zlib.decompressobj(47 if enc != 'deflate' else zlib.MAX_WBITS).decompress(body, 50 << 20)
    return status, head, body


def warc_responses(path):
    """(url, date, status, headers, body) of every answer in a WARC file."""
    for head, block in warc_records(path):
        if head.get('warc-type') == 'response':
            status, http, body = http_body(block)
            yield head.get('warc-target-uri', '').strip('<>'), head.get('warc-date', ''), status, http, body


def documents(data):
    """Every saved answer of a forum's data folder, oldest first so that later ones win."""
    index = os.path.join(data, 'index.tsv')
    if os.path.exists(index):
        rows = []
        with open(index, encoding='utf-8') as f:
            next(f, None)
            for line in f:
                file, url, ts, size, sha, mime = line.rstrip('\n').split('\t')
                rows.append((ts, url, os.path.join(data, 'raw', os.path.basename(file)), mime))
        for ts, url, path, mime in sorted(rows):
            yield Doc(url, ts, mime, path=path)
    for path in sorted(glob.glob(os.path.join(data, 'warc', '*.warc*'))):
        for url, date, status, http, body in warc_responses(path):
            if status == 200:
                yield Doc(url, re.sub(r'\D', '', date)[:14], http.get('content-type', '').split(';')[0], data=body, archived=False)


# ---- a platform
class Platform:
    key = name = ''
    drop_query = set()   # parameters that never make a different page
    probes = ()          # addresses (below the root) worth looking for in the archive's list

    def __init__(self, cfg=None):
        self.cfg = cfg or {}
        self.base = self.cfg.get('address', '')

    # -- addresses
    def classify(self, path, q):
        """path and query below the forum's root -> (kind, key):
        'index' None, 'board' (id, page), 'topic' (id, page), 'post' id, 'print' (id, page),
        'attachment' id, 'feed' (board, topic), 'skip' (login, members, posting); or None."""
        raise NotImplementedError

    def kind_of(self, url):
        rel = relative(url, self.base)
        if rel is None:     # another host name of the same forum, or a copy under /forum/
            if F.host(url) != F.host(self.base) and F.host(url) not in self.cfg.get('other_hosts', []):
                return None
            u = U.urlsplit(url)
            inside = re.match(r'/forums?(?:/|$)', u.path)
            rel = u.path[inside.end() if inside else 1:] + ('?' + u.query if u.query else '')
            if not inside and not rel:      # the front page of another host is that host's own site
                return None
        path, q = split(rel)
        return self.classify(path, {k: v for k, v in q.items() if k.lower() not in SESSION or (k == 's' and len(v) < 16)})

    def same_page(self, url):
        """What makes two addresses of the forum the same page: path and query, without the session."""
        path, q = split(url)
        path = re.sub(r'^/forum(?=/)', '', path) or '/'
        return path, tuple(sorted((k, v) for k, v in q.items() if k.lower() not in {'sid', 'phpsessid'} | self.drop_query))

    def post_of(self, url):
        """The post a link points at, if it says so."""
        m = re.search(r'[?&;](?:p|pid)=(\d+)', url) or re.search(r'(?:^|[-_])(?:post|p|msg|pid|comment)[-_]?(\d+)$', U.urlsplit(url).fragment, re.I)
        return int(m[1]) if m else None

    def topic_of(self, url):
        """The topic a link to a single post names, if it does."""
        return None

    def is_thumbnail(self, url):
        return False

    def topic_address(self, board, topic):
        """Where a topic was, for one that no page was saved of."""
        return None

    # -- pages
    @classmethod
    def detect(cls, page):
        return False

    def valid(self, kind, text):
        """Whether an answer is really a page of this kind (and not an error page or a login wall)."""
        return True

    def bodies(self, root):
        """The post bodies of a parsed page, for finding the pictures to fetch."""
        return []

    def pictures(self, page):
        """The addresses of the pictures shown in the post bodies of a page."""
        return [img.attrs['src'] for body in self.bodies(F.parse(page)) for img in body.find_all('img') if img.attrs.get('src')]

    def read(self, kind, page, doc, store):
        """Read one page into the store."""
        raise NotImplementedError

    def finish_body(self, author, body, store):
        return body

    def prepare(self, store):
        """Runs once after all pages are read."""

    def probe(self, kind, text, url):
        """Read one page on its own (to see what it holds, without a store on disk)."""
        store = Store(None, self)
        store.doc = Doc(url, '20000101000000', 'text/html')
        try:
            self.read(kind, text, store.doc, store)
        except Exception as e:
            print(f'could not read a page: {type(e).__name__}: {e}', file=sys.stderr)
        return store


# ---- helpers for readers
def cut(node, wanted):
    """Take out every element below node that wanted() says yes to."""
    node.kids = [k for k in node.kids if isinstance(k, str) or not wanted(k)]
    for k in node.kids:
        if not isinstance(k, str):
            cut(k, wanted)
    return node


def swap(node, make):
    """Replace elements below node: make(element) gives a new element or text, or None to keep it."""
    for i, k in enumerate(node.kids):
        if isinstance(k, str):
            continue
        new = make(k)
        if new is None:
            swap(k, make)
        else:
            node.kids[i] = new
            if not isinstance(new, str):
                swap(new, make)
    return node


def quoted(author, kids):
    """A quote as the cleaner knows it, with the name of who was quoted."""
    node = F.Node('blockquote', {'data-author': (author or '').strip()})
    node.kids = list(kids)
    return node


def address(page_url, href):
    try:
        return U.urljoin(page_url, (href or '').strip())
    except ValueError:
        return ''


def drop_unnumbered(store):
    """For forums with names in their addresses: forget a board that only a menu named, so its number never showed."""
    used = {t['board'] for t in store.topics.values()}
    for f in [f for f in store.boards if f < 0 and f not in used]:
        del store.boards[f]


# ---- the store
def serialize(node):
    if isinstance(node, str):
        return node.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    inner = ''.join(serialize(k) for k in node.kids)
    if node.tag == 'root':
        return inner
    attrs = ''.join(f' {k}="{v.replace("&", "&amp;").replace(chr(34), "&quot;").replace("<", "&lt;")}"'
                    for k, v in node.attrs.items() if re.fullmatch(r'[A-Za-z_:][\w:.-]*', k))
    return f'<{node.tag}{attrs}>' if node.tag in F.VOID else f'<{node.tag}{attrs}>{inner}</{node.tag}>'


def merge(a, b):
    """Two copies of one post: the more complete one wins, its attachments gain the other's."""
    if a['via'] != b['via']:
        page, feed = (a, b) if a['via'] == 'page' else (b, a)
        win = feed if feed['words'] > page['words'] * 1.15 + 5 else page
    else:   # same kind: the later capture (an edit), unless it lost much of the text
        early, late = sorted((a, b), key=lambda p: p['ts'])
        win = early if late['words'] < early['words'] * 0.6 else late
    lose = b if win is a else a
    have = {x['id'] for x in win['atts']}
    win = dict(win, atts=win['atts'] + [x for x in lose['atts'] if x['id'] not in have])
    win['date'] = win['date'] or lose['date']
    return win


COLS = ('t', 'id', 'author', 'date', 'html', 'atts', 'url', 'ts', 'via', 'words', 'archived')


class Store:
    """Topics and boards in memory (one small record each), posts on disk."""

    def __init__(self, path, platform):
        if path and os.path.exists(path):
            os.remove(path)
        self.db = sqlite3.connect(path or ':memory:')
        self.db.execute('pragma journal_mode=off')
        self.db.execute('pragma synchronous=off')
        self.db.execute('create table post(t int, id int, author text, date text, html text, atts text, url text, ts text, via text, words int, archived int, primary key(t,id))')
        self.platform = platform
        self.topics, self.boards = {}, {}
        self.stats = None
        self.board_posts = {}   # capture day -> {board: posts its front page listed}
        self.p_topic = {}       # post id -> topic id
        self.doc = None         # the page being read

    def topic(self, t):
        return self.topics.setdefault(t, {'id': t, 'board': None, 'title': '', 'author': None, 'date': None, 'expected': 0, 'ids': set()})

    def board(self, f, **kw):
        b = self.boards.setdefault(f, {'id': f, 'name': '', 'description': '', 'category': '', 'order': 1000 + f})
        for k, v in kw.items():
            if v:
                b[k] = v
        return b

    def mention(self, t, pid):
        """A post known to exist, from a list or a link."""
        self.topic(t)['ids'].add(pid)
        self.p_topic[pid] = t

    def get_post(self, t, pid):
        row = self.db.execute(f'select {",".join(COLS)} from post where t=? and id=?', (t, pid)).fetchone()
        if row is None:
            return None
        p = dict(zip(COLS, row))
        p['atts'] = json.loads(p['atts'])
        return p

    def post(self, t, pid, author, date, node, atts=(), via='page'):
        """node: the body as a forumlib tree (or HTML text), cleaned later."""
        if isinstance(node, str):
            node = F.parse(node)
        self.mention(t, pid)
        new = {'t': t, 'id': pid, 'author': F.scrub((author or '').strip() or 'Guest'), 'date': date, 'html': serialize(node), 'atts': list(atts),
               'url': self.doc.url, 'ts': self.doc.ts, 'via': via, 'words': len(' '.join(node.text().split())), 'archived': int(self.doc.archived)}
        old = self.get_post(t, pid)
        if old:
            new = merge(old, new)
        self.db.execute(f'insert or replace into post values({",".join("?" * len(COLS))})',
                        tuple(json.dumps(new[c]) if c == 'atts' else new[c] for c in COLS))

    def posts(self, t):
        out = [dict(zip(COLS, r)) for r in self.db.execute(f'select {",".join(COLS)} from post where t=?', (t,))]
        for p in out:
            p['atts'] = json.loads(p['atts'])
        return sorted(out, key=lambda p: (p['date'] or '', p['id']))


# ---- reading everything and writing the format
class Reader:
    def __init__(self, data, cfg, platform):
        self.data, self.cfg, self.platform = data, cfg, platform
        self.out = os.path.join(data, 'forum')
        self.base = cfg['address']
        self.files = {}       # attachment id -> (path, ts, url, kind)
        self.pics = {}        # picture address -> path
        self.thumbs = set()
        self.used_files = set()
        self.captures = {}    # page -> (capture time, exact address)
        self.names = {}
        self.store = None

    def ours(self, url):
        return F.host(url) == F.host(self.base) or F.host(url) in self.cfg.get('other_hosts', [])

    def read(self):
        store = self.store = Store(os.path.join(self.data, 'posts.sqlite'), self.platform)
        self.find_captures()
        spool = os.path.join(self.data, 'attachments')
        for n, doc in enumerate(documents(self.data)):
            c = self.platform.kind_of(doc.url) if self.ours(doc.url) else None
            kind = c[0] if c else None
            if kind == 'attachment':
                if doc.mime != 'text/html':
                    self.keep_attachment(c[1], doc, spool, n)
                continue
            if doc.mime.startswith('image/') and kind not in ('topic', 'post'):
                if doc.path is None:
                    doc.path = self.spill(spool, f'pic-{n}', doc.data())
                if F.image_kind(doc.path):
                    self.pics[F.clean_url(doc.url)] = doc.path
                continue
            if kind in (None, 'skip'):
                continue
            store.doc = doc
            try:
                self.platform.read(kind, doc.text(), doc, store)
            except Exception as e:      # one broken page must not lose the forum
                print(f'could not read {F.clean_url(doc.url)}: {type(e).__name__}: {e}', file=sys.stderr)
        store.db.commit()
        self.platform.prepare(store)

    def spill(self, folder, name, data):
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def keep_attachment(self, key, doc, spool, n):
        thumb = self.platform.is_thumbnail(doc.url)
        if thumb and key in self.files and key not in self.thumbs:
            return
        self.thumbs.add(key) if thumb else self.thumbs.discard(key)
        if doc.path is None:
            doc.path = self.spill(spool, f'a-{n}', doc.data())
        self.files[key] = (doc.path, doc.ts, doc.url, F.image_kind(doc.path))

    def find_captures(self):
        """Where a link into a dead forum can go: what the archive lists, and before that what we fetched ourselves."""
        index = os.path.join(self.data, 'index.tsv')
        if not os.path.exists(index):
            return
        listed = os.path.join(self.data, 'cdx-full.txt')
        unusable = os.path.join(self.data, 'unusable.txt')
        bad = set(open(unusable).read().splitlines()) if os.path.exists(unusable) else set()
        found = []
        if os.path.exists(listed):
            with open(listed, errors='replace') as f:
                found = sorted((p[0], p[1]) for p in map(str.split, f) if len(p) == 6 and p[2] == '200' and f'{p[0]} {p[1]}' not in bad)
        with open(index, encoding='utf-8') as f:
            next(f, None)
            fetched = sorted((p[2], p[1]) for p in (line.split('\t') for line in f) if len(p) == 6)
        for ts, url in found + fetched:
            if self.ours(url):
                self.captures[self.platform.same_page(url)] = (ts, url)

    # ---- links and pictures
    def wayback(self, ts, url):
        """The capture's own address, session id and all: the archive does not find it without (long dead, so harmless)."""
        if not re.match(r'https?://[^\s"<>]+$', url) or F.has_email(U.unquote(url)):
            return None
        return f'{WB}{ts}/{url}'

    def saved_link(self, url):
        """A link to the capture of a forum address, or the address as words when there is none."""
        if not self.captures:    # read from the live site: it is still there
            return None
        hit = self.captures.get(self.platform.same_page(url))
        link = self.wayback(*hit) if hit else None
        return (link,) if link else (None, url)

    def on_link(self, url):
        if not self.ours(url):
            return None
        kind, key = self.platform.kind_of(url) or (None, None)
        store = self.store
        if kind in ('topic', 'post', 'print'):
            p = self.platform.post_of(url) or (key if kind == 'post' else None)
            t = key[0] if kind != 'post' else self.platform.topic_of(url) or store.p_topic.get(p)
            if t in store.topics:
                held = p and store.db.execute('select 1 from post where t=? and id=?', (t, p)).fetchone()
                return (f'topic:{t}:{p}' if held else f'topic:{t}',)
        if kind == 'board' and key[0] in store.boards:
            return (f'board:{key[0]}',)
        if kind == 'index':
            return ('board:',)
        if kind == 'skip':
            return (None,)
        if kind == 'attachment':
            if key in self.files:
                return (self.local(key, ''),)
            return (None, url) if self.captures else None
        return self.saved_link(url)

    def on_image(self, url, alt):
        c = self.platform.kind_of(url) if self.ours(url) else None
        if re.search(r'/(?:smilies|smileys|smiles|emoticons|emoji)/', url, re.I):
            return ('text', alt)
        if c and c[0] == 'attachment':
            held = self.files.get(c[1])
            if held and held[3]:
                return ('src', self.local(c[1], alt))
            if url.endswith('&inline=1'):     # it stood in an attachment box; the list of attachments names it
                return ('drop',)
            return ('text', f'[picture not saved: {url}]') if self.captures else ('link', url)
        if url in self.pics:
            path = self.pics[url]
            name = os.path.basename(U.urlsplit(url).path) or 'picture'
            if not re.search(r'\.(jpe?g|png|gif|webp)$', name, re.I):
                name = f'picture.{F.image_kind(path)}'
            return ('src', F.put_file(self.out, path, name)[0])
        if F.host(url) == F.host(self.base) and self.captures:
            link = self.saved_link(url)
            return ('link', link[0]) if link[0] else ('text', f'[picture not saved: {url}]')
        return ('link', url)

    def local(self, i, name):
        path, ts, url, kind = self.files[i]
        self.used_files.add(i)
        name = F.safe_name(self.names.get(i) or name or f'attachment-{i}')
        if kind and not re.search(r'\.(jpe?g|png|gif|webp)$', name, re.I):
            name = f'{name}.{kind}'
        return F.put_file(self.out, path, name)[0]

    # ---- writing
    def record(self, a, body):
        rec = {'name': a['name'] or f'attachment {a["id"]}', 'size': None, 'listed_size': a.get('listed_size', ''), 'file': None, 'link': None, 'address': None, 'caption': a.get('caption', ''), 'inline': False}
        key = a['id']
        if key in self.files:
            rec['file'] = self.local(key, a['name'])
            rec['name'] = a['name'] or os.path.basename(rec['file'])
            rec['size'] = os.path.getsize(os.path.join(self.out, rec['file']))
            rec['inline'] = f'src="{rec["file"]}"' in body
        elif a.get('url'):
            rec['address' if self.captures else 'link'] = F.clean_url(a['url'])
        return rec

    def source(self, p):
        ts = p['ts']
        return {'url': F.clean_url(p['url']), 'captured': f'{ts[:4]}-{ts[4:6]}-{ts[6:8]}',
                'archive': self.wayback(ts, p['url']) if p['archived'] else None, 'via': p['via']}

    def write(self):
        store = self.store
        F.reset_output(self.out)
        for (atts,) in store.db.execute('select atts from post where atts != "[]" order by t, id'):
            for a in json.loads(atts):
                if a['name']:
                    self.names.setdefault(a['id'], a['name'])
        years, counts = [], {'topics': 0, 'posts': 0, 'expected': 0}
        clean = F.Cleaner(self.base, self.on_link, self.on_image)
        for t, topic in sorted(store.topics.items()):
            posts = []
            for p in store.posts(t):
                body = self.platform.finish_body(p['author'], clean(F.parse(p['html'])), store)
                atts, seen = [], set()
                for a in p['atts']:
                    if a['id'] not in seen:
                        seen.add(a['id'])
                        atts.append(self.record(a, body))
                posts.append({'id': p['id'], 'author': p['author'], 'date': p['date'], 'body': body, 'attachments': atts, 'source': self.source(p)})
                if p['date']:
                    years.append(int(p['date'][:4]))
            expected = max(topic['expected'], len(posts), 1)
            missing = expected - len(posts)
            ids = sorted(topic['ids'] - {p['id'] for p in posts})[:missing] if missing else []
            first = posts[0] if posts else {}
            author = topic['author'] or first.get('author') or ''
            date = topic['date'] or first.get('date')
            if topic['board'] is None:
                topic['board'] = 0
                store.board(0, name='Board not known')
            store.board(topic['board'])
            F.write_json(os.path.join(self.out, 'topics', f'{t}.json'), {
                'id': t, 'board': topic['board'], 'title': topic['title'] or f'Topic {t}', 'author': author, 'date': date,
                'posts': posts, 'missing': {'count': missing, 'ids': ids}, 'source': posts[0]['source'] if posts else None,
                'address': self.platform.topic_address(topic['board'], t)})
            counts['topics'] += 1
            counts['posts'] += len(posts)
            counts['expected'] += expected
        for b in store.boards.values():
            b['name'] = b['name'] or f'Board {b["id"]}'
        if store.stats and store.stats['as_of'] in store.board_posts:
            store.stats['board_posts'] = sum(store.board_posts[store.stats['as_of']].values())
        F.write_json(os.path.join(self.out, 'forum.json'), {
            'format': 1, 'id': self.cfg['id'], 'name': self.cfg['name'], 'address': self.base, 'platform': self.cfg.get('platform') or self.platform.name,
            'about': self.cfg.get('about', ''), 'years': [min(years), max(years)] if years else None,
            'boards': sorted(store.boards.values(), key=lambda b: (b['order'], b['id'])), 'stated': store.stats})
        report = {**counts, 'missing_posts': counts['expected'] - counts['posts'], 'files_held': len(self.files),
                  'files_not_in_any_post': sorted(set(self.files) - self.used_files, key=str), 'removed': F.removed, 'stated': store.stats}
        F.write_json(os.path.join(self.data, 'report.json'), report)
        store.db.close()
        os.remove(os.path.join(self.data, 'posts.sqlite'))
        return report
