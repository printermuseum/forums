"""phpBB 3 (prosilver): viewtopic, viewforum and index pages, and Atom feeds."""
import copy, datetime as dt, re, urllib.parse as U

import forumlib as F
from readers.base import Platform, num, split

UTC = dt.timezone.utc


def q_of(url):
    path, q = split(url)
    return re.sub(r'^/forum(?=/)', '', path) or '/', q


def day(ts):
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


class PhpBB(Platform):
    key, name = 'phpbb', 'phpBB 3'
    probes = ('index.php', 'viewforum.php', 'viewtopic.php')

    @classmethod
    def detect(cls, page):
        return bool(re.search(r'viewforum\.php|viewtopic\.php', page)) and ('phpBB' in page or 'id="phpbb"' in page)

    def classify(self, path, q):
        t, p, f, start = num(q.get('t')), num(q.get('p')), num(q.get('f')), num(q.get('start')) or 0
        if path == 'viewtopic.php':
            if q.get('view') == 'print' and t:
                return 'print', (t, start)
            if t and not (p and 'start' not in q):
                return 'topic', (t, start)
            return ('post', p) if p else None
        if path == 'viewforum.php':
            return ('board', (f, start)) if f else None
        if path in ('index.php', ''):
            return None if q else ('index', None)
        if path == 'download/file.php':
            return ('attachment', num(q['id'])) if num(q.get('id')) and 'avatar' not in q else ('skip', None) if 'avatar' in q else None
        if path == 'feed.php':
            return 'feed', (q.get('f'), q.get('t'))
        if path in ('memberlist.php', 'ucp.php', 'posting.php', 'search.php', 'mcp.php', 'report.php'):
            return 'skip', None
        return None

    def topic_of(self, url):
        return num(split(url)[1].get('t'))

    def is_thumbnail(self, url):
        return 't' in split(url)[1]

    def topic_address(self, board, topic):
        return U.urljoin(self.base, f'viewtopic.php?f={board}&t={topic}')

    def valid(self, kind, page):
        if kind in ('topic', 'post', 'print'):
            return 'class="postbody"' in page or '<div class="author">' in page or bool(re.search(r'<div id="p\d+" class="post[ "]', page))
        if kind == 'board':
            return 'viewtopic.php' in page or 'topiclist' in page or 'forumlink' in page
        if kind == 'index':
            return 'viewforum.php' in page and 'Total' in page
        if kind == 'feed':
            return '<entry>' in page
        return True

    def bodies(self, root):
        return root.find_all('div', 'content') + root.find_all('content')

    def pictures(self, page):
        body = ''.join(re.findall(r'<div class="content">(.*?)</div>\s*(?:<dl|<div|</div)', page, re.S) + re.findall(r'<content [^>]*><!\[CDATA\[(.*?)\]\]>', page, re.S))
        return re.findall(r'<img [^>]*\bsrc="([^"]+)"', body)

    def read(self, kind, page, doc, store):
        url, ts = doc.url, doc.ts
        path, q = q_of(url)
        if path == '/viewtopic.php':
            self.topic_page(page, url, q, store)
        elif path == '/viewforum.php':
            self.list_page(page, url, q, store)
        elif path == '/feed.php':
            self.feed(page, q, store)
        elif kind == 'index':
            self.index_page(page, ts, store)

    def index_page(self, page, ts, store):
        root = F.parse(page)
        m = re.search(r'Total posts <strong>(\d+)</strong>.{0,40}?Total topics <strong>(\d+)</strong>', page, re.S)
        if m:
            store.stats = {'posts': int(m[1]), 'topics': int(m[2]), 'as_of': day(ts)}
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
                        store.board_posts.setdefault(day(ts), {})[f] = num(n.text().strip())
                    store.board(f, name=a.text().strip(), description=F.scrub(' '.join(' '.join(desc).split())), category=category, order=order)

    def list_page(self, page, url, q, store):
        root = F.parse(page)
        f = num(q.get('f'))
        off = offset_of(page)
        h2 = root.find('h2')
        if f and h2:
            store.board(f, name=h2.text().strip())
        for li in root.find_all('li', 'row'):
            sub = li.find('a', 'forumtitle')
            if sub:
                s = num(q_of(U.urljoin(self.base, sub.attrs.get('href', '')))[1].get('f'))
                if s:
                    store.board(s, name=sub.text().strip())
                continue
            a = li.find('a', 'topictitle')
            if not a:
                continue
            aq = q_of(U.urljoin(self.base, a.attrs.get('href', '')))[1]
            t = num(aq.get('t'))
            if not t:
                continue
            topic = store.topic(t)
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
                    store.mention(t, p)

    def topic_page(self, page, url, q, store):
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
        topic = store.topic(t)
        crumbs = root.find('li', 'icon-home')
        if crumbs:
            for a in crumbs.find_all('a'):
                where, cq = q_of(U.urljoin(self.base, a.attrs.get('href', '')))
                if where == '/viewforum.php' and num(cq.get('f')):
                    f = num(cq['f'])
                    store.board(f, name=a.text().strip())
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
                            a.pop('picture')
                            atts.append(a)
            store.post(t, pid, F.scrub(who), date, content, atts)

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
        picture = any(n.tag == 'img' and 'download/file.php' in n.attrs.get('src', '') for n in dl.walk())
        return {'id': ref, 'picture': picture, 'url': U.urljoin(self.base, 'download/file.php?id=%d' % ref), 'name': F.safe_name(name) if name else '', 'listed_size': size[1] if size else '', 'caption': F.scrub(cap)}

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
                    if a.pop('picture'):
                        a['inline'] = True
                        new.kids = [F.Node('br'), F.Node('img', {'src': f'download/file.php?id={a["id"]}&inline=1', 'alt': a['caption'] or a['name']}), F.Node('br')]
                node.kids[i] = new
            else:
                self.lift_inline(k, atts)

    def feed(self, page, q, store):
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
            topic = store.topic(t)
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
            store.post(t, pid, who[1] if who else 'Guest', date, node, atts, via='feed')
