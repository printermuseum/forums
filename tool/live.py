"""A forum that is still online and whose rules allow a copy: plain Wget, WARC files, an easy pace.

Public pages only. robots.txt is obeyed, its crawl delay too. A 403 or 429 stops the run.
Run it again for new posts: a topic is read again only when its last post changed.
"""
import glob, json, os, re, shutil, sqlite3, subprocess, tempfile, time, urllib.parse as U, urllib.error, urllib.request, urllib.robotparser

import forumlib as F
from readers import base
from wayback import Stopped, UA, say

BATCH = 5


def find_wget():
    """A Wget that writes WARC files (GNU Wget 1.x; Wget2 cannot). Set WGET to name one."""
    for name in filter(None, (os.environ.get('WGET'), 'wget1', 'wget')):
        path = shutil.which(name)
        if path and b'--warc-file' in subprocess.run([path, '--help'], capture_output=True).stdout:
            return path
    raise Stopped('this needs GNU Wget 1.x, which writes WARC files (set WGET to its path)')


# A forum that turns away these agents is not copied, whoever runs the tool.
AGENTS = (UA, 'ClaudeBot', 'Claude-User', 'anthropic-ai')


class Robots(urllib.robotparser.RobotFileParser):
    def allows(self, url):
        return all(self.can_fetch(a, url) for a in AGENTS)

    def delay(self):
        return max(float(self.crawl_delay(a) or 0) for a in AGENTS)


def robots(address):
    """robots.txt of the site. A missing file allows everything; any other failure to get it forbids."""
    rp = Robots(U.urljoin(address, '/robots.txt'))
    try:
        with urllib.request.urlopen(urllib.request.Request(rp.url, headers={'User-Agent': UA}), timeout=60) as r:
            rp.parse(r.read(1 << 20).decode('utf-8', 'replace').splitlines())
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            rp.parse([])
        else:
            rp.disallow_all = True
            rp.modified()
    except OSError:
        rp.disallow_all = True
        rp.modified()
    return rp


def links(platform, text, url):
    root = F.parse(text)
    for a in root.find_all('a'):
        href = a.attrs.get('href')
        if href:
            yield U.urljoin(url, href.strip())
    for body in platform.bodies(root):
        for img in body.find_all('img'):
            if img.attrs.get('src'):
                yield U.urljoin(url, img.attrs['src'].strip())


