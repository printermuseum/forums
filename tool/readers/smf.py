"""SMF (Simple Machines Forum) 2.x, the default theme and themes built on it.

Addresses carry ';' between parameters: index.php?topic=25.msg4893, index.php?action=dlattach;topic=25.0;attach=7.
"""
import datetime as dt, re, urllib.parse as U

import forumlib as F
from readers.base import Platform, address, cut, num, parse_date, quoted, split, swap


def day(ts):
    return f'{ts[:4]}-{ts[4:6]}-{ts[6:8]}'


def params(q):
    """The query as SMF reads it: split at ';' as well as '&'."""
    out = {}
    for k, v in q.items():
        for part in f'{k}={v}'.split(';'):
            name, _, value = part.partition('=')
            if name and name.lower() not in ('phpsessid', 'sid'):
                out[name] = value
    return out


def number(text):
    return int(text.replace(',', ''))


class SMF(Platform):
    key, name = 'smf', 'SMF 2'
    probes = ('index.php',)

    @classmethod
    def detect(cls, page):
        return bool(re.search(r'Powered by SMF|simplemachines\.org|smf_images_url|var smf_', page))

    def classify(self, path, q):
        q = params(q)
        action = q.get('action')
        if path not in ('', 'index.php'):
            return None
        if action == 'dlattach':
            a = num(q.get('attach'))
            return ('skip', None) if not a or q.get('type') == 'avatar' else ('attachment', a)
        t = re.match(r'(\d+)\.(msg)?(\d+)', q.get('topic', ''))
        if action == 'printpage' and num(q.get('topic')):
            return 'print', (num(q['topic']), 0)
        if action == '.xml':
            return 'skip', None
        if action:
            return 'skip', None
        if 'prev_next' in q:     # "the next topic" shows another topic than its address names
            return 'skip', None
        if t:
            return 'topic', (int(t[1]), int(t[3]) + (1000000 if t[2] else 0))
        b = re.match(r'(\d+)\.(\d+)', q.get('board', ''))
        if b:
            return 'board', (int(b[1]), int(b[2]))
        return ('index', None) if not q else None

    def same_page(self, url):
        path, q = split(url)
        path = re.sub(r'^/forum(?=/)', '', path) or '/'
        return path, tuple(sorted(params(q).items()))

    def post_of(self, url):
        m = re.search(r'(?:[?&;]topic=\d+\.msg|#msg)(\d+)', url)
        return int(m[1]) if m else None

    def topic_of(self, url):
        m = re.search(r'[?&;]topic=(\d+)', url)
        return int(m[1]) if m else None

    def is_thumbnail(self, url):
        return bool(re.search(r';image\b|thumb', url))

    def topic_address(self, board, topic):
        return U.urljoin(self.base, f'index.php?topic={topic}.0')

    def valid(self, kind, page):
        if kind in ('topic', 'post'):
            return 'post_wrapper' in page
        if kind == 'board':
            return 'table_grid' in page or 'table_list' in page
        if kind == 'index':
            return 'boardindex' in page
        return True

    def bodies(self, root):
        return [n for n in root.find_all('div', 'inner') if re.fullmatch(r'msg_\d+', n.attrs.get('id', ''))]

    def read(self, kind, page, doc, store):
        root = F.parse(page)
        if kind == 'index':
            self.board_rows(root, doc, store)
            m = re.search(r'([\d,]+) Posts in ([\d,]+) Topics', ' '.join(root.text().split()))
            if m:
                store.stats = {'posts': number(m[1]), 'topics': number(m[2]), 'as_of': day(doc.ts)}
        elif kind == 'board':
            self.list_page(root, doc, store)
        elif kind in ('topic', 'post'):
            self.topic_page(root, doc, store)

    def links_in(self, node, doc):
        for a in node.find_all('a'):
            url = address(doc.url, a.attrs.get('href'))
            yield a, url, self.kind_of(url)

    def board_rows(self, root, doc, store):
        category = ''
        for block in root.walk():
            if block.tag == 'h3' and 'catbg' in block.cls() and block.text().strip():
                category = ' '.join(block.text().split())
            if block.tag != 'tr' or not re.fullmatch(r'board_\d+', block.attrs.get('id', '')):
                continue
            f = int(block.attrs['id'][6:])
            a = block.find('a', 'subject')
            if not a:
                continue
            info = block.find('td', 'info')
            desc = info.find('p') if info else None
            store.board(f, name=' '.join(a.text().split()), description=F.scrub(' '.join(desc.text().split())) if desc else '',
                        category=category, order=len(store.boards) + 1)
            stats = block.find('td', 'stats')
            m = stats and re.search(r'([\d,]+)\s+Posts', stats.text())
            if m:
                store.board_posts.setdefault(day(doc.ts), {})[f] = number(m[1])

    def trail(self, root, doc, store):
        """(board, topic title) from the breadcrumb: the links above the posts."""
        board, category, title, topic = None, '', None, None
        for a, url, c in self.links_in(root, doc):
            text = ' '.join(a.text().split())
            if re.search(r'#c\d+$', url):
                category = text
            elif c and c[0] == 'board' and c[1][1] == 0 and text:
                board = c[1][0]
                store.board(board, name=text, category=category)
                if category:
                    title = None
            elif c and c[0] == 'topic' and board and text:
                title, topic = text, c[1][0]
                break
        return board, title, topic

    def list_page(self, root, doc, store):
        c = self.kind_of(doc.url)
        f = c[1][0] if c else None
        self.board_rows(root, doc, store)
        for a, url, k in self.links_in(root, doc):     # the breadcrumb names this board
            if k and k[0] == 'board' and k[1] == (f, 0) and a.text().strip():
                store.board(f, name=' '.join(a.text().split()))
                break
        for tr in root.find_all('tr'):
            cell = tr.find('td', 'subject')
            span = cell and next((s for s in cell.find_all('span') if s.attrs.get('id', '').startswith('msg_')), None)
            link = span and span.find('a')
            t = link and self.topic_of(address(doc.url, link.attrs.get('href')))
            if not t:
                continue
            topic = store.topic(t)
            topic['board'] = topic['board'] or f
            topic['title'] = topic['title'] or F.scrub(' '.join(link.text().split()))
            m = re.search(r'Started by\s+(.+?)(?:\s*Pages:|$)', ' '.join(cell.find('p').text().split())) if cell.find('p') else None
            if m:
                topic['author'] = F.scrub(m[1].strip('« '))
            stats = tr.find('td', 'stats')
            m = stats and re.search(r'([\d,]+)\s+Repl', stats.text())
            if m:
                topic['expected'] = max(topic['expected'], number(m[1]) + 1)
            store.mention(t, int(span.attrs['id'][4:]))

    def topic_page(self, root, doc, store):
        wraps = root.find_all('div', 'post_wrapper')
        t = self.topic_of(doc.url)
        if not t or not wraps:
            return
        board, title, named = self.trail(root, doc, store)
        t = named or t     # the page itself knows which topic it shows
        topic = store.topic(t)
        topic['board'] = board or topic['board']
        if title:
            topic['title'] = F.scrub(title)
        for w in wraps:
            body = next(iter(self.bodies(w)), None)
            if body is None:
                continue
            pid = int(body.attrs['id'][4:])
            poster = w.find('div', 'poster')
            who = poster.find('h4') if poster else None
            key = w.find('div', 'keyinfo')
            line = key.find('div', 'smalltext') if key else None
            saved = parse_date(f'{day(doc.ts)}T00:00:00')
            when = None
            if line:
                when = parse_date(line.text(), now=dt.datetime.fromisoformat(saved))
            atts, seen = [], set()
            for a, url, c in self.links_in(w, doc):
                if c and c[0] == 'attachment' and c[1] not in seen:
                    seen.add(c[1])
                    label = ' '.join(a.text().split())
                    atts.append({'id': c[1], 'url': url.replace(';image', ''), 'name': F.safe_name(label) if label else '', 'listed_size': '', 'caption': ''})
            store.post(t, pid, F.scrub(' '.join(who.text().split())) if who else 'Guest', when, self.tidy(body), atts)

    def tidy(self, body):
        # <div class="quoteheader">Quote from: NAME on DATE</div><blockquote>..</blockquote><div class="quotefooter">
        def walk(node):
            author, out = None, []
            for k in node.kids:
                if not isinstance(k, str):
                    if 'quoteheader' in k.cls() or 'codeheader' in k.cls():
                        m = re.search(r'Quote from:\s*(.+?)\s+on\s', ' '.join(k.text().split()) + ' ')
                        author = m[1] if m else ''
                        continue
                    if 'quotefooter' in k.cls():
                        continue
                    walk(k)
                    if k.tag == 'blockquote':
                        k, author = quoted(author, k.kids), None
                out.append(k)
            node.kids = out
        walk(body)
        return swap(body, lambda k: k.attrs.get('alt', '') if k.tag == 'img' and 'smiley' in k.cls() else None)
