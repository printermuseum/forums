"""Invision Community 4, with friendly or index.php?/ addresses."""
import re, urllib.parse as U

import forumlib as F
from readers.base import Platform, address, cut, num, parse_date, quoted, swap
from readers.invision import SKIP, day


def words(node):
    return F.scrub(' '.join(node.text().split())) if node else ''


def count(text):
    m = re.fullmatch(r'(\d+(?:\.\d+)?)([km]?)', text.lower().replace(',', ''))
    return round(float(m[1]) * {'': 1, 'k': 1000, 'm': 1000000}[m[2]]) if m else None


def role(root, name):
    return next((n for n in root.walk() if n.attrs.get('data-role') == name), None)


class Invision4(Platform):
    key, name = 'invision4', 'Invision Community 4'
    probes = ('index.php', 'forums/')

    @classmethod
    def detect(cls, page):
        return 'ipsApp_front' in page or 'Powered by Invision Community' in page or 'ipsComment_author' in page

    def classify(self, path, q):
        first = next(iter(q), '')
        route = first if first.startswith('/') else path.removeprefix('index.php')
        route = route.partition('?')[0].strip('/')
        if route in ('', 'forums') and not q:
            return 'index', None
        if route == 'applications/core/interface/file/attachment.php' and num(q.get('id')):
            return 'attachment', num(q['id'])
        m = re.fullmatch(r'(topic|forum)/(\d+)(?:-[^/]*)?(?:/page/(\d+))?', route)
        if m:
            page = num(m[3]) or num(q.get('page')) or 1
            if m[1] == 'forum':
                return 'board', (int(m[2]), page)
            pid = num(q.get('comment'))
            return 'topic', (int(m[2]), 1000000 + pid if pid else page)
        if route.split('/')[0] in SKIP or 'app' in q:
            return 'skip', None

    def topic_address(self, board, topic):
        return address(self.base, f'topic/{topic}-/')

    def post_of(self, url):
        m = re.search(r'[?&]comment=(\d+)|#comment-(\d+)', url)
        return int(m[1] or m[2]) if m else super().post_of(url)

    def topic_of(self, url):
        k = self.kind_of(url)
        return k[1][0] if k and k[0] == 'topic' else None

    def valid(self, kind, page):
        if kind == 'index':
            return 'cForumList' in page
        if kind == 'board':
            return 'ipsDataItem_title' in page or 'cForumRow' in page
        return 'commentContent' in page and 'elComment_' in page

    def bodies(self, root):
        bodies = [n for n in root.walk() if n.attrs.get('data-role') == 'commentContent']
        for body in bodies:
            self.full_images(body)
        return bodies

    def full_images(self, body):
        # Keep the same source during picture discovery and final cleaning.
        def image(n):
            if n.tag == 'img' and n.attrs.get('data-src'):
                n.attrs['src'] = n.attrs['data-src']
            if n.tag == 'a' and n.attrs.get('data-fileid') and n.attrs.get('href'):
                img = n.find('img')
                if img and img.attrs.get('data-fileid') == n.attrs['data-fileid']:
                    return F.Node('img', {'src': n.attrs['href'], 'alt': img.attrs.get('alt', '')})
        return swap(body, image)

    def read(self, kind, page, doc, store):
        root = F.parse(page)
        title = root.find('h1', 'ipsType_pageTitle')
        name = words(title and title.find(None, 'ipsType_break') or title)
        if kind in ('index', 'board'):
            self.forums(root, doc, store)
            if kind == 'board':
                f = self.kind_of(doc.url)[1][0]
                store.board(f, name=name)
                self.threads(root, f, doc, store)
            return
        t = self.topic_of(doc.url)
        posts = root.find_all('article', 'cPost')
        if not t or not posts:
            return
        topic = store.topic(t)
        topic['title'] = name or topic['title']
        trail = role(root, 'breadcrumbList') or root.find(None, 'ipsBreadcrumb')
        for a in trail.find_all('a') if trail else []:
            k = self.kind_of(address(doc.url, a.attrs.get('href')))
            if k and k[0] == 'board':
                topic['board'] = k[1][0]
                store.board(topic['board'], name=words(a))
        # Earlier skins include the opener in CommentAction. Prefer explicit replies.
        replies = None
        for item in root.find_all('li', 'cTopicOverview__statItem'):
            if words(item.find(None, 'cTopicOverview__statTitle')) == 'Replies':
                replies = count(words(item.find(None, 'cTopicOverview__statValue')))
        m = re.search(r'CommentAction"\s*,\s*"userInteractionCount"\s*:\s*(\d+)', page)
        if replies is not None:
            topic['expected'] = max(topic['expected'], replies + 1)
        elif m:
            topic['expected'] = max(topic['expected'], int(m[1]), len(posts))
        for post in posts:
            pid = re.fullmatch(r'elComment_(\d+)', post.attrs.get('id', ''))
            body = role(post, 'commentContent')
            if not pid or not body:
                continue
            author = post.find(None, 'cAuthorPane_author')
            who = words(author and (author.find('a') or author.find('strong')) or author)
            time = post.find('time')
            when = parse_date(time.attrs.get('datetime')) if time else None
            cut(body, lambda n: 'data-excludequote' in n.attrs or 'ipsQuote_citation' in n.cls())
            atts = self.attachments(body, doc)
            store.post(t, int(pid[1]), who, when, swap(self.full_images(body), self.tidy), atts)

    def forums(self, root, doc, store):
        category = ''
        for row in root.walk():
            if 'cForumTitle' in row.cls():
                category = words(row)
            f = num(row.attrs.get('data-forumid'))
            if not f or 'cForumRow' not in row.cls():
                continue
            title = row.find(None, 'ipsDataItem_title')
            store.board(f, name=words(title), description=words(row.find(None, 'ipsDataItem_meta')),
                        category=category, order=len(store.boards) + 1)
            total = count(words(row.find(None, 'ipsDataItem_stats_number')))
            if total is not None:
                store.board_posts.setdefault(day(doc.ts), {})[f] = total

    def profile(self, node):
        """A link to a member's page, also one on the maker's main site: keep the name only."""
        u = U.urlsplit(address(self.base, node.attrs.get('href')))
        parent = '.'.join(F.host(self.base).split('.')[-2:])
        return 'data-mentionid' in node.attrs or bool(
            (u.hostname == parent or (u.hostname or '').endswith('.' + parent))
            and re.match(r'/(?:[a-z]{2}/)?(?:users?|profile|members?)/[^/]+/?$', u.path))

    def tidy(self, node):
        if node.tag == 'a' and self.profile(node):
            return words(node)
        if node.tag == 'blockquote' and 'ipsQuote' in node.cls():
            author = node.attrs.get('data-ipsquote-username') or node.attrs.get('data-cite')
            inner = node.find(None, 'ipsQuote_contents') or node
            return quoted(author, inner.kids)
        if node.tag == 'img':
            if 'ipsEmoji' in node.cls() or 'ipsEmoticon' in node.cls():
                return node.attrs.get('alt', '')

    def threads(self, root, f, doc, store):
        for row in root.find_all('li', 'ipsDataItem'):
            title = row.find(None, 'ipsDataItem_title')
            for a in title.find_all('a') if title else []:
                t = self.topic_of(address(doc.url, a.attrs.get('href')))
                if not t:
                    continue
                topic = store.topic(t)
                topic['board'] = topic['board'] or f
                topic['title'] = topic['title'] or words(a)
                meta = row.find(None, 'ipsDataItem_meta')
                if meta:
                    topic['author'] = words(meta.find('a')) or topic['author']
                    time = meta.find('time')
                    if time:
                        topic['date'] = topic['date'] or parse_date(time.attrs.get('datetime'))
                for item in row.find_all('li'):
                    label = words(item.find(None, 'ipsDataItem_stats_type'))
                    if item.attrs.get('data-stattype') == 'forums_comments' or label in ('reply', 'replies'):
                        replies = count(words(item.find(None, 'ipsDataItem_stats_number')))
                        if replies is not None:
                            topic['expected'] = max(topic['expected'], replies + 1)
                break

    def attachments(self, body, doc):
        found = {}
        for n in body.walk():
            if n.tag not in ('a', 'img'):
                continue
            url = address(doc.url, n.attrs.get('href' if n.tag == 'a' else 'src'))
            k = self.kind_of(url)
            key = num(n.attrs.get('data-fileid')) or (k[1] if k and k[0] == 'attachment' else None)
            if not key or key in found or not F.clean_url(url):
                continue
            name = words(n) or U.unquote(U.urlsplit(url).path.split('/')[-1])
            name = re.sub(r'\.[0-9a-f]{32}\.\w+$', '', name)
            found[key] = dict(id=key, name=F.safe_name(F.scrub(name)), url=url)
        return list(found.values())
