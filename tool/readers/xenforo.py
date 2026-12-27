"""XenForo 1.x: the forum list, forum pages and thread pages.

XenForo 2 uses the address rules here and its own markup in xenforo2.py.
Addresses are either index.php?threads/name.12/page-2 or threads/name.12/page-2.
"""
import re, urllib.parse as U

import forumlib as F
from readers.base import Platform, address, cut, from_stamp, num, parse_date, quoted, swap

SKIP = ('members', 'login', 'register', 'search', 'account', 'help', 'misc', 'online', 'find-new', 'conversations', 'proxy.php', 'recent-activity', 'goto', 'styles', 'js', 'tags')


def day(ts):
    return f'{ts[:4]}-{ts[4:6]}-{ts[6:8]}'


def words(node):
    return ' '.join(node.text().split())


def number(text):
    m = re.search(r'[\d,]+', text or '')
    return int(m[0].replace(',', '')) if m and m[0].strip(',') else None


def when(node):
    """XenForo writes a date as data-time (seconds) or as words."""
    d = next((n for n in node.walk() if 'DateTime' in n.cls()), None)
    if d is None:
        return None
    if d.attrs.get('data-time'):
        return from_stamp(d.attrs['data-time'])
    return parse_date(d.attrs.get('title') or d.text())


