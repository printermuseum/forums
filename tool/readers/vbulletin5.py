"""vBulletin 5 Connect. Channels have names in URLs and numbers in the HTML."""
import datetime as dt, html, re, urllib.parse as U, zlib

import forumlib as F
from readers.base import address, cut, drop_unnumbered, num, parse_date, relative, swap
from readers.vbulletin import VBulletin


def words(node):
    return F.scrub(' '.join(node.text().split())) if node else ''


def channel(path):
    # Keep named boards separate in the capture list, before we know their ids.
    return -1 - zlib.crc32(path.strip('/').encode())


class VBulletin5(VBulletin):
    key, name = 'vbulletin5', 'vBulletin 5'
    probes = ('forum', 'forums')

    def __init__(self, cfg=None):
        super().__init__(cfg)
        self.channels = {}
        self.urls = {}

    @classmethod
    def detect(cls, page):
        return bool(re.search(r'content="vBulletin 5|vBulletin\.Responsive|b-channel-nav__item', page))

    def classify(self, path, q):
        path = path.strip('/')
        head = path.split('/')[0]
        if path in ('', 'index.php', 'forum', 'forums') and num(q.get('p')):
            return 'post', num(q['p'])
        if path in ('', 'index.php', 'forum', 'forums'):
            return 'index', None
        if head in ('member', 'members', 'profile', 'login', 'register', 'search', 'private-message',
                    'messages', 'settings', 'calendar', 'blogs', 'groups', 'activity', 'admincp', 'ajax',
                    'external', 'album', 'cgi-sys', 'threads', 'forums', 'member.php', 'profile.php', 'private.php'):
            return 'skip', None
        if path == 'filedata/fetch':
            key = num(q.get('id') or q.get('filedataid'))
            return ('attachment', key) if key else ('skip', None)
        m = re.search(r'/page(\d+)$', path)
        page = int(m[1]) if m else num(q.get('page')) or 1
        if m:
            path = path[:m.start()]
        pid = num(q.get('p'))
        topic = re.search(r'(?:^|/)(\d+)(?:-[^/]+)?$', path)
        if topic:
            return 'topic', (int(topic[1]), 1000000 + pid if pid and page == 1 else page)
        if pid:
            return 'post', pid
        if re.fullmatch(r'[\w-]+(?:/[\w-]+)*', path):
            key = channel(path)
            return 'board', (self.channels.get(key, key), page)

    def topic_of(self, url):
        k = self.kind_of(url)
        return k[1][0] if k and k[0] == 'topic' else None

    def topic_address(self, board, topic):
        return self.urls.get(topic)

    def remember(self, url, f):
        path = relative(url, self.base)
        if path and f:
            key = channel(path.split('?')[0])
            self.channels[key] = f

    def prepare(self, store):
        for key, f in self.channels.items():
            board = store.boards.pop(key, None)
            if board and board['name']:
                store.board(f, name=board['name'], description=board['description'], category=board['category'],
                            order=board['order'])
        for topic in store.topics.values():
            topic['board'] = self.channels.get(topic['board'], topic['board'])
        drop_unnumbered(store)

    def listings(self, root, store, saved):
        for row in root.find_all('tr', 'topic-item'):
            a = row.find('a', 'topic-title')
            t = num(row.attrs.get('data-node-id'))
            f = num(row.attrs.get('data-channel-id'))
            if not t or not a:
                continue
            url = address(self.base, a.attrs.get('href'))
            self.urls[t] = F.clean_url(url)
            self.remember(url.rsplit('/', 1)[0], f)
            topic = store.topic(t)
            topic['title'] = topic['title'] or words(a)
            topic['board'] = topic['board'] or f
            info = row.find(None, 'topic-info')
            date = info and info.find('span', 'date')
            if date:
                by = words(info).removesuffix(words(date)).rstrip(', ')
                topic['author'] = re.sub(r'^(?:Started )?by ', '', by)
                topic['date'] = topic['date'] or parse_date(words(date), now=saved, day_first=self.cfg.get('day_first'))
            replies = num(words(row.find(None, 'posts-count')).replace(',', ''))
            if replies is not None:
                topic['expected'] = max(topic['expected'], replies + 1)
            last = row.find('a', 'go-to-last-post')
            pid = last and self.post_of(last.attrs.get('href', ''))
            if pid:
                store.mention(t, pid)
        category = ''
        for item in root.find_all('li', 'b-channel-nav__item'):
            a = item.find('a')
            k = a and self.kind_of(address(self.base, a.attrs.get('href')))
            if not k or k[0] != 'board':
                continue
            if item.find('ul', 'b-channel-nav'):
                category = words(a)
            else:
                store.board(k[1][0], name=words(a), category=category, order=len(store.boards) + 1)

    def valid(self, kind, page):
        if kind in ('topic', 'post'):
            return 'js-post__content-text' in page
        return 'forum-item' in page or 'topic-item' in page or 'b-channel-nav__item' in page

    def bodies(self, root):
        return root.find_all('div', 'js-post__content-text')

    def is_thumbnail(self, url):
        return bool(re.search(r'[?&](?:type=thumb|thumb=1)', url))

    def read(self, kind, page, doc, store):
        root = F.parse(page)
        saved = dt.datetime.strptime(doc.ts[:8], '%Y%m%d')
        # Other widgets (Announcement, Sign Up, Related Links) use the same heading.
        widget = root.find('div', 'page-title-widget')
        title = words(widget.find('h1', 'main-title')) if widget else ''
        m = re.search(r'"channelid"\s*:\s*"(\d+)"', page)
        f = int(m[1]) if m else None
        if kind in ('index', 'board'):
            if kind == 'board' and f:
                path = U.urlsplit(doc.url).path
                self.remember(address(doc.url, re.sub(r'/page\d+/?$', '', path)), f)
                store.board(f, name=title)
            self.forums(root, store, str(saved.date()), kind == 'index')
            self.listings(root, store, saved)
            return
        posts = root.find_all('li', 'b-post')
        m = re.search(r'"nodeid"\s*:\s*"(\d+)"', page)
        t = self.topic_of(doc.url) or (int(m[1]) if m else None)
        if not t or not posts:
            return
        topic = store.topic(t)
        topic['title'] = title or topic['title']
        self.urls[t] = F.clean_url(re.sub(r'/page\d+/?$', '', doc.url.split('?')[0]))
        trail = root.find_all('a', 'crumb-link')
        if f and trail:
            url = address(doc.url, trail[-1].attrs.get('href'))
            if (self.kind_of(url) or (None,))[0] == 'board':
                self.remember(url, f)
                store.board(f, name=words(trail[-1]), category=words(trail[-2]) if len(trail) > 3 else '')
        topic['board'] = f or topic['board']
        for post in posts:
            pid = num(post.attrs.get('data-node-id'))
            body = post.find('div', 'js-post__content-text')
            if not pid or not body:
                continue
            who = words(post.find('div', 'author'))
            time = post.find('time')
            when = parse_date(time.attrs.get('datetime')) if time else None
            position = num(words(post.find('a', 'b-post__count')).lstrip('#'))
            if position:
                topic['expected'] = max(topic['expected'], position)
            atts = self.attachments(body)
            store.post(t, pid, who, when, self.tidy(body), atts)

    def forums(self, root, store, day, index):
        totals = {}
        for row in root.find_all('tr', 'forum-item') + root.find_all('td', 'subforum-item'):
            f = num(row.attrs.get('data-channel-id'))
            a = row.find('a', 'forum-title') or row.find('a', 'subforum-title')
            if not f or not a:
                continue
            self.remember(address(self.base, a.attrs.get('href')), f)
            store.board(f, name=words(a), description=words(row.find(None, 'forum-desc')), order=len(store.boards) + 1)
            stats = words(row.find(None, 'rx-forum-stats'))
            m = re.search(r'Topics:\s*([\d,]+)\s*Posts:\s*([\d,]+)', stats)
            if m:
                topics, posts = (int(value.replace(',', '')) for value in m.groups())
                store.board_posts.setdefault(day, {})[f] = posts
                totals[f] = topics, posts
        if index and totals:
            store.stats = dict(topics=sum(t for t, p in totals.values()), posts=sum(p for t, p in totals.values()), as_of=day)

    def attachments(self, body):
        found = {}
        for n in body.walk():
            if n.tag not in ('img', 'a'):
                continue
            url = address(self.base, n.attrs.get('src' if n.tag == 'img' else 'href'))
            k = self.kind_of(url)
            if not k or k[0] != 'attachment' or k[1] in found or F.host(url) != F.host(self.base):
                continue
            img = n if n.tag == 'img' else n.find('img')
            text = img.attrs.get('alt', '') if img else words(n)
            name = re.search(r'Name:\s*(.*?)\s+(?:Views|Size):', text)
            size = re.search(r'Size:\s*([\d.,]+\s*\w+)', text)
            label = html.unescape(name[1]) if name else text
            found[k[1]] = dict(id=k[1], url=url, name=F.safe_name(F.scrub(label)) if label else '',
                               listed_size=size[1] if size else '')
        return list(found.values())

    def tidy(self, body):
        def image(n):
            if n.tag == 'a' and 'bbcode-attachment' in n.cls() and n.find('img'):
                return F.Node('img', {'src': address(self.base, n.attrs.get('href')), 'alt': ''})
        cut(body, lambda n: 'b-post-attachments' in n.cls())
        return super().tidy(swap(body, image))