class Crawl:
    def __init__(self, data, cfg, platform, limit=0):
        self.data, self.cfg, self.platform, self.limit = data, cfg, platform, limit
        os.makedirs(os.path.join(data, 'warc'), exist_ok=True)
        self.db = sqlite3.connect(os.path.join(data, 'state.sqlite'))
        self.db.executescript('''
            create table if not exists page(key text primary key, url text, kind text, topic int, board int, n int, done int default 0, code int);
            create table if not exists mark(topic int primary key, post int);''')

    def allowed(self, url):
        return F.host(url) == F.host(self.cfg['address']) and self.rp.allows(url)

    def add(self, url):
        url = F.clean_url(U.urldefrag(url)[0])
        if not url or F.host(url) != F.host(self.cfg['address']):
            return
        kind, key = self.platform.kind_of(url) or (None, None)
        if re.search(r'\.(?:jpe?g|png|gif|webp)$', U.urlsplit(url).path, re.I) and not re.search(r'/(?:smilies|smileys|smiles|emoticons|styles|templates|themes|images)/', url, re.I):
            kind, key = 'picture', url
        if kind not in ('index', 'board', 'topic', 'attachment', 'picture') or self.platform.post_of(url) is not None or not self.allowed(url):
            return
        topic = key[0] if kind == 'topic' else None
        board, n = key if kind == 'board' else (None, None)
        self.db.execute('insert or ignore into page(key,url,kind,topic,board,n) values(?,?,?,?,?,?)', (f'{kind} {key}', url, kind, topic, board, n))

    def mark(self, urls, board_url):
        """What a board list says about each topic's last post. Returns whether anything is new."""
        found = {}
        for url in urls:
            kind, key = self.platform.kind_of(url) or (None, None)
            if kind in ('topic', 'post'):
                topic = key[0] if kind == 'topic' else self.platform.topic_of(url)
                if topic:
                    found[topic] = max(found.get(topic, 0), self.platform.post_of(url) or 0)
        changed = False
        for topic, post in found.items():
            old = self.db.execute('select post from mark where topic=?', (topic,)).fetchone()
            if old is None or post > old[0]:
                changed = True
                if old:
                    self.db.execute('update page set done=0 where topic=?', (topic,))
                self.db.execute('insert or replace into mark values(?,?)', (topic, post))
        return changed

    def run(self):
        wget = find_wget()
        self.rp = robots(self.cfg['address'])
        if not self.rp.allows(self.cfg['address']):
            raise Stopped('robots.txt does not allow a copy of this forum')
        wait = max(float(self.rp.delay()), float(self.cfg.get('wait', 2)))
        say(f'one request every {wait:g} s')
        self.db.execute("update page set done=0 where kind='index' or (kind='board' and n<=1) or (kind='board' and n is null)")
        self.add(self.cfg['address'])
        self.db.execute('insert or ignore into page(key,url,kind) values(?,?,?)', ('index None', self.cfg['address'], 'index'))
        order = "case kind when 'index' then 0 when 'board' then 1 when 'topic' then 2 else 3 end, rowid"
        done = 0
        while not self.limit or done < self.limit:
            todo = self.db.execute(f'select key,url,kind,board,n from page where done=0 order by {order} limit {BATCH}').fetchall()
            if not todo:
                break
            done += self.batch(wget, wait, todo)
            self.db.commit()
            say('pages read:', done, '- waiting:', self.db.execute('select count(*) from page where done=0').fetchone()[0])
        self.db.commit()
        say('done')

    def batch(self, wget, wait, todo):
        name = os.path.join(self.data, 'warc', f'{time.strftime("%Y%m%d-%H%M%S")}-{len(glob.glob(os.path.join(self.data, "warc", "*"))):06}')
        with tempfile.TemporaryDirectory(dir=self.data) as tmp:
            listing = os.path.join(tmp, 'urls')
            with open(listing, 'w') as f:
                f.write(''.join(url + '\n' for _, url, *_ in todo))
            time.sleep(wait)        # Wget waits between requests, not before the first
            subprocess.run([wget, '-q', '-i', listing, '-P', tmp, '--delete-after', f'--wait={wait:g}', '--no-cookies', f'--user-agent={UA}', '--tries=2',
                            '--timeout=60', '--max-redirect=3', f'--warc-file={name}', '--no-warc-keep-log'], stdin=subprocess.DEVNULL)
        answers = {}
        for path in glob.glob(name + '*.warc*'):
            for url, date, status, head, body in base.warc_responses(path):
                if status in (403, 429):
                    self.db.commit()
                    raise Stopped(f'the server answered {status}: it does not want this. Stopped at {url}')
                answers[url] = (status, head, body)
        if not answers:
            raise Stopped('no answer from the server; try again later')
        if sum(1 for s, _, _ in answers.values() if s >= 500) >= 3:
            raise Stopped('the server has trouble; try again later')
        for key, url, kind, board, n in todo:
            status, head, body = answers.get(url, (0, {}, b''))
            self.db.execute('update page set done=1, code=? where key=?', (status, key))
            if status != 200 or kind not in ('index', 'board', 'topic'):
                continue
            text = body.decode('utf-8', 'replace')
            found = list(links(self.platform, text, url))
            new = self.mark(found, url) if kind == 'board' else True
            for link in found:
                self.add(link)
            if kind == 'board' and new and n:      # something changed here: the next list page may have too
                self.db.execute('update page set done=0 where kind=? and board=? and n=? and code is not null', ('board', board, n + 1))
        return len(todo)
