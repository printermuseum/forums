"""XenForo 2 public forum lists, boards and discussions."""
import re, zlib

import forumlib as F
from readers.base import address, cut, drop_unnumbered, from_stamp, num, parse_date, quoted, swap
from readers.xenforo import XenForo, day, words


def counts(box):
    """Small screens and large boards use rounded numbers such as 17.8K."""
    result = {}
    for pair in box.find_all('dl') if box else []:
        label, value = pair.find('dt'), pair.find('dd')
        if label and value:
            m = re.fullmatch(r'([\d,]+(?:\.\d+)?)([KM]?)', words(value))
            if m:
                result[words(label)] = round(float(m[1].replace(',', '')) * {'': 1, 'K': 1000, 'M': 1000000}[m[2]])
    return result


class XenForo2(XenForo):
    key, name = 'xenforo2', 'XenForo 2'

    def __init__(self, cfg=None):
        super().__init__(cfg)
        self.nodes_by_name = {}

    @classmethod
    def detect(cls, page):
        return bool(re.search(r'id="XF"|data-template="(?:forum_list|forum_view|thread_view)"', page))

    def classify(self, path, q):
        route = next(iter(q), '') if path in ('index.php', '') else path
        if route.rstrip('/') == 'forums':
            return 'index', None
        m = re.search(r'(?:^posts/|^goto/post\?id=|/post-)(\d+)/?$', route)
        if m:
            return 'post', int(m[1])
        if path.rstrip('/') == 'goto/post' and q.get('id', '').isdigit():
            return 'post', int(q['id'])
        k = super().classify(path, q)
        if k:
            return k
        # Named routes omit the node id. Group captures until the HTML identifies it.
        m = re.fullmatch(r'forums/([\w-]+)(?:/page-(\d+))?/?', route)
        if m:
            key = -1 - zlib.crc32(m[1].encode())
            return 'board', (self.nodes_by_name.get(key, key), int(m[2] or 1))

    def prepare(self, store):
        for topic in store.topics.values():
            topic['board'] = self.nodes_by_name.get(topic['board'], topic['board'])
        for key, f in self.nodes_by_name.items():
            board = store.boards.pop(key, None)
            if board:
                store.board(f, name=board['name'], category=board['category'])
        drop_unnumbered(store)

    def post_of(self, url):
        m = re.search(r'/post-(\d+)|goto/post\?id=(\d+)', url)
        return int(m[1] or m[2]) if m else super().post_of(url)

    def topic_of(self, url):
        m = re.search(r'(?:[/?])threads/(?:[^/]+\.)?(\d+)(?:/|$|#)', url)
        return int(m[1]) if m else None

    def valid(self, kind, page):
        if kind == 'index':
            return 'node--forum' in page
        if kind == 'board':
            return 'structItem--thread' in page or 'node--forum' in page
        return 'message-body' in page

    def nodes(self, root, here, doc, store):
        category = ''
        for node in root.walk():
            if 'block-header' in node.cls():
                category = F.scrub(words(node))
            if node.attrs.get('data-widget-definition') == 'forum_statistics':
                totals = counts(node)
                if 'Threads' in totals and 'Messages' in totals:
                    store.stats = dict(topics=totals['Threads'], posts=totals['Messages'], as_of=day(doc.ts))
            if 'node--forum' not in node.cls():
                continue
            m = re.search(r'\bnode--id(\d+)', node.attrs['class'])
            title = node.find(None, 'node-title')
            if not m or not title:
                continue
            f = int(m[1])
            a = title.find('a')
            k = a and self.kind_of(here(a.attrs.get('href')))
            if k and k[0] == 'board' and k[1][0] < 0:
                self.nodes_by_name[k[1][0]] = f
            desc = node.find(None, 'node-description')
            store.board(f, name=F.scrub(words(title)), category=category, order=len(store.boards) + 1,
                        description=F.scrub(words(desc)) if desc else '')
            stats = counts(node.find(None, 'node-stats'))
            if 'Messages' in stats:
                store.board_posts.setdefault(day(doc.ts), {})[f] = stats['Messages']

    def bodies(self, root):
        def preview(n):
            if 'bbCodeBlock--unfurl' in n.cls():
                title = n.find(None, 'js-unfurl-title')
                return (title and title.find('a')) or n.find('a') or n.attrs.get('data-url', '')
            if n.tag == 'img' and n.attrs.get('data-src'):
                n.attrs['src'] = n.attrs['data-src']
        return [swap(n.find('div', 'bbWrapper') or n, preview) for n in root.find_all(None, 'message-body')]

    def read(self, kind, page, doc, store):
        root = F.parse(page)
        html = root.find('html') or root
        base = root.find('base')
        home = address(doc.url, base.attrs.get('href')) if base else self.base
        here = lambda href: address(home, href)
        title = root.find('h1', 'p-title-value')
        if title:
            cut(title, lambda n: 'label' in n.cls() or 'labelLink' in n.cls())
        name = F.scrub(words(title)) if title else ''
        node = re.fullmatch(r'node-(\d+)', html.attrs.get('data-container-key', ''))
        f = int(node[1]) if node else None
        if kind in ('index', 'board'):
            self.nodes(root, here, doc, store)
            if kind == 'board':
                k = self.kind_of(doc.url)
                if k and k[0] == 'board':
                    key = k[1][0]
                    if key < 0 and f:
                        self.nodes_by_name[key] = f
                    f = f or key
                if f:
                    store.board(f, name=name)
                self.threads(root, here, store, f)
            return
        thread = re.fullmatch(r'thread-(\d+)', html.attrs.get('data-content-key', ''))
        t = int(thread[1]) if thread else self.topic_of(doc.url)
        posts = root.find_all('article', 'message--post')
        if not t or not posts:
            return
        topic = store.topic(t)
        topic['title'] = name or topic['title']
        trail = root.find(None, 'p-breadcrumbs')
        for a in trail.find_all('a') if trail else []:
            k = self.kind_of(here(a.attrs.get('href')))
            if k and k[0] == 'board':
                f = int(node[1]) if node else k[1][0]
                if node and k[1][0] < 0:
                    self.nodes_by_name[k[1][0]] = f
                store.board(f, name=F.scrub(words(a)))
        topic['board'] = f or topic['board']
        m = re.search(r'ReplyAction"\s*,\s*"userInteractionCount"\s*:\s*(\d+)', page)
        if m:
            topic['expected'] = max(topic['expected'], 1 + int(m[1]))
        for post in posts:
            pid = re.fullmatch(r'(?:js-)?post-(\d+)', post.attrs.get('data-content') or post.attrs.get('id', ''))
            body = next(iter(self.bodies(post)), None)
            if not pid or not body:
                continue
            # "#21" beside a post: the topic has at least that many, also when no total is written.
            side = post.find(None, 'message-attribution-opposite')
            for a in side.find_all('a') if side else []:
                if words(a).startswith('#'):
                    topic['expected'] = max(topic['expected'], num(words(a)[1:].replace(',', '')) or 0)
            when = timestamp(post.find(None, 'message-attribution') or post)
            atts = self.attachments(body, post.find(None, 'message-attachments'), here)
            store.post(t, int(pid[1]), post.attrs.get('data-author'), when, self.tidy(body, here), atts)

    def threads(self, root, here, store, f):
        for row in root.find_all(None, 'structItem--thread'):
            title = row.find(None, 'structItem-title')
            for a in title.find_all('a') if title else []:
                t = self.topic_of(here(a.attrs.get('href')))
                if not t:
                    continue
                topic = store.topic(t)
                topic['title'] = topic['title'] or F.scrub(words(a))
                topic['board'] = topic['board'] or f
                topic['author'] = F.scrub(row.attrs.get('data-author', '')) or topic['author']
                topic['date'] = topic['date'] or timestamp(row.find(None, 'structItem-startDate'))
                stats = counts(row.find(None, 'structItem-cell--meta'))
                topic['expected'] = max(topic['expected'], 1 + stats.get('Replies', stats.get('Answers', 0)))
                break

    def attachments(self, body, box, here):
        found = {}
        for part in (box, body):
            if not part:
                continue
            for n in part.walk():
                if n.tag not in ('img', 'a'):
                    continue
                url = here(n.attrs.get('src' if n.tag == 'img' else 'href'))
                k = self.kind_of(url)
                if not k or k[0] != 'attachment' or F.host(url) != F.host(self.base):
                    continue
                label = n.find(None, 'file-name')
                name = words(label or n) if n.tag == 'a' else n.attrs.get('alt', '')
                if n.tag == 'a' and n.find('img'):
                    name = n.find('img').attrs.get('alt', '')
                if name.startswith('View attachment '):
                    name = ''
                if k[1] not in found or not found[k[1]]['name']:
                    found[k[1]] = dict(id=k[1], name=F.safe_name(F.scrub(name)) if name else '', url=url)
        return list(found.values())

    def tidy(self, body, here):
        def make(n):
            if 'bbCodeBlock--quote' in n.cls():
                by = n.find(None, 'bbCodeBlock-title')
                author = n.attrs.get('data-quote') or (words(by).removesuffix(' said:') if by else '')
                inner = n.find(None, 'bbCodeBlock-expandContent') or n.find(None, 'bbCodeBlock-content')
                return quoted(author, inner.kids if inner else n.kids)
            if 'bbCodeBlock--code' in n.cls():
                return n.find('pre')
            if n.tag == 'img' and 'smilie' in n.cls():
                return n.attrs.get('alt', '')
        return super().tidy(swap(body, make), here)


def timestamp(node):
    time = node and node.find('time')
    if time:
        return from_stamp(time.attrs.get('data-time')) or parse_date(time.attrs.get('datetime'))
