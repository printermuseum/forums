"""Phorum 5: list.php and read.php pages (the "emerald" template).

The board index and a board list were checked against saved pages of a real site.
The topic page is written from Phorum's own template: NOT TESTED on a whole forum.
"""
import os, re, urllib.parse as U

import forumlib as F
from readers.base import Platform, num, parse_date

SKIP = ('profile.php', 'login.php', 'register.php', 'search.php', 'pm.php', 'control.php', 'posting.php', 'post.php', 'report.php', 'follow.php', 'moderation.php', 'addon.php')


def args(url):
    """read.php?1,2,3,page=4 -> ('read.php', [1,2,3], {'page': '4'})"""
    u = U.urlsplit(url)
    nums, named = [], {}
    for part in u.query.split(','):
        if part.isdigit():
            nums.append(int(part))
        elif '=' in part:
            k, _, v = part.partition('=')
            named[k] = U.unquote(v)
    return os.path.basename(u.path), nums, named


class Phorum(Platform):
    key, name = 'phorum', 'Phorum'
    probes = ('index.php', 'list.php', 'read.php')

    @classmethod
    def detect(cls, page):
        return 'id="phorum"' in page

    def kind_of(self, url):
        script, nums, named = args(url)
        if script == 'read.php' and len(nums) > 1:
            return 'topic', (nums[1], num(named.get('page')) or 1)
        if script == 'list.php' and nums:
            return 'board', (nums[0], num(named.get('page')) or 1)
        if script == 'index.php' or url.rstrip('/') == self.base.rstrip('/'):
            return 'index', None
        if script == 'file.php':
            return ('attachment', int(named['file'])) if named.get('file', '').isdigit() else None
        return ('skip', None) if script in SKIP else None

    def same_page(self, url):
        script, nums, named = args(url)
        return script, tuple(nums[:2]), named.get('page', '')

    def post_of(self, url):
        m = re.match(r'msg-(\d+)', U.urlsplit(url).fragment)
        return int(m[1]) if m else None

    def topic_address(self, board, topic):
        return U.urljoin(self.base, f'read.php?{board},{topic}')

    def valid(self, kind, page):
        return 'id="phorum"' in page

    def bodies(self, root):
        return root.find_all('div', 'message-body')

    def read(self, kind, page, doc, store):
        root = F.parse(page)
        script, nums, _ = args(doc.url)
        if kind == 'index':
            self.index_page(root, store)
        elif kind == 'board':
            self.list_page(root, nums[0], store)
        elif kind == 'topic':
            self.topic_page(root, nums[0], nums[1], page, store)

    def index_page(self, root, store):
        order = 0
        for h3 in root.find_all('h3'):
            a = h3.find('a')
            script, nums, _ = args(a.attrs.get('href', '')) if a else ('', [], {})
            if script == 'list.php' and nums:
                order += 1
                store.board(nums[0], name=F.scrub(a.text().strip()), order=order)

    def list_page(self, root, f, store):
        h1, desc = root.find('h1', 'heading'), root.find('div', 'description')
        store.board(f, name=F.scrub(h1.text().strip()) if h1 else '',
                    description=F.scrub(' '.join(desc.text().replace('\xa0', ' ').split())) if desc else '')
        for a in root.find_all('a'):
            script, nums, named = args(a.attrs.get('href', ''))
            if script != 'read.php' or len(nums) < 2 or nums[0] != f:
                continue
            title = a.text().strip()
            if len(nums) == 2 and not named and title and not title.isdigit():
                topic = store.topic(nums[1])
                topic['board'] = f
                topic['title'] = topic['title'] or F.scrub(title)
            elif len(nums) > 2:
                store.mention(nums[1], nums[2])

    def topic_page(self, root, f, t, page, store):
        store.board(f)
        topic = store.topic(t)
        topic['board'] = f
        for m in root.find_all('div', 'message'):
            who, body = m.find('div', 'message-author'), m.find('div', 'message-body')
            if not who or not body:
                continue
            author = (who.find('a') or who).text().strip()
            pid, subject, date = None, '', None
            for s in m.find_all('small'):
                a = s.find('a')
                if a and args(a.attrs.get('href', ''))[0] == 'read.php':
                    n = args(a.attrs['href'])[1]
                    pid = n[2] if len(n) > 2 else n[1] if len(n) > 1 else None
                    subject, date = a.text().strip(), parse_date(s.text().replace(subject, ''))
                    date = date and date.rstrip('Z')     # the server's own clock
                    break
            if pid is None:
                continue
            atts = []
            for box in body.find_all('div', 'attachments'):
                links, lines = box.find_all('a'), box.text().split('\n')
                wanted = [a for a in links if 'download' in args(a.attrs.get('href', ''))[2]] or links
                for a in wanted:
                    script, _, named = args(a.attrs.get('href', ''))
                    if script == 'file.php' and named.get('file', '').isdigit():
                        line = next((x for x in lines if named.get('filename', '\0') in x), '')
                        size = re.search(r'\(([\d.]+ ?[KMG]?B)\)', line)
                        atts.append({'id': int(named['file']), 'name': F.safe_name(named.get('filename', '')), 'listed_size': size[1] if size else '',
                                     'url': U.urljoin(self.base, a.attrs['href'])})
            body.kids = [k for k in body.kids if isinstance(k, str) or not ({'attachments', 'message-options', 'message-moderation'} & set(k.cls()))]
            title = re.sub(r'^(?:Re: )+', '', subject)
            if not topic['title'] or pid == t:
                topic['title'] = F.scrub(title)
            store.post(t, pid, author, date, body, atts)

    # -- signatures: Phorum glues them to the body, so look for an ending an author repeats
    @staticmethod
    def shape(part):
        return re.sub(r'(href|src)="[^"]*"', '', part)

    def prepare(self, store):
        clean = F.Cleaner(self.base)
        saved = dict(F.removed)
        by_author = {}
        for author, body in store.db.execute('select author, html from post'):
            parts = self.shape(clean(F.parse(body))).split('<br><br>')
            seen = by_author.setdefault(author, [0, {}])
            seen[0] += 1
            for k in range(1, min(4, len(parts))):
                tail = '<br><br>'.join(parts[-k:])
                seen[1][tail] = seen[1].get(tail, 0) + 1
        F.removed.update(saved)     # this was only a look
        self.signatures = {a: [t for t, n in tails.items() if n >= 3 and n >= total * 0.5 and len(F.plain(t)) > 3]
                           for a, (total, tails) in by_author.items() if total >= 3}

    def finish_body(self, author, body, store):
        parts = body.split('<br><br>')
        for k in range(min(3, len(parts) - 1), 0, -1):
            if self.shape('<br><br>'.join(parts[-k:])) in self.signatures.get(author, ()):
                F.removed['signatures'] += 1
                return '<br><br>'.join(parts[:-k])
        m = re.search(r'<br><br>(?:--|__{3,}|---{2,})\s*<br>(?:(?!<br><br>).)*$', body, re.S)
        if m:
            F.removed['signatures'] += 1
            return body[:m.start()]
        return body