class XenForo(Platform):
    key, name = 'xenforo', 'XenForo 1'
    probes = ('index.php',)

    @classmethod
    def detect(cls, page):
        if re.search(r'id="XF"|data-template="(?:forum_list|forum_view|thread_view)"', page):
            return False
        return 'id="XenForo"' in page or bool(re.search(r'XenForo\.|data-app="public"|xenforo', page))

    def classify(self, path, q):
        first = next(iter(q), '')
        route = (first if path in ('', 'index.php') and ('/' in first or first.endswith('.php')) else path).lstrip('/')
        parts = [p for p in route.split('/') if p]
        if not parts:
            return ('index', None) if not q else None
        head = parts[0]
        ident = re.search(r'(?:^|\.)(\d+)$', parts[1]) if len(parts) > 1 else None
        page = next((int(p[5:]) for p in parts[2:] if re.fullmatch(r'page-\d+', p)), 1)
        if head == 'threads' and ident:
            return 'topic', (int(ident[1]), page)
        if head in ('forums', 'categories') and ident:
            if len(parts) > 2 and parts[2].endswith('.rss'):
                return 'skip', None
            return 'board', (int(ident[1]), page)
        if head == 'attachments' and ident:
            return 'attachment', int(ident[1])
        if head == 'posts' and len(parts) > 1 and num(parts[1]):
            return 'post', num(parts[1])
        if head in SKIP:
            return 'skip', None
        return None

    def post_of(self, url):
        m = re.search(r'#post-(\d+)|posts/(\d+)', url)
        return int(m[1] or m[2]) if m else None

    def topic_of(self, url):
        c = self.kind_of(url)
        return c[1][0] if c and c[0] == 'topic' else None

    def topic_address(self, board, topic):
        return U.urljoin(self.base, f'index.php?threads/{topic}/')

    def valid(self, kind, page):
        if kind in ('topic', 'post'):
            return 'messageText' in page
        if kind == 'board':
            return 'discussionList' in page or 'nodeList' in page
        if kind == 'index':
            return 'nodeList' in page
        return True

    def bodies(self, root):
        return [n for n in root.find_all('blockquote') if 'messageText' in n.cls()]

    def read(self, kind, page, doc, store):
        root = F.parse(page)
        base = root.find('base')     # relative addresses count from here
        home = base.attrs.get('href') if base else ''
        here = lambda href: address(home if home.startswith('http') else self.base, href)
        if kind == 'index':
            self.nodes(root, here, doc, store)
            text = words(root)
            t, p = re.search(r'Discussions: ([\d,]+)', text), re.search(r'Messages: ([\d,]+) Members', text)
            if t and p:
                store.stats = {'topics': number(t[1]), 'posts': number(p[1]), 'as_of': day(doc.ts)}
        elif kind == 'board':
            self.list_page(root, here, doc, store)
        elif kind == 'topic':
            self.topic_page(root, here, doc, store)

    def nodes(self, root, here, doc, store):
        def visit(node, category):
            for li in (k for k in node.kids if not isinstance(k, str)):
                if li.tag != 'li' or 'node' not in li.cls():
                    visit(li, category)
                    continue
                title = li.find('h3', 'nodeTitle')
                a = title.find('a') if title else None
                if 'category' in li.cls():
                    visit(li, words(a) if a else category)
                    continue
                c = a and self.kind_of(here(a.attrs.get('href')))
                if c and c[0] == 'board':
                    desc = next((n for n in li.find_all('blockquote') if 'nodeDescription' in n.cls()), None)
                    store.board(c[1][0], name=words(a), category=category, description=F.scrub(words(desc)) if desc else '',
                                order=len(store.boards) + 1)
                    stats = li.find('div', 'nodeStats')
                    for dl in stats.find_all('dl') if stats else []:
                        if 'Messages' in words(dl) and number(words(dl)):
                            store.board_posts.setdefault(day(doc.ts), {})[c[1][0]] = number(words(dl))
                visit(li, category)
        visit(root, '')

    def list_page(self, root, here, doc, store):
        c = self.kind_of(doc.url)
        f = c[1][0] if c else None
        self.nodes(root, here, doc, store)
        head = root.find('div', 'titleBar')
        title = head.find('h1') if head else None
        if f and title:
            store.board(f, name=words(title))
        for li in root.find_all('li', 'discussionListItem'):
            m = re.fullmatch(r'thread-(\d+)', li.attrs.get('id', ''))
            h = li.find('h3', 'title')
            if not m or not h:
                continue
            t = int(m[1])
            topic = store.topic(t)
            topic['board'] = topic['board'] or f
            links = [a for a in h.find_all('a') if 'prefixLink' not in a.cls()]
            if links:
                topic['title'] = topic['title'] or F.scrub(words(links[-1]))
            topic['author'] = F.scrub(li.attrs.get('data-author', '')) or topic['author']
            started = li.find('div', 'posterDate')
            topic['date'] = topic['date'] or (when(started) if started else None)
            stats = li.find('dl', 'major')
            count = stats and stats.find('dd')
            if count and number(count.text()) is not None:
                topic['expected'] = max(topic['expected'], number(count.text()) + 1)

    def topic_page(self, root, here, doc, store):
        c = self.kind_of(doc.url)
        posts = [n for n in root.find_all('li', 'message') if re.fullmatch(r'post-\d+', n.attrs.get('id', ''))]
        if not c or not posts:
            return
        t = c[1][0]
        topic = store.topic(t)
        head = root.find('div', 'titleBar')
        title = head.find('h1') if head else None
        if title:
            cut(title, lambda k: 'prefix' in k.cls())
            topic['title'] = F.scrub(words(title))
        crumbs = root.find('span', 'crumbs')
        trail = []
        for a in crumbs.find_all('a') if crumbs else []:
            k = self.kind_of(here(a.attrs.get('href')))
            if k and k[0] == 'board':
                trail.append((k[1][0], words(a)))
        if trail:
            topic['board'] = trail[-1][0]
            store.board(trail[-1][0], name=trail[-1][1], category=trail[0][1] if len(trail) > 1 else '')
        for li in posts:
            pid = int(li.attrs['id'][5:])
            body = next(iter(self.bodies(li)), None)
            if body is None:
                continue
            meta = li.find('div', 'messageDetails') or li.find('div', 'messageMeta') or li
            atts, seen = [], set()
            box = li.find('div', 'attachedFiles')
            for a in (box.find_all('a') if box else []) + body.find_all('a'):
                url = here(a.attrs.get('href'))
                k = self.kind_of(url)
                if k and k[0] == 'attachment' and k[1] not in seen:
                    seen.add(k[1])
                    img = a.find('img')
                    item = next((n for n in (box.find_all('li', 'attachment') if box else []) if any(x.attrs.get('href') == a.attrs.get('href') for x in n.find_all('a'))), None)
                    name = item.attrs.get('title', '') if item else (img.attrs.get('alt', '') if img else words(a))
                    atts.append({'id': k[1], 'url': url, 'name': F.safe_name(name) if name else '', 'listed_size': '', 'caption': ''})
            store.post(t, pid, F.scrub(li.attrs.get('data-author', '')), when(meta), self.tidy(body, here), atts)

    def tidy(self, body, here):
        body.tag = 'div'     # XenForo sets each post in a blockquote of its own
        cut(body, lambda k: 'messageTextEndMarker' in k.cls() or 'attribution' in k.cls() or 'quoteExpand' in k.cls())

        def make(k):
            if k.tag == 'div' and 'bbCodeQuote' in k.cls():
                inner = k.find('div', 'quote') or k.find('blockquote')
                return quoted(k.attrs.get('data-author'), inner.kids if inner else [])
            if k.tag == 'img' and any(c.startswith('mceSmilie') for c in k.cls()):
                return re.split(r'\s{2,}', k.attrs.get('title') or k.attrs.get('alt', ''))[-1]
            if k.tag == 'a':     # a small picture that opens the full one: show the full one
                img = k.find('img')
                c = img and self.kind_of(here(k.attrs.get('href')))
                if c and c[0] == 'attachment':
                    return F.Node('img', {'src': here(k.attrs.get('href')), 'alt': img.attrs.get('alt', '')})
            return None
        return swap(body, make)
