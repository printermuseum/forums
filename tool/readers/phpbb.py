#!/usr/bin/python3 -I
"""phpBB 3 reader: saved viewtopic/viewforum/index pages and Atom feeds -> the format of FORMAT.md.

usage: python3 -I readers/phpbb.py DATADIR CONFIG.json
DATADIR holds index.tsv and raw/ (see fetch_wayback_phpbb.py); the result goes to DATADIR/forum/.
"""
import copy, datetime as dt, json, os, re, sys, urllib.parse as U
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import forumlib as F

WB = 'https://web.archive.org/web/'
UTC = dt.timezone.utc


def num(v):
    m = re.match(r'\d+', v or '')
    return int(m[0]) if m else None


def q_of(url):
    u = U.urlsplit(url)
    return re.sub(r'^/forum(?=/)', '', u.path) or '/', dict(U.parse_qsl(u.query))


def wayback(ts, url):
    """The capture's own address, session id and all: the archive does not find it without (long dead, so harmless)."""
    if not re.match(r'https?://[^\s"<>]+$', url) or F.has_email(U.unquote(url)):
        return None
    return f'{WB}{ts}/{url}'


def same_page(url):
    """What makes two addresses of the forum the same page: path and query, without the session id."""
    where, q = q_of(url)
    q.pop('sid', None)
    return where, tuple(sorted(q.items()))


def captured(ts):
    return f'{ts[:4]}-{ts[4:6]}-{ts[6:8]}'


def board_date(text, hours=0.0):
    """'Tue Dec 10, 2013 2:00 am' in the board's clock -> ISO in UTC."""
    m = re.search(r'([A-Z][a-z]{2}) (\d{1,2}), (\d{4}) (\d{1,2}):(\d\d) ([ap]m)', text)
    if not m:
        return None
    month = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split().index(m[1]) + 1
    hour = int(m[4]) % 12 + (12 if m[6] == 'pm' else 0)
    d = dt.datetime(int(m[3]), month, int(m[2]), hour, int(m[5]), tzinfo=UTC) - dt.timedelta(hours=hours)
    return d.isoformat().replace('+00:00', 'Z')


def offset_of(page):
    m = re.search(r'All times are UTC(?:\s*([+-])\s*(\d{1,2})(?::(\d\d))?)?(?: hours?)?(\s*\[\s*DST\s*\])?', page)
    if not m:
        return 0.0
    h = int(m[2] or 0) + int(m[3] or 0) / 60
    return (-h if m[1] == '-' else h) + (1 if m[4] else 0)


