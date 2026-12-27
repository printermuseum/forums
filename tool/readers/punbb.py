"""PunBB 1.4 (including its friendly addresses) and FluxBB."""
import datetime as dt, re

import forumlib as F
from readers.base import Platform, address, cut, num, parse_date, quoted, swap


def words(node):
    return F.scrub(' '.join(node.text().split())) if node else ''


def number(node):
    return num(words(node).replace(',', ''))


def date(text, saved):
    for label, back in [('Today', 0), ('Yesterday', 1)]:
        text = text.replace(label, (saved - dt.timedelta(days=back)).isoformat())
    if re.match(r'\d{4}-\d\d-\d\d ', text):
        return parse_date(text.replace(' ', 'T', 1))
    parsed = parse_date(text)
    return parsed.rstrip('Z') if parsed else None


class PunBB(Platform):
    key, name = 'punbb', 'PunBB / FluxBB'
    probes = ('index.php', 'viewforum.php', 'viewtopic.php')

    @classmethod
    def detect(cls, page):
        return bool(re.search(r'PUNBB\.env|punbb\.informer\.com|>FluxBB</a>|id="(?:brd-|pun)(?:index|viewtopic|viewforum)"', page, re.I))

    def classify(self, path, q):
        path = path.rstrip('/')
        page = num(q.get('page') or q.get('p') or q.get('amp;p')) or 1
        if path in ('', 'index.php'):
            return 'index', None
        m = re.fullmatch(r'(forum|topic|post)/(\d+)(?:/[^/]+)?(?:/page/(\d+))?', path)
        if m:
            if m[1] == 'post':
                return 'post', int(m[2])
            return ('board' if m[1] == 'forum' else 'topic'), (int(m[2]), num(m[3]) or page)
        if path == 'viewtopic.php' and num(q.get('pid')):
            return 'post', num(q['pid'])
        if path in ('viewforum.php', 'viewtopic.php') and num(q.get('id')):
            return ('board' if path == 'viewforum.php' else 'topic'), (num(q['id']), page)
        if path in ('extensions/pun_attachment/attachment.php', 'attachment.php') and num(q.get('id')):
            return 'attachment', num(q['id'])
        if path.split('/')[0].split('.')[0] in ('user', 'profile', 'userlist', 'login', 'register', 'search', 'pun_pm', 'edit', 'post', 'avatar'):
            return 'skip', None

    def post_of(self, url):
        m = re.search(r'/post/(\d+)', url)
        if 'viewtopic.php' in url:
            m = re.search(r'[?&]pid=(\d+)|#p(\d+)', url)
            return int(m[1] or m[2]) if m else None
        return int(m[1]) if m else super().post_of(url)

    def topic_address(self, board, topic):
        return address(self.base, f'viewtopic.php?id={topic}')

    def valid(self, kind, page):
        if kind in ('post', 'topic'):
            return 'entry-content' in page or 'postmsg' in page
        return ('main-category' in page or 'punindex' in page) if kind == 'index' else ('main-forum' in page or 'punviewforum' in page)

    def bodies(self, root):
        return root.find_all('div', 'entry-content') or [n for n in root.find_all('div', 'postmsg') if 'postsignature' not in n.cls()]

    def read(self, kind, page, doc, store):
        root = F.parse(page)
        saved = dt.datetime.strptime(doc.ts[:8], '%Y%m%d').date()
        head = root.find('h1', 'main-title')
        link = head and head.find('a', 'permalink')
        if kind in ('index', 'board'):
            f = self.kind_of(doc.url)[1][0] if kind == 'board' else None
            if f and not link:
                crumbs = root.find(None, 'crumbs')
                link = crumbs and crumbs.find('strong')
            if f and link:
                store.board(f, name=words(link))
            self.rows(root, store, f, saved)
            if kind == 'index':
                stats = next((n for n in root.walk() if n.attrs.get('id') in ('brd-stats', 'brdstats')), None)
                totals = dict(re.findall(r'Total number of (topics|posts):\s*([\d,]+)', words(stats)))
                if len(totals) == 2:
                    store.stats = dict(as_of=str(saved), **{k: int(v.replace(',', '')) for k, v in totals.items()})
        elif kind in ('topic', 'post'):
            self.topic_page(root, link, doc, store, saved)

    def rows(self, root, store, board, saved):
        category = ''
        for row in root.walk():
            if 'main-head' in row.cls() or row.tag == 'h2':
                category = words(row)
            if 'main-item' in row.cls():
                subject = row.find('div', 'item-subject')
                count = row.find('li', 'info-replies' if board else 'info-posts')
                last = row.find('li', 'info-lastpost')
            elif row.tag == 'tr':
                subject = row.find('div', 'tclcon')
                count = row.find('td', 'tc2' if board else 'tc3')
                last = row.find('td', 'tcr')
            else:
                continue
            link = subject and subject.find('a')
            k = link and self.kind_of(address(self.base, link.attrs.get('href')))
            if not k or k[0] not in ('board', 'topic'):
                continue
            ident = k[1][0]
            if k[0] == 'board':
                store.board(ident, name=words(link), description=words(subject.find(None, 'forumdesc') or subject.find('p')), category=category, order=len(store.boards) + 1)
                count = number(count)
                if count is not None:
                    store.board_posts.setdefault(str(saved), {})[ident] = count
            else:
                topic = store.topic(ident)
                topic.update(board=board, title=words(link), author=words(subject.find('cite')) or words(subject.find(None, 'byuser')).removeprefix('by '))
                replies = number(count)
                topic['expected'] = max(topic['expected'], (replies or 0) + 1)
                a = last and last.find('a')
                pid = a and self.post_of(a.attrs.get('href', ''))
                if pid:
                    store.mention(ident, pid)

    def topic_page(self, root, link, doc, store, saved):
        trail = root.find(None, 'crumbs')
        if not link and trail:
            title = trail.find('strong')
            link = title and title.find('a')
        c = self.kind_of(address(doc.url, link.attrs.get('href')) if link else doc.url)
        if not c or c[0] != 'topic':
            return
        t = c[1][0]
        topic = store.topic(t)
        if link:
            topic['title'] = words(link)
        for a in trail.find_all('a') if trail else []:
            k = self.kind_of(address(doc.url, a.attrs.get('href')))
            if k and k[0] == 'board':
                topic['board'] = k[1][0]
                store.board(topic['board'], name=words(a))
        total = re.search(r'Posts: (?:[\d,]+ to [\d,]+ of )?([\d,]+)', words(root.find(None, 'main-head')))
        if total:
            topic['expected'] = max(topic['expected'], int(total[1].replace(',', '')))
        for post in root.find_all('div', 'post') or root.find_all('div', 'blockpost'):
            head = post.find('div', 'posthead') or post
            m = re.fullmatch(r'p(\d+)', head.attrs.get('id', ''))
            body = next(iter(self.bodies(post)), None)
            if not m or not body:
                continue
            pid = int(m[1])
            who = words(post.find(None, 'username') or post.find('dt'))
            when = date(words(head.find(None, 'post-link') or head.find('a')), saved)
            atts = []
            for box in body.find_all('div', 'attachments'):
                for p in box.find_all('p'):
                    name = words(p.find('b'))
                    if not name:
                        continue
                    a = p.find('a')
                    url = address(doc.url, a.attrs.get('href')) if a else None
                    k = url and self.kind_of(url)
                    # Guests often see just names and sizes. The box id is the post id.
                    key = k[1] if k and k[0] == 'attachment' else f'{pid}-{len(atts)}'
                    size = re.search(r'[\d.,]+\s*[kmgt]?b\b', words(p)[len(name):], re.I)
                    atts.append(dict(id=key, name=F.safe_name(name), url=url, listed_size=size[0] if size else ''))
            cut(body, lambda n: bool({'attachments', 'sig-content', 'postedit'} & set(n.cls())))
            store.post(t, pid, who, when, swap(body, self.tidy), atts)

    def tidy(self, node):
        if 'quotebox' in node.cls():
            quote = node.find('blockquote')
            if quote:
                return quoted(re.sub(r'\s*wrote:$', '', words(node.find('cite'))), quote.kids)
        if node.tag == 'img' and 'smiley' in node.cls():
            return node.attrs.get('alt', '')
