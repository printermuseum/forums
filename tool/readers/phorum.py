#!/usr/bin/python3 -I
"""Phorum 5 reader (any Phorum site): WARC files from Wget -> the format of FORMAT.md.

UNTESTED ON REAL TOPICS. The board index and a board list were checked against saved
pages. The topic page (read.php) is written from Phorum's own "emerald"
template; no real topic has been read with it yet.

usage: python3 -I readers/phorum.py DATADIR CONFIG.json
Reads DATADIR/warc/*.warc[.gz], writes DATADIR/forum/. Posts wait in DATADIR/posts.sqlite,
so memory stays flat however large the forum is.
"""
import datetime as dt, glob, gzip, json, os, re, sqlite3, sys, urllib.parse as U, zlib
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import forumlib as F

UTC = dt.timezone.utc
MONTHS = 'January February March April May June July August September October November December'.split()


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
            n = int(head.get('content-length', 0))
            yield head, f.read(n)


def http_body(block):
    """(status, headers, body) of a response record."""
    top, _, body = block.partition(b'\r\n\r\n')
    lines = top.decode('latin-1').split('\r\n')
    status = int((lines[0].split() + ['0', '0'])[1])
    head = {k.strip().lower(): v.strip() for k, _, v in (x.partition(':') for x in lines[1:])}
    if head.get('transfer-encoding', '').lower() == 'chunked':
        out, i = [], 0
        while True:
            j = body.find(b'\r\n', i)
            if j < 0:
                break
            n = int(body[i:j].split(b';')[0] or b'0', 16)
            if not n:
                break
            out.append(body[j + 2:j + 2 + n])
            i = j + 4 + n
        body = b''.join(out)
    enc = head.get('content-encoding', '').lower()
    if enc in ('gzip', 'x-gzip', 'deflate'):
        body = zlib.decompressobj(47 if enc != 'deflate' else zlib.MAX_WBITS).decompress(body, 50 << 20)
    return status, head, body


def date_of(text):
    """'07/19/2025 05:59AM' or 'July 19, 2025 05:59AM', in the server's clock."""
    m = re.search(r'(\d\d)/(\d\d)/(\d{4}) (\d\d):(\d\d)([AP]M)', text)
    if m:
        month, d, y, h, mi, half = m.groups()
        month = int(month)
    else:
        m = re.search(r'(%s) (\d{1,2}), (\d{4}) (\d\d):(\d\d)([AP]M)' % '|'.join(MONTHS), text)
        if not m:
            return None
        month, d, y, h, mi, half = m.groups()
        month = MONTHS.index(month) + 1
    return f'{int(y):04}-{month:02}-{int(d):02}T{int(h) % 12 + (12 if half == "PM" else 0):02}:{mi}:00'


def args(url):
    """read.php?1,2,3,page=4 -> ('read.php', [1,2,3], {'page': '4'})"""
    u = U.urlsplit(url)
    nums, named = [], {}
    for part in u.query.split(','):
        if part.isdigit():
            nums.append(int(part))
        elif '=' in part:
            k, _, v = part.partition('=')
            named[k] = U.unquote(v)
    return os.path.basename(u.path), nums, named