class Forum:
    def __init__(self, data, config):
        self.data, self.cfg = data, config
        self.out = os.path.join(data, 'forum')
        self.base = config['address']
        self.topics = {}      # id -> dict
        self.boards = {}      # id -> dict
        self.stats = None
        self.board_posts = {}   # capture day -> {board: posts its front page listed}
        self.files = {}       # attachment id -> (path, ts, url, kind)
        self.pics = {}        # picture address -> path
        self.thumbs = set()
        self.used_files = set()
        self.p_topic = {}     # post id -> topic id
        self.captures = {}    # page -> (capture time, exact address)

    def topic(self, t):
        return self.topics.setdefault(t, {'id': t, 'board': None, 'title': '', 'author': None, 'date': None, 'posts': {}, 'expected': 0, 'ids': set()})

    def board(self, f, **kw):
        b = self.boards.setdefault(f, {'id': f, 'name': '', 'description': '', 'category': '', 'order': 1000 + f})
        for k, v in kw.items():
            if v:
                b[k] = v

    # ---- reading
    def read(self):
        rows = []
        with open(os.path.join(self.data, 'index.tsv'), encoding='utf-8') as f:
            next(f)
            for line in f:
                file, url, ts, size, sha, mime = line.rstrip('\n').split('\t')
                rows.append((ts, url, os.path.join(self.data, 'raw', os.path.basename(file)), mime))
        rows.sort()   # oldest first, so later captures win
        self.find_captures(rows)
        for ts, url, path, mime in rows:
            where, q = q_of(url)
            if where == '/download/file.php':
                i = num(q.get('id'))
                if i and mime != 'text/html' and 'avatar' not in q:
                    if 't' in q and i in self.files and i not in self.thumbs:
                        continue
                    self.thumbs.add(i) if 't' in q else self.thumbs.discard(i)
                    self.files[i] = (path, ts, url, F.image_kind(path))
                continue
            if mime.startswith('image/') and not url.startswith(self.base + 'viewtopic'):
                if F.image_kind(path):
                    self.pics[F.clean_url(url)] = path
                continue
            with open(path, 'rb') as fh:
                page = fh.read().decode('utf-8', 'replace')
            if where == '/viewtopic.php':
                self.topic_page(page, url, ts, q)
            elif where == '/viewforum.php':
                self.list_page(page, url, ts, q)
            elif where in ('/index.php', '/'):
                self.index_page(page, ts)
            elif where == '/feed.php':
                self.feed(page, url, ts, q)

    def find_captures(self, rows):
        """Where a link into the dead forum can go: what the archive lists, and before that what we fetched ourselves."""
        listed = os.path.join(self.data, 'cdx-full.txt')
        unusable = os.path.join(self.data, 'unusable.txt')
        bad = set(open(unusable).read().splitlines()) if os.path.exists(unusable) else set()
        found = []
        if os.path.exists(listed):
            with open(listed, errors='replace') as f:
                found = sorted((p[0], p[1]) for p in map(str.split, f) if len(p) == 6 and p[2] == '200' and f'{p[0]} {p[1]}' not in bad)
        for ts, url in found + [(ts, url) for ts, url, _, mime in rows if not url.startswith('pic ')]:
            if F.host(url) == F.host(self.base) or F.host(url) in self.cfg.get('other_hosts', []):
                self.captures[same_page(url)] = (ts, url)

    def saved_link(self, url):
        """A link to the capture of a forum address, or the address as words when there is none."""
        hit = self.captures.get(same_page(url))
        link = wayback(hit[0], hit[1]) if hit else None
        return (link,) if link else (None, url)

    def index_page(self, page, ts):
        root = F.parse(page)
        m = re.search(r'Total posts <strong>(\d+)</strong>.{0,40}?Total topics <strong>(\d+)</strong>', page, re.S)
        if m:
            self.stats = {'posts': int(m[1]), 'topics': int(m[2]), 'as_of': captured(ts)}
        order, category = 0, ''
        for block in root.walk():
            if block.tag == 'div' and 'forabg' in block.cls():
                head = block.find('dt')
                category = head.text().strip() if head else ''
                for li in block.find_all('li', 'row'):
                    a = li.find('a', 'forumtitle')
                    if not a:
                        continue
                    f = num(q_of(U.urljoin(self.base, a.attrs.get('href', '')))[1].get('f'))
                    if not f:
                        continue
                    dtag = li.find('dt')
                    desc = []
                    for k in dtag.kids[dtag.kids.index(a) + 1:] if a in dtag.kids else []:
                        if isinstance(k, str):
                            desc.append(k)
                        elif k.tag in ('strong', 'dd', 'div'):
                            break
                        elif k.tag != 'br':
                            desc.append(k.text())
                    order += 1
                    n = li.find('dd', 'posts')
                    if n and num(n.text().strip()) is not None:
                        self.board_posts.setdefault(captured(ts), {})[f] = num(n.text().strip())
                    self.board(f, name=a.text().strip(), description=F.scrub(' '.join(' '.join(desc).split())), category=category, order=order)

    def list_page(self, page, url, ts, q):
        root = F.parse(page)
        f = num(q.get('f'))
        off = offset_of(page)
        h2 = root.find('h2')
        if f and h2:
            self.board(f, name=h2.text().strip())
        for li in root.find_all('li', 'row'):
            sub = li.find('a', 'forumtitle')
            if sub:
                s = num(q_of(U.urljoin(self.base, sub.attrs.get('href', '')))[1].get('f'))
                if s:
                    self.board(s, name=sub.text().strip())
                continue
            a = li.find('a', 'topictitle')
            if not a:
                continue
            aq = q_of(U.urljoin(self.base, a.attrs.get('href', '')))[1]
            t = num(aq.get('t'))
            if not t:
                continue
            topic = self.topic(t)
            if 'global-announce' not in li.cls():
                topic['board'] = num(aq.get('f')) or f or topic['board']
            elif topic['board'] is None:
                topic['board'] = num(aq.get('f')) or f
            topic['title'] = topic['title'] or F.scrub(a.text().strip())
            first = li.find('dt').text()
            m = re.search(r'by\s+(.+?)\s*»\s*(.+)', first, re.S)
            if m:
                topic['author'] = F.scrub(m[1].strip())
                topic['date'] = board_date(m[2], off) or topic['date']
            r = li.find('dd', 'posts')
            if r and num(r.text().strip()) is not None:
                topic['expected'] = max(topic['expected'], num(r.text().strip()) + 1)
            for link in li.find_all('a'):
                p = num(q_of(U.urljoin(self.base, link.attrs.get('href', '')))[1].get('p'))
                if p:
                    topic['ids'].add(p)
                    self.p_topic[p] = t

    def topic_page(self, page, url, ts, q):
        root = F.parse(page)
        off = offset_of(page)
        posts = [n for n in root.find_all('div', 'post') if re.fullmatch(r'p\d+', n.attrs.get('id', ''))]
        if not posts:
            return
        t = num(q.get('t'))
        h2 = root.find('h2')
        link = h2.find('a') if h2 else None
        f = None
        if link:
            hq = q_of(U.urljoin(self.base, link.attrs.get('href', '')))[1]
            t, f = num(hq.get('t')) or t, num(hq.get('f'))
        if not t:
            return
        topic = self.topic(t)
        crumbs = root.find('li', 'icon-home')
        if crumbs:
            for a in crumbs.find_all('a'):
                where, cq = q_of(U.urljoin(self.base, a.attrs.get('href', '')))
                if where == '/viewforum.php' and num(cq.get('f')):
                    f = num(cq['f'])
                    self.board(f, name=a.text().strip())
        if f:
            topic['board'] = f
        if h2:
            topic['title'] = F.scrub(h2.text().strip())
        m = re.search(r'\b(\d+) posts?\s*(?:&bull;|•)', page)
        if m:
            topic['expected'] = max(topic['expected'], int(m[1]))
        for n in posts:
            pid = int(n.attrs['id'][1:])
            author_p = n.find('p', 'author')
            content = n.find('div', 'content')
            if not author_p or not content:
                continue
            s = author_p.find('strong')
            who = s.text().strip() if s else (re.search(r'by\s+(.+?)\s*»', author_p.text()) or [0, 'Guest'])[1]
            date = board_date(author_p.text(), off)
            atts = []
            content = copy.deepcopy(content)
            self.lift_inline(content, atts)
            for box in n.find_all('dl', 'attachbox'):
                for dl in box.find_all('dl'):
                    if dl is not box:
                        a = self.attachment(dl)
                        if a:
                            atts.append(a)
            self.post(t, pid, F.scrub(who), date, content, atts, url, ts, 'page')

    def attachment(self, dl):
        ref, name = None, ''
        for n in dl.walk():
            u = n.attrs.get('href') or n.attrs.get('src') or ''
            if 'download/file.php' in u:
                where, q = q_of(U.urljoin(self.base, u))
                if num(q.get('id')):
                    ref = ref or num(q['id'])
                    if n.tag == 'img':
                        name = name or n.attrs.get('alt', '')
                    elif not n.find('img'):
                        name = name or n.text().strip()
        if not ref:
            return None
        text = dl.text()
        m = re.search(r'^\s*(.+?)\s*\(([\d.]+ (?:Bytes|KiB|MiB))\)', text, re.M)
        if m and not name:
            name = m[1]
        size = re.search(r'\(([\d.]+ (?:Bytes|KiB|MiB))\)', text)
        cap = next((e.text().strip() for e in dl.find_all('em')), '')
        return {'id': ref, 'name': F.safe_name(name) if name else '', 'listed_size': size[1] if size else '', 'caption': F.scrub(cap)}

    def lift_inline(self, node, atts):
        """Take phpBB's inline attachment boxes out of a body; pictures stay where they were."""
        for i, k in enumerate(node.kids):
            if isinstance(k, str):
                continue
            if 'inline-attachment' in k.cls() or 'attachbox' in k.cls() or (k.tag == 'dl' and ('file' in k.cls() or 'thumbnail' in k.cls())):
                a = self.attachment(k)
                new = F.Node('span')
                if a:
                    atts.append(a)
                    held = self.files.get(a['id'])
                    if held and held[3]:
                        a['inline'] = True
                        new.kids = [F.Node('br'), F.Node('img', {'src': f'download/file.php?id={a["id"]}', 'alt': a['caption'] or a['name']}), F.Node('br')]
                node.kids[i] = new
            else:
                self.lift_inline(k, atts)

    def feed(self, page, url, ts, q):
        entries = re.findall(r'<entry>(.*?)</entry>', page, re.S)
        for e in entries:
            link = re.search(r'<id>([^<]+)</id>', e)
            content = re.search(r'<content [^>]*><!\[CDATA\[(.*?)\]\]></content>', e, re.S)
            if not link or not content:
                continue
            lq = q_of(link[1].replace('&amp;', '&'))[1]
            t, pid = num(lq.get('t')), num(lq.get('p'))
            if not t or not pid:
                continue
            who = re.search(r'<author><name><!\[CDATA\[(.*?)\]\]></name></author>', e, re.S)
            when = re.search(r'<published>([^<]+)</published>', e) or re.search(r'<updated>([^<]+)</updated>', e)
            title = re.search(r'<title[^>]*><!\[CDATA\[(.*?)\]\]></title>', e, re.S)
            cat = re.search(r'<category [^>]*viewforum\.php\?f=(\d+)', e)
            topic = self.topic(t)
            f = num(cat[1]) if cat else num(q.get('f'))
            if f and topic['board'] is None:
                topic['board'] = f
            if title and not topic['title']:
                topic['title'] = F.scrub(re.sub(r'^(?:.*? • )?(?:Re: )?', '', F.parse(title[1]).text().strip()))
            body = re.split(r'<p>Statistics: Posted by ', content[1])[0]
            node = F.parse(body)
            # feeds carry newlines as <br />; the newline characters around them are only layout
            date = None
            if when:
                try:
                    date = dt.datetime.fromisoformat(when[1]).astimezone(UTC).isoformat().replace('+00:00', 'Z')
                except ValueError:
                    pass
            atts = []
            self.lift_inline(node, atts)
            self.post(t, pid, F.scrub(who[1].strip() if who else 'Guest'), date, node, atts, url, ts, 'feed')

    def post(self, t, pid, who, date, node, atts, url, ts, via):
        self.p_topic[pid] = t
        topic = self.topic(t)
        topic['ids'].add(pid)
        new = {'id': pid, 'author': who, 'date': date, 'node': node, 'atts': atts, 'url': url, 'ts': ts, 'via': via,
               'words': len(' '.join(node.text().split()))}
        old = topic['posts'].get(pid)
        if old is None:
            topic['posts'][pid] = new
            return
        topic['posts'][pid] = merge(old, new)

    # ---- writing
    def on_link(self, url):
        u = U.urlsplit(url)
        if F.host(url) != F.host(self.base) and F.host(url) not in self.cfg.get('other_hosts', []):
            return None
        where, q = q_of(url)
        if where == '/viewtopic.php':
            p = num(q.get('p')) or num(u.fragment.lstrip('p'))
            t = num(q.get('t')) or self.p_topic.get(p)
            if t in self.topics:
                return (f'topic:{t}:{p}' if p in self.topics[t]['posts'] else f'topic:{t}',)
        if where == '/viewforum.php' and num(q.get('f')) in self.boards:
            return (f'board:{num(q["f"])}',)
        if where in ('/index.php', '/') and not q:
            return ('board:',)
        if where in ('/memberlist.php', '/ucp.php', '/posting.php', '/search.php'):
            return (None,)
        if where == '/download/file.php':
            held = self.files.get(num(q.get('id')))
            if held:
                return (self.local(num(q['id']), ''),)
            return (None, url)     # an attachment we do not hold was never captured in a usable form
        return self.saved_link(url)

    def on_image(self, url, alt):
        where, q = q_of(url)
        if '/images/smilies/' in where:
            return ('text', alt)
        if where == '/download/file.php':
            i = num(q.get('id'))
            held = self.files.get(i)
            if held and held[3]:
                return ('src', self.local(i, alt))
            return ('text', f'[picture not saved: {url}]')
        if url in self.pics:
            path = self.pics[url]
            name = os.path.basename(U.urlsplit(url).path) or 'picture'
            if not re.search(r'\.(jpe?g|png|gif|webp)$', name, re.I):
                name = f'picture.{F.image_kind(path)}'
            return ('src', F.put_file(self.out, path, name)[0])
        if F.host(url) == F.host(self.base):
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

    def write(self):
        F.reset_output(self.out)
        self.names = {}
        for t in self.topics.values():
            for p in t['posts'].values():
                for a in p['atts']:
                    if a['name']:
                        self.names.setdefault(a['id'], a['name'])
        years, counts = [], {'topics': 0, 'posts': 0, 'expected': 0}
        for t, topic in sorted(self.topics.items()):
            posts = []
            for p in sorted(topic['posts'].values(), key=lambda p: (p['date'] or '', p['id'])):
                clean = F.Cleaner(self.base, self.on_link, self.on_image)
                body = clean(p['node'])
                atts, seen = [], set()
                for a in p['atts']:
                    if a['id'] in seen:
                        continue
                    seen.add(a['id'])
                    rec = {'name': a['name'] or f'attachment {a["id"]}', 'size': None, 'listed_size': a['listed_size'], 'file': None, 'link': None, 'address': None, 'caption': a['caption'], 'inline': False}
                    held = self.files.get(a['id'])
                    if held:
                        rec['file'] = self.local(a['id'], a['name'])
                        rec['name'] = a['name'] or os.path.basename(rec['file'])
                        rec['size'] = os.path.getsize(os.path.join(self.out, rec['file']))
                        rec['inline'] = f'src="{rec["file"]}"' in body
                    else:
                        rec['address'] = U.urljoin(self.base, 'download/file.php?id=%d' % a['id'])
                    atts.append(rec)
                posts.append({'id': p['id'], 'author': p['author'], 'date': p['date'], 'body': body, 'attachments': atts,
                              'source': {'url': F.clean_url(p['url']), 'captured': captured(p['ts']), 'archive': wayback(p['ts'], p['url']), 'via': p['via']}})
                if p['date']:
                    years.append(int(p['date'][:4]))
            expected = max(topic['expected'], len(posts), 1)
            missing = expected - len(posts)
            ids = sorted(topic['ids'] - set(topic['posts']))[:missing] if missing else []
            first = posts[0] if posts else {}
            author = topic['author'] or first.get('author') or ''
            date = topic['date'] or first.get('date')
            if topic['board'] is None:
                topic['board'] = 0
                self.board(0, name='Board not known')
            self.board(topic['board'])
            src = next((p['source'] for p in posts), None)
            F.write_json(os.path.join(self.out, 'topics', f'{t}.json'), {
                'id': t, 'board': topic['board'], 'title': topic['title'] or f'Topic {t}', 'author': author, 'date': date,
                'posts': posts, 'missing': {'count': missing, 'ids': ids}, 'source': src,
                'address': U.urljoin(self.base, f'viewtopic.php?f={topic["board"]}&t={t}')})
            counts['topics'] += 1
            counts['posts'] += len(posts)
            counts['expected'] += expected
        for b in self.boards.values():
            b['name'] = b['name'] or f'Board {b["id"]}'
        if self.stats and self.stats['as_of'] in self.board_posts:
            self.stats['board_posts'] = sum(self.board_posts[self.stats['as_of']].values())
        unplaced = sorted(set(self.files) - self.used_files)
        F.write_json(os.path.join(self.out, 'forum.json'), {
            'format': 1, 'id': self.cfg['id'], 'name': self.cfg['name'], 'address': self.base, 'platform': self.cfg['platform'],
            'about': self.cfg.get('about', ''), 'years': [min(years), max(years)] if years else None,
            'boards': sorted(self.boards.values(), key=lambda b: (b['order'], b['id'])), 'stated': self.stats})
        report = {**counts, 'missing_posts': counts['expected'] - counts['posts'], 'files_held': len(self.files),
                  'files_not_in_any_post': unplaced, 'removed': F.removed, 'stated': self.stats}
        F.write_json(os.path.join(self.data, 'report.json'), report)
        print(json.dumps(report))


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


def main():
    data, config = sys.argv[1], sys.argv[2]
    with open(config, encoding='utf-8') as f:
        cfg = json.load(f)
    forum = Forum(data, cfg)
    forum.read()
    forum.write()


if __name__ == '__main__':
    main()
