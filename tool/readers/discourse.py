"""Discourse: topic pages (the data stored in the page, or the plain view served to crawlers) and /t/ID.json.

A post is numbered by its place in the topic (post_number), which all three forms share.
"""
import hashlib, html, json, re, urllib.parse as U

import forumlib as F
from readers.base import Platform, address, cut, num, parse_date, quoted, swap

FILES = r'/uploads/.+\.(?!(?:jpe?g|png|gif|webp)$)[A-Za-z0-9]{1,8}$'
SKIP = ('u', 'users', 'login', 'signup', 'search', 'g', 'groups', 'badges', 'about', 'faq', 'tos', 'privacy', 'admin', 'session', 'tag', 'tags', 'top', 'unread', 'new', 'letter_avatar', 'user_avatar')


def preloaded(page):
    """What a Discourse page carries for its own script: {name: value}."""
    m = re.search(r'data-preloaded="([^"]*)"', page)
    try:
        return {k: json.loads(v) for k, v in json.loads(html.unescape(m[1])).items() if isinstance(v, str)} if m else {}
    except (ValueError, AttributeError):
        return {}


def topic_data(page):
    """The topic as data, from a .json answer or from inside a page; None for the plain view."""
    if page.lstrip().startswith('{'):
        try:
            data = json.loads(page)
        except ValueError:
            return None
        return data if 'post_stream' in data else None
    return next((v for k, v in preloaded(page).items() if k.startswith('topic_') and 'post_stream' in v), None)


class Discourse(Platform):
    key, name = 'discourse', 'Discourse'
    probes = ('latest', 'categories')

    @classmethod
    def detect(cls, page):
        return bool(re.search(r'content="Discourse|id="data-preloaded"|data-discourse-|discourse-cdn', page))

    def classify(self, path, q):
        parts = [p for p in path.split('/') if p]
        if not parts or parts in (['latest'], ['categories']):
            return ('index', None) if not q else None
        if re.search(FILES, '/' + path):
            return 'attachment', int(hashlib.sha256(path.encode()).hexdigest()[:12], 16)
        if parts[-1].endswith('.rss'):
            return 'skip', None
        if parts[0] == 't':
            parts = [p.removesuffix('.json') for p in parts[1:]]
            if parts and not parts[0].isdigit():
                parts = parts[1:]     # the words of the title
            if not parts or not parts[0].isdigit():
                return None
            page = num(q.get('page')) or 0
            if len(parts) > 1 and parts[1].isdigit() and int(parts[1]) > 1:
                page = 1000000 + int(parts[1])    # the stretch of posts around one of them
            return 'topic', (int(parts[0]), page)
        if parts[0] == 'c':
            ids = [p.removesuffix('.json') for p in parts[1:]]
            last = ids[-1] if ids else ''
            return ('board', (int(last), num(q.get('page')) or 0)) if last.isdigit() else ('skip', None)
        if parts[0] in SKIP:
            return 'skip', None
        return None

    def post_of(self, url):
        m = re.search(r'/t/(?:[^/?#]*[^/?#\d][^/?#]*/)?\d+/(\d+)', url)
        return int(m[1]) if m else None

    def topic_of(self, url):
        c = self.kind_of(url)
        return c[1][0] if c and c[0] == 'topic' else None

    def topic_address(self, board, topic):
        return U.urljoin(self.base, f't/{topic}')

    def valid(self, kind, page):
        if kind == 'topic':
            return topic_data(page) is not None or 'crawler-post' in page
        if kind in ('board', 'index'):
            return 'topic-list' in page or 'category' in page
        return True

    def bodies(self, root):
        return [n for n in root.find_all('div', 'post') if n.attrs.get('itemprop') == 'articleBody' or n.attrs.get('itemprop') == 'text']

    def pictures(self, page):
        data = topic_data(page)
        bodies = [F.parse(p.get('cooked', '')) for p in data['post_stream']['posts']] if data else self.bodies(F.parse(page))
        return [i.attrs['src'] for b in bodies for i in b.find_all('img') if i.attrs.get('src') and 'emoji' not in i.cls() and 'avatar' not in i.cls()]

    def read(self, kind, page, doc, store):
        cats = (preloaded(page).get('site') or {}).get('categories', [])
        names = {c['id']: c.get('name') for c in cats}
        for c in cats:
            store.board(c['id'], name=c.get('name'), description=F.scrub(c.get('description_text') or ''),
                        category=names.get(c.get('parent_category_id')) or c.get('name'), order=(c.get('position') or 0) + 1)
        if kind == 'topic':
            data = topic_data(page)
            if data:
                self.from_data(data, doc, store)
            else:
                self.from_view(page, doc, store)

    def from_data(self, data, doc, store):
        t = data['id']
        topic = store.topic(t)
        topic['title'] = F.scrub(data.get('title') or '') or topic['title']
        topic['board'] = data.get('category_id') or topic['board']
        topic['date'] = parse_date(data.get('created_at')) or topic['date']
        topic['expected'] = max(topic['expected'], data.get('posts_count') or 0)
        for p in data['post_stream']['posts']:
            if p.get('post_type', 1) != 1 or p.get('hidden') or p.get('deleted_at') or p.get('user_deleted'):
                continue
            self.add(doc, store, t, p['post_number'], p.get('username'), parse_date(p.get('created_at')), F.parse(p.get('cooked', '')))

    def from_view(self, page, doc, store):
        root = F.parse(page)
        c = self.kind_of(doc.url)
        posts = root.find_all('div', 'crawler-post')
        if not c or not posts:
            return
        t = c[1][0]
        topic = store.topic(t)
        title = root.find('h1')
        if title:
            a = title.find('a')
            topic['title'] = F.scrub(' '.join((a or title).text().split())) or topic['title']
        crumbs = [n for n in root.walk() if n.attrs.get('itemprop') == 'itemListElement']
        for n in crumbs:    # category, then subcategory
            a = n.find('a')
            m = a and re.search(r'/c/(?:[^?#]*/)?(\d+)', a.attrs.get('href', ''))
            if m:
                topic['board'] = int(m[1])
                store.board(int(m[1]), name=' '.join(a.text().split()))
        for n in posts:
            who = next((s for s in n.find_all('span') if s.attrs.get('itemprop') == 'name'), None)
            when = next((s for s in n.find_all('time') if s.attrs.get('datetime')), None)
            pos = next((s for s in n.find_all('span') if s.attrs.get('itemprop') == 'position'), None)
            body = next(iter(self.bodies(n)), None)
            number = num(pos.text().strip().lstrip('#')) if pos else None
            if number and body is not None:
                self.add(doc, store, t, number, who.text().strip() if who else None, parse_date(when.attrs['datetime']) if when else None, body)

    def add(self, doc, store, t, number, author, date, body):
        atts = []
        for a in body.find_all('a'):
            url = address(doc.url, a.attrs.get('href'))
            c = self.kind_of(url) if 'attachment' in a.cls() else None
            if c and c[0] == 'attachment':
                atts.append({'id': c[1], 'url': url, 'name': F.safe_name(' '.join(a.text().split())), 'listed_size': '', 'caption': ''})
        cut(body, lambda k: k.tag == 'div' and ('meta' in k.cls() or 'title' in k.cls()) or k.tag == 'img' and 'avatar' in k.cls())

        def make(k):
            if k.tag == 'aside' and 'quote' in k.cls():
                inner = k.find('blockquote')
                return quoted(k.attrs.get('data-username'), inner.kids if inner else [])
            if k.tag == 'img' and 'emoji' in k.cls():
                return k.attrs.get('alt', '')
            return None
        store.post(t, number, author, date, swap(body, make), atts)