class Forum:
    def __init__(self, data, cfg):
        self.data, self.cfg, self.base = data, cfg, cfg['address']
        self.out = os.path.join(data, 'forum')
        path = os.path.join(data, 'posts.sqlite')
        if os.path.exists(path):
            os.remove(path)
        self.db = sqlite3.connect(path)
        self.db.executescript('''
            create table post(id integer primary key, t int, f int, author text, date text, subject text, body text, atts text, url text, captured text);
            create index post_t on post(t); create index post_a on post(author);
            create table topic(t integer primary key, f int, title text, pages int);
            create table board(f integer primary key, name text, description text, ord int);
            create table file(id integer primary key, warc text, url text);
            create table sig(author text, tail text, primary key(author, tail));''')

    # ---- reading
    def read(self):
        for path in sorted(glob.glob(os.path.join(self.data, 'warc', '*.warc*'))):
            for head, block in warc_records(path):
                if head.get('warc-type') != 'response':
                    continue
                url = head.get('warc-target-uri', '').strip('<>')
                if not url.startswith(self.base):
                    continue
                status, http, body = http_body(block)
                if status != 200:
                    continue
                captured = head.get('warc-date', '')[:10]
                script, nums, named = args(url)
                if script == 'file.php':
                    self.keep_file(named, http, body)
                    continue
                page = body.decode('utf-8', 'replace')
                if 'id="phorum"' not in page:
                    continue
                if script == 'read.php' and nums:
                    self.read_page(page, nums, url, captured)
                elif script == 'list.php' and nums:
                    self.list_page(page, nums[0])
                elif script in ('index.php', ''):
                    self.index_page(page)
            self.db.commit()

    def keep_file(self, named, http, body):
        i = named.get('file', '')
        if not i.isdigit() or 'text/html' in http.get('content-type', '') or len(body) > 30 << 20:
            return
        raw = os.path.join(self.data, 'attachments', f'{int(i) // 1000}', i)
        os.makedirs(os.path.dirname(raw), exist_ok=True)
        with open(raw, 'wb') as f:
            f.write(body)
        self.db.execute('insert or replace into file values(?,?,?)', (int(i), raw, named.get('filename', '')))

    def board(self, f, name='', description='', order=None):
        self.db.execute('insert or ignore into board values(?,?,?,?)', (f, '', '', 100000 + f))
        if name:
            self.db.execute('update board set name=? where f=?', (F.scrub(name), f))
        if description:
            self.db.execute('update board set description=? where f=?', (F.scrub(description), f))
        if order is not None:
            self.db.execute('update board set ord=? where f=?', (order, f))

    def index_page(self, page):
        root, order = F.parse(page), 0
        for h3 in root.find_all('h3'):
            a = h3.find('a')
            script, nums, _ = args(a.attrs.get('href', '')) if a else ('', [], {})
            if script == 'list.php' and nums:
                order += 1
                self.board(nums[0], a.text().strip(), order=order)

    def list_page(self, page, f):
        root = F.parse(page)
        h1 = root.find('h1', 'heading')
        desc = root.find('div', 'description')
        if h1:
            self.board(f, h1.text().strip(), ' '.join(desc.text().replace('\xa0', ' ').split()) if desc else '')

    def read_page(self, page, nums, url, captured):
        root = F.parse(page)
        f, t = nums[0], nums[1] if len(nums) > 1 else None
        if t is None:
            return
        self.board(f)
        for m in root.find_all('div', 'message'):
            who, body = m.find('div', 'message-author'), m.find('div', 'message-body')
            small = m.find('small')
            if not who or not body:
                continue
            author_link = who.find('a')
            author = (author_link or who).text().strip()
            pid, subject, date = None, '', None
            for s in m.find_all('small'):
                a = s.find('a')
                if a and args(a.attrs.get('href', ''))[0] == 'read.php':
                    n = args(a.attrs['href'])[1]
                    pid = n[2] if len(n) > 2 else n[1] if len(n) > 1 else None
                    subject, date = a.text().strip(), date_of(s.text())
                    break
            if pid is None:
                continue
            atts = []
            for box in body.find_all('div', 'attachments'):
                links = box.find_all('a')
                texts = re.split(r'\n', box.text())
                for a in links:
                    script, _, named = args(a.attrs.get('href', ''))
                    if script == 'file.php' and named.get('file', '').isdigit() and 'download' in named:
                        i = int(named['file'])
                        line = next((x for x in texts if named.get('filename', '\0') in x), '')
                        size = re.search(r'\(([\d.]+ ?[KMG]?B)\)', line)
                        atts.append({'id': i, 'name': F.safe_name(named.get('filename', '')), 'listed_size': size[1] if size else ''})
                if not atts:   # no download links: take the open links
                    for a in links:
                        named = args(a.attrs.get('href', ''))[2]
                        if named.get('file', '').isdigit():
                            atts.append({'id': int(named['file']), 'name': F.safe_name(named.get('filename', '')), 'listed_size': ''})
            body.kids = [k for k in body.kids if isinstance(k, str) or not ({'attachments', 'message-options', 'message-moderation'} & set(k.cls()))]
            # the body is kept as cleaned HTML; links are settled when everything is known
            clean = F.Cleaner(self.base, on_image=lambda u, alt: self.image(u, alt))(body)
            self.db.execute('insert or replace into post values(?,?,?,?,?,?,?,?,?,?)',
                            (pid, t, f, F.scrub(author), date, F.scrub(subject), clean, json.dumps(atts), F.clean_url(url), captured))
        self.db.execute('insert or ignore into topic values(?,?,?,1)', (t, f, ''))
        pages = re.search(r'Page \d+ of (\d+)', page)
        if pages:
            self.db.execute('update topic set pages=max(pages,?) where t=?', (int(pages[1]), t))

    def image(self, url, alt):
        if '/mods/smileys/' in url or '/smileys/' in url:
            return ('text', alt)
        script, _, named = args(url)
        if script == 'file.php' and F.host(url) == F.host(self.base) and named.get('file', '').isdigit():
            return ('src', f'phorum-file:{named["file"]}')
        return ('link', url)

    # ---- signatures: Phorum glues them to the body, so look for an ending an author repeats
    def find_signatures(self):
        authors = self.db.execute('select author, count(*) from post group by author having count(*) >= 3').fetchall()
        for author, total in authors:
            seen = {}
            for (body,) in self.db.execute('select body from post where author=?', (author,)):
                parts = body.split('<br><br>')
                for k in range(1, min(4, len(parts))):
                    tail = '<br><br>'.join(parts[-k:])
                    seen[tail] = seen.get(tail, 0) + 1
            for tail, n in seen.items():
                if n >= 3 and n >= total * 0.5 and len(F.plain(tail)) > 3:
                    self.db.execute('insert or ignore into sig values(?,?)', (author, tail))

    def without_signature(self, author, body):
        tails = [r[0] for r in self.db.execute('select tail from sig where author=?', (author,))]
        for tail in sorted(tails, key=len, reverse=True):
            if body.endswith('<br><br>' + tail):
                F.removed['signatures'] += 1
                return body[:-len(tail) - 8]
        m = re.search(r'<br><br>(?:--|__{3,}|---{2,})\s*<br>(?:(?!<br><br>).)*$', body, re.S)
        if m:
            F.removed['signatures'] += 1
            return body[:m.start()]
        return body

    # ---- writing
    def held(self, i):
        return self.db.execute('select warc, url from file where id=?', (i,)).fetchone()

    def put(self, i, name):
        raw, stored = self.held(i)
        name = F.safe_name(name or stored or f'attachment-{i}')
        return F.put_file(self.out, raw, name)

    def links(self, body):
        def picture(m):
            i = int(m[1])
            row = self.held(i)
            if row and F.image_kind(row[0]):
                return f'<img src="{self.put(i, row[1])[0]}"'
            return f'<img data-gone="{i}"'
        body = re.sub(r'<img src="phorum-file:(\d+)"', picture, body)
        body = re.sub(r'<img data-gone="(\d+)"[^>]*>', lambda m: f'<a href="{self.base}file.php?file={m[1]}">picture</a>', body)

        def link(m):
            url = m[1].replace('&amp;', '&')
            if not url.startswith(self.base):
                return m[0]
            script, nums, named = args(url)
            if script == 'read.php' and len(nums) > 1 and self.db.execute('select 1 from topic where t=?', (nums[1],)).fetchone():
                frag = re.match(r'msg-(\d+)', U.urlsplit(url).fragment)
                return f'href="topic:{nums[1]}{":" + frag[1] if frag else ""}"'
            if script == 'list.php' and nums and self.db.execute('select 1 from board where f=?', (nums[0],)).fetchone():
                return f'href="board:{nums[0]}"'
            if script == 'file.php' and named.get('file', '').isdigit() and self.held(int(named['file'])):
                return f'href="{self.put(int(named["file"]), named.get("filename"))[0]}"'
            return m[0]
        return re.sub(r'href="([^"]*)"', link, body)

    def write(self):
        F.reset_output(self.out)
        self.find_signatures()
        counts, years = {'topics': 0, 'posts': 0, 'missing_posts': 0}, [9999, 0]
        for t, f, pages in self.db.cursor().execute('select t, f, pages from topic order by t'):
            posts = []
            for pid, author, date, subject, body, atts, url, captured in self.db.execute(
                    'select id,author,date,subject,body,atts,url,captured from post where t=? order by date, id', (t,)).fetchall():
                body = self.links(self.without_signature(author, body))
                records = []
                for a in json.loads(atts):
                    rec = {'name': a['name'], 'size': None, 'listed_size': a['listed_size'], 'file': None, 'link': None, 'caption': '', 'inline': False}
                    if self.held(a['id']):
                        rec['file'], rec['size'] = self.put(a['id'], a['name'])
                        rec['inline'] = f'src="{rec["file"]}"' in body
                    else:
                        rec['link'] = f'{self.base}file.php?file={a["id"]}'
                    records.append(rec)
                posts.append({'id': pid, 'author': author, 'date': date, 'body': body, 'attachments': records, '_subject': subject,
                              'source': {'url': url, 'captured': captured, 'archive': None, 'via': 'page'}})
                if date:
                    years = [min(years[0], int(date[:4])), max(years[1], int(date[:4]))]
            if not posts:
                continue
            title = re.sub(r'^(?:Re: )+', '', posts[0]['_subject'])
            for p in posts:
                del p['_subject']
            F.write_json(os.path.join(self.out, 'topics', f'{t}.json'), {
                'id': t, 'board': f, 'title': title, 'author': posts[0]['author'], 'date': posts[0]['date'],
                'posts': posts, 'missing': {'count': 0, 'ids': []}, 'source': posts[0]['source']})
            counts['topics'] += 1
            counts['posts'] += len(posts)
        boards = [{'id': f, 'name': n or f'Board {f}', 'description': d, 'category': '', 'order': o}
                  for f, n, d, o in self.db.execute('select f,name,description,ord from board order by ord')]
        F.write_json(os.path.join(self.out, 'forum.json'), {
            'format': 1, 'id': self.cfg['id'], 'name': self.cfg['name'], 'address': self.base, 'platform': self.cfg['platform'],
            'about': self.cfg.get('about', ''), 'years': years if years[1] else None, 'boards': boards, 'stated': None})
        F.write_json(os.path.join(self.data, 'report.json'), {**counts, 'removed': F.removed})
        print(json.dumps({**counts, 'removed': F.removed}))


def main():
    with open(sys.argv[2], encoding='utf-8') as fh:
        cfg = json.load(fh)
    forum = Forum(sys.argv[1], cfg)
    forum.read()
    forum.write()


if __name__ == '__main__':
    main()
