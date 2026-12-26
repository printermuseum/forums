"""vBulletin 4: the forum list, forum pages and thread pages.

vBulletin 3 and 5 have other markup and are not read by this module.
Addresses: showthread.php?t=4, showthread.php?4-name/page2, showthread.php/4-name/page2.
Set "day_first": true in the config for a forum that writes dates as day-month-year.
"""
import datetime as dt, re, urllib.parse as U

import forumlib as F
from readers.base import Platform, address, cut, num, parse_date, quoted, split, swap

SKIP = ('member.php', 'members', 'private.php', 'search.php', 'newreply.php', 'newthread.php', 'misc.php', 'login.php', 'register.php',
        'sendmessage.php', 'blog.php', 'calendar.php', 'profile.php', 'subscription.php', 'usercp.php', 'ajax.php', 'external.php', 'report.php')


def day(ts):
    return f'{ts[:4]}-{ts[4:6]}-{ts[6:8]}'


def words(node):
    return ' '.join(node.text().split())


def number(text):
    return int(text.replace(',', ''))


class VBulletin(Platform):
    key, name = 'vbulletin', 'vBulletin 4'
    probes = ('forum.php', 'index.php', 'showthread.php', 'forumdisplay.php')

    @classmethod
    def detect(cls, page):
        return bool(re.search(r'content="vBulletin 4|vbulletin_global\.js\?v=4|Powered by vBulletin.{0,20}Version 4', page))

    def classify(self, path, q):
        script, _, rest = path.partition('.php')
        script = script.rsplit('/', 1)[-1] + '.php' if _ else path.split('/')[0]
        first = next(iter(q), '')
        slug = rest.strip('/') or (first if re.match(r'\d+(-|/|$)', first) else '')
        parts = slug.split('/')
        ident = num(parts[0])
        page = next((int(p[4:]) for p in parts[1:] if re.fullmatch(r'page\d+', p)), None) or num(q.get('page')) or 1
        if script == 'showthread.php':
            t = ident or num(q.get('t'))
            if t:
                p = num(q.get('p'))
                return 'topic', (t, 1000000 + p if p and page == 1 else page)
            p = num(q.get('p'))
            return ('post', p) if p else None
        if script == 'showpost.php':
            return ('post', num(q['p'])) if num(q.get('p')) else None
        if script == 'forumdisplay.php':
            f = ident or num(q.get('f'))
            return ('board', (f, page)) if f else None
        if script == 'printthread.php':
            t = ident or num(q.get('t'))
            return ('print', (t, page)) if t else None
        if script == 'attachment.php':
            a = num(q.get('attachmentid'))
            return ('attachment', a) if a else None
        if path in ('', 'forum.php', 'index.php'):
            return ('index', None) if not [k for k in q if k != 's'] else None
        if script in SKIP or path.split('/')[0] in ('images', 'clientscript', 'css.php'):
            return 'skip', None
        return None

    def same_page(self, url):
        path, q = split(url)
        path = re.sub(r'^/forum(?=/)', '', path) or '/'
        return path, tuple(sorted((k, v) for k, v in q.items() if not (k == 's' and len(v) == 32) and k not in ('viewfull', 'highlight')))

    def post_of(self, url):
        m = re.search(r'#post(\d+)|[?&;]p=(\d+)', url)
        return int(m[1] or m[2]) if m else None

    def topic_of(self, url):
        c = self.kind_of(url)
        return c[1][0] if c and c[0] == 'topic' else None

    def is_thumbnail(self, url):
        return 'thumb' in split(url)[1]

    def topic_address(self, board, topic):
        return U.urljoin(self.base, f'showthread.php?t={topic}')

    def valid(self, kind, page):
        if kind in ('topic', 'post'):
            return 'postcontainer' in page
        if kind == 'board':
            return 'threadbit' in page or 'forumbit' in page
        if kind == 'index':
            return 'forumbit' in page
        return True

    def bodies(self, root):
        return [n for n in root.find_all('blockquote') if 'postcontent' in n.cls()]

    def read(self, kind, page, doc, store):
        root = F.parse(page)
        base = root.find('base')
        home = base.attrs.get('href', '') if base else ''
        here = lambda href: address(home if home.startswith('http') else self.base, href)
        saved = dt.datetime.strptime(doc.ts[:8], '%Y%m%d')
        date = lambda node: parse_date(words(node), now=saved, day_first=bool(self.cfg.get('day_first'))) if node else None
        if kind == 'index':
            self.forums(root, here, doc, store)
            stats = next((n for n in root.walk() if n.attrs.get('id') == 'wgo_stats'), None)
            m = stats and re.search(r'Threads:? ([\d,]+),? Posts:? ([\d,]+)', words(stats))
            if m:
                store.stats = {'topics': number(m[1]), 'posts': number(m[2]), 'as_of': day(doc.ts)}
        elif kind == 'board':
            self.list_page(root, here, date, doc, store)
        elif kind in ('topic', 'post'):
            self.topic_page(root, here, date, doc, store)

    def board_of(self, url):
        c = self.kind_of(url)
        return c[1][0] if c and c[0] == 'board' else None

    def forums(self, root, here, doc, store):
        category = ''
        for li in root.find_all('li'):
            is_category = 'forumbit_nopost' in li.cls()
            if not is_category and 'forumbit_post' not in li.cls():
                continue
            title = li.find(None, 'forumtitle')
            a = title if title is not None and title.tag == 'a' else title.find('a') if title else None
            if a is None:
                continue
            if is_category:
                category = words(a)
                continue
            f = self.board_of(here(a.attrs.get('href')))
            if not f:
                continue
            desc = li.find('p', 'forumdescription')
            store.board(f, name=words(a), category=category, description=F.scrub(words(desc)) if desc else '', order=len(store.boards) + 1)
            m = re.search(r'Posts: ([\d,]+)', words(li))
            if m:
                store.board_posts.setdefault(day(doc.ts), {})[f] = number(m[1])

    def trail(self, root, here, store):
        box = next((n for n in root.walk() if n.attrs.get('id') == 'breadcrumb'), None)
        found = [(self.board_of(here(a.attrs.get('href'))), words(a)) for a in (box.find_all('a') if box else [])]
        return [x for x in found if x[0]]

    def list_page(self, root, here, date, doc, store):
        f = self.board_of(doc.url)
        self.forums(root, here, doc, store)
        title = next((n for n in root.walk() if n.tag == 'li' and 'lastnavbit' in n.cls()), None)
        if f and title:
            trail = self.trail(root, here, store)
            store.board(f, name=words(title), category=trail[0][1] if trail else '')
        for li in root.find_all('li', 'threadbit'):
            m = re.fullmatch(r'thread_(\d+)', li.attrs.get('id', ''))
            a = li.find('a', 'title')
            if not m or not a:
                continue
            topic = store.topic(int(m[1]))
            topic['board'] = topic['board'] or f
            topic['title'] = topic['title'] or F.scrub(words(a))
            meta = li.find('div', 'author')
            who = meta and meta.find('a', 'username')
            if who:
                topic['author'] = F.scrub(words(who))
                topic['date'] = topic['date'] or date(meta)
            r = re.search(r'Replies: ([\d,]+)', words(li))
            if r:
                topic['expected'] = max(topic['expected'], number(r[1]) + 1)

    def topic_page(self, root, here, date, doc, store):
        posts = [n for n in root.find_all('li', 'postcontainer') if re.fullmatch(r'post_\d+', n.attrs.get('id', ''))]
        head = root.find('span', 'threadtitle')
        link = head.find('a') if head else None
        t = self.topic_of(here(link.attrs.get('href'))) if link else None
        t = t or self.topic_of(doc.url)
        if not t or not posts:
            return
        topic = store.topic(t)
        if head:
            topic['title'] = F.scrub(words(head))
        trail = self.trail(root, here, store)
        if trail:
            f, name = trail[-1]
            topic['board'] = f
            store.board(f, name=name, category=trail[0][1] if len(trail) > 1 else '')
        total = re.search(r'Results [\d,]+ to [\d,]+ of ([\d,]+)', words(root))
        if total:
            topic['expected'] = max(topic['expected'], number(total[1]))
        for li in posts:
            pid = int(li.attrs['id'][5:])
            body = next(iter(self.bodies(li)), None)
            if body is None:
                continue
            who = li.find('a', 'username') or li.find('span', 'username')
            atts, seen = [], set()
            for a in li.find_all('a'):
                url = here(a.attrs.get('href'))
                c = self.kind_of(url)
                if c and c[0] == 'attachment' and c[1] not in seen:
                    seen.add(c[1])
                    img = a.find('img')
                    m = re.search(r'Name:\s*(\S.*?)\s+(?:Views|Size):', ' '.join(a.attrs.get('title', '').split()))
                    name = m[1] if m else (img.attrs.get('alt', '') if img else words(a))
                    atts.append({'id': c[1], 'url': url, 'name': F.safe_name(name) if name else '', 'listed_size': '', 'caption': ''})
            store.post(t, pid, F.scrub(words(who)) if who else 'Guest', date(li.find('span', 'date')), self.tidy(body), atts)

    def tidy(self, body):
        body.tag = 'div'
        cut(body, lambda k: 'signature' in k.cls() or 'lastedited' in k.cls())

        def make(k):
            if k.tag == 'div' and 'bbcode_quote' in k.cls():
                by = k.find('div', 'bbcode_postedby')
                name = by.find('strong') if by else None
                text = k.find('div', 'message')
                if text is None:
                    text = k.find('div', 'quote_container') or k
                    cut(text, lambda x: 'bbcode_postedby' in x.cls())
                return quoted(words(name) if name else '', text.kids)
            if k.tag == 'img' and ('inlineimg' in k.cls() or '/smilies/' in k.attrs.get('src', '')):
                return k.attrs.get('title') or k.attrs.get('alt', '')
            return None
        return swap(body, make)
