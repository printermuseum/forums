"""Invision Power Board 3.x (the default "IP.Board" skin): board index, forum lists and topic pages.

For Invision Community 4 see invision4.py.
"""
import copy, re, urllib.parse as U

import forumlib as F
from readers.base import Platform, address, cut, num, parse_date, quoted, swap

SKIP = ('user', 'calendar', 'gallery', 'blog', 'tags', 'login', 'register', 'search', 'members', 'messenger', 'discover', 'profile')


def day(ts):
    return f'{ts[:4]}-{ts[4:6]}-{ts[6:8]}'


def guest(name):
    """IP.Board writes a writer without an account as Guest_Name_*."""
    m = re.fullmatch(r'Guest_(.+)_\*', name or '')
    return m[1] if m else name


class Invision(Platform):
    key, name = 'invision', 'Invision Power Board 3'
    probes = ('index.php',)

    @classmethod
    def detect(cls, page):
        return bool(re.search(r'ipb\.(global|vars)|Community Forum Software by IP\.Board|id=.ipbwrapper', page))

    def classify(self, path, q):
        # addresses look like index.php?/topic/12-name/page-2 (or /topic/... with friendly URLs)
        first = next(iter(q), '')
        route = first if first.startswith('/') else '/' + path.removeprefix('index.php').lstrip('/')
        route, _, extra = route.partition('?')
        if extra:
            q = {**q, extra: q[first]}
        m = re.match(r'/(topic|forum)/(\d+)-[^/]*(?:/page-(\d+))?/?$', route) or re.match(r'/(topic|forum)/(\d+)-[^/]*(?:/page__st__(\d+))?', route)
        st = num(q.get('st')) or 0
        if m:
            page = num(m[3]) or st
            if m[1] == 'forum':
                return 'board', (int(m[2]), (page, q.get('sort_key', '')))
            pid = num(q.get('findpost') or q.get('pid'))
            if pid:
                return 'topic', (int(m[2]), 1000000 + pid)
            if 'forcePrint' in q:
                return 'print', (int(m[2]), page)
            return 'topic', (int(m[2]), page)
        if route.strip('/').split('/')[0] in SKIP:
            return 'skip', None
        if q.get('app') == 'core' and q.get('module') == 'attach' and num(q.get('attach_id')):
            return 'attachment', num(q['attach_id'])
        if q.get('showtopic') and num(q['showtopic']):
            return 'topic', (num(q['showtopic']), st)
        if q.get('showforum') and num(q['showforum']):
            return 'board', (num(q['showforum']), (st, ''))
        if path in ('', 'index.php') and not q:
            return 'index', None
        if 'app' in q or 'act' in q:
            return 'skip', None
        return None

    def post_of(self, url):
        m = re.search(r'findpost(?:__p__|=)(\d+)', url) or re.search(r'#entry(\d+)', url)
        return int(m[1]) if m else super().post_of(url)

    def topic_of(self, url):
        c = self.kind_of(url)
        return c[1][0] if c and c[0] == 'topic' else None

    def topic_address(self, board, topic):
        return U.urljoin(self.base, f'index.php?/topic/{topic}-/')

    def valid(self, kind, page):
        if kind in ('topic', 'post'):
            return 'post_block' in page
        if kind == 'board':
            return 'topic_list' in page or 'col_c_forum' in page
        if kind == 'index':
            return 'col_c_forum' in page
        return True

    def bodies(self, root):
        return [n for n in root.find_all('div', 'post') if 'entry-content' in n.cls()]

    def read(self, kind, page, doc, store):
        root = F.parse(page)
        if kind == 'index':
            self.index_page(root, page, doc, store)
        elif kind == 'board':
            self.list_page(root, doc, store)
        elif kind in ('topic', 'post'):
            self.topic_page(root, doc, store)

    def forum_of(self, page_url, a):
        c = self.kind_of(address(page_url, a.attrs.get('href')))
        return c[1][0] if c and c[0] == 'board' else None

    def forum_rows(self, table, doc, store, category):
        for tr in table.find_all('tr'):
            cell = tr.find('td', 'col_c_forum')
            h4 = cell.find('h4') if cell else None
            a = h4.find('a') if h4 else None
            f = a and self.forum_of(doc.url, a)
            if not f:
                continue
            desc = cell.find('p', '__forum_desc')
            kw = {'name': a.text().strip(), 'description': F.scrub(' '.join(desc.text().split())) if desc else ''}
            if category:
                kw.update(category=category, order=len(store.boards) + 1)
            store.board(f, **kw)
            total = 0
            for li in tr.find_all('li'):
                said = ' '.join(li.text().split())     # "4,178 replies" (or the other way round in some skins)
                m = re.search(r'([\d,]+) replies|replies ([\d,]+)', said)
                t = re.search(r'([\d,]+) topics|topics ([\d,]+)', said)
                if m or t:
                    found = m or t
                    total += int((found[1] or found[2]).replace(',', ''))
            if total:
                store.board_posts.setdefault(day(doc.ts), {})[f] = total

    def index_page(self, root, page, doc, store):
        for block in root.find_all('div', 'category_block'):
            head = block.find(None, 'maintitle')
            a = next((a for a in head.find_all('a') if 'toggle' not in a.cls()), None) if head else None
            self.forum_rows(block, doc, store, a.text().strip() if a else '')
        text = ' '.join(root.text().split())
        posts = re.search(r'([\d,]+) Total Posts|Total Posts ([\d,]+)', text)
        if posts:
            n = int((posts[1] or posts[2]).replace(',', ''))
            cells = (' '.join(c.text().split()) for c in root.find_all('td', 'col_c_stats'))
            topics = sum(int(m[1].replace(',', '')) for c in cells for m in [re.search(r'([\d,]+) topics', c)] if m)
            if topics:
                store.stats = {'posts': n, 'topics': topics, 'as_of': day(doc.ts)}

    def list_page(self, root, doc, store):
        c = self.kind_of(doc.url)
        f = c[1][0] if c else None
        title = root.find('h1', 'ipsType_pagetitle')
        if f and title:
            store.board(f, name=title.text().strip())
        for table in root.find_all('table', 'ipb_table'):
            if 'topic_list' not in table.cls():
                self.forum_rows(table, doc, store, '')
        for tr in root.find_all('tr', '__topic'):
            t = num(tr.attrs.get('data-tid'))
            a = tr.find('a', 'topic_title')
            if not t or not a:
                continue
            topic = store.topic(t)
            topic['board'] = topic['board'] or f
            label = next((s for s in a.find_all('span') if s.attrs.get('itemprop') == 'name'), a)
            topic['title'] = topic['title'] or F.scrub(' '.join(label.text().split()))
            by = tr.find('span', 'desc')
            if by:
                who = next((s for s in by.find_all('span')[1:] if s.attrs.get('itemprop') != 'dateCreated' and s.text().strip()), None)
                when = next((s for s in by.find_all('span') if s.attrs.get('itemprop') == 'dateCreated'), None)
                if who:
                    topic['author'] = F.scrub(who.text().strip())
                elif when:
                    # The Ultimaker skin writes the name as text before the date.
                    byline = ' '.join(by.text().split()).removesuffix(when.text().strip())
                    topic['author'] = F.scrub(byline.removeprefix('Started by ').rstrip(', '))
                topic['author'] = guest(topic['author'])
                if when:
                    topic['date'] = topic['date'] or parse_date(when.text(), day_first=True)
            m = re.search(r'([\d,]+)\s+repl', tr.text())
            if m:
                topic['expected'] = max(topic['expected'], int(m[1].replace(',', '')) + 1)

    def topic_page(self, root, doc, store):
        c = self.kind_of(doc.url)
        t = c[1][0] if c and c[0] == 'topic' else None
        blocks = [n for n in root.find_all('div', 'post_block') if re.fullmatch(r'post_id_\d+', n.attrs.get('id', ''))]
        if not t or not blocks:
            return
        topic = store.topic(t)
        title = root.find('h1', 'ipsType_pagetitle')
        if title:
            topic['title'] = F.scrub(' '.join(title.text().split()))
        crumbs = root.find('ol', 'breadcrumb')
        trail = [(self.forum_of(doc.url, a), a.text().strip()) for a in (crumbs.find_all('a') if crumbs else [])]
        trail = [x for x in trail if x[0]]
        if trail:
            f, name = trail[-1]
            topic['board'] = f
            store.board(f, name=name, category=trail[0][1] if len(trail) > 1 else '')
        for heading in root.find_all('div', 'maintitle'):
            m = re.search(r'([\d,]+) repl(?:y|ies) to this topic', heading.text())
            if m:
                topic['expected'] = max(topic['expected'], int(m[1].replace(',', '')) + 1)
        for n in blocks:
            pid = int(n.attrs['id'].rsplit('_', 1)[1])
            author = next((s for s in n.find_all('span', 'author') if 'vcard' in s.cls()), None)
            name = author.find('span') if author else None
            body = next((d for d in n.find_all('div', 'post') if 'entry-content' in d.cls()), None)
            if body is None:
                continue
            when = n.find('abbr', 'published')
            atts, seen = [], set()
            cut(n, lambda k: 'signature' in k.cls())
            for a in n.find_all('a'):
                url = address(doc.url, a.attrs.get('href'))
                m = re.search(r'[?&]attach_id=(\d+)', url)
                if m and m[1] not in seen:
                    seen.add(m[1])
                    label = ' '.join(a.text().split())
                    atts.append({'id': int(m[1]), 'url': url, 'name': F.safe_name(label) if label else '', 'listed_size': '', 'caption': ''})
            body = self.tidy(copy.deepcopy(body))
            store.post(t, pid, guest(F.scrub((name or author).text().strip())) if author else 'Guest', parse_date(when.attrs.get('title')) if when else None, body, atts)

    def tidy(self, body):
        cut(body, lambda k: 'signature' in k.cls() or 'edit' in k.cls() and k.tag == 'p' or 'ipsLikeBar' in k.cls())

        def make(k):
            if k.tag == 'blockquote' and 'ipsBlockquote' in k.cls():
                return quoted(guest(k.attrs.get('data-author')), k.kids)
            if k.tag == 'p' and 'citation' in k.cls():      # "name, on <date>, said:"
                return ''
            if k.tag == 'img' and ('bbc_emoticon' in k.cls() or '/emoticons/' in k.attrs.get('src', '')):
                return k.attrs.get('alt', '')
            return None
        return swap(body, make)
