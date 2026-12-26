#!/usr/bin/python3 -I
"""Static site from one or more forum folders (see FORMAT.md). Plain HTML, relative links only.

usage: python3 -I build.py --museum MUSEUM_REPO --out OUT FORUMDIR [FORUMDIR ...]
       python3 -I build.py --museum MUSEUM_REPO --out OUT --all DIR     (every DIR/<forum>/forum.json,
                                                                         and DIR/elsewhere.json)

Topics are read one at a time. Held in memory: one short line per topic, and the post
numbers of topics longer than a page. Search words go through files on disk.
"""
import argparse, datetime as dt, html, json, os, re, shutil, sys, tempfile, unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
PER_PAGE, PER_LIST, DOCS_PER_FILE = 100, 200, 1000
COMPACT_AT = 50000     # posts; a bigger forum names each saved page once per topic page, not under every post
MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
STOP = set('the and for you that this with have are was but not can will your from they them its it\'s has had been one out about would there their what when which who how all any some more just get got then than also into over only very'.split())
ACTIVE = re.compile(r'\.(x?html?|xht|svgz?|js|mjs|xml|xsl|mht|mhtml|swf|pdf\.html)$', re.I)


def esc(s):
    return html.escape(str(s if s is not None else ''), quote=True)


def day(iso, time=False):
    if not iso:
        return ''
    d = f'{int(iso[8:10])} {MONTHS[int(iso[5:7]) - 1]} {iso[:4]}'
    return f'{d}, {iso[11:16]}' if time and len(iso) > 15 else d


def when(iso, time=False):
    return f'<time datetime="{esc(iso)}">{day(iso, time)}</time>' if iso else ''


def size(n):
    if n is None:
        return ''
    if n < 1024:
        return f'{n} bytes'
    return f'{n / 1024:.0f} KB' if n < 1 << 20 else f'{n / (1 << 20):.1f} MB'


def plural(n, one, many=None):
    return f'{n:,} {one if n == 1 else many or one + "s"}'


def load(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def words(text):
    text = unicodedata.normalize('NFKD', text.lower())
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return {w for w in re.findall(r'[^\W_]+', text) if 2 <= len(w) <= 30}


def shard(word):
    return ''.join(c if c in 'abcdefghijklmnopqrstuvwxyz0123456789' else '_' for c in word[:2])


def served(rel):
    """A file name a browser will not run when it is opened."""
    return rel + '.txt' if ACTIVE.search(rel) else rel


class Site:
    def __init__(self, out):
        self.out = out

    def write(self, path, text):
        full = os.path.join(self.out, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'w', encoding='utf-8') as f:
            f.write(text)

    def page(self, path, title, body, scripts=(), q=''):
        root = '../' * path.count('/')
        js = ''.join(f'<script src="{root}{s}" defer></script>' for s in scripts)
        here = ' aria-current="page"' if not path.startswith('search/') else ''
        self.write(path, f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title + " | " if title else "")}Forums | Printer Museum Archives</title><meta name="robots" content="noindex"><meta name="referrer" content="no-referrer">
<meta name="color-scheme" content="light"><link rel="icon" href="{root}icon.svg"><link rel="preload" href="{root}archivo.woff2" as="font" type="font/woff2" crossorigin><link rel="stylesheet" href="{root}site.css"><link rel="stylesheet" href="{root}forum.css">{js}</head>
<body data-root="{root}"><a class="skip" href="#main">Skip to content</a>
<header class="bar"><a class="name" href="{root}index.html">Printer Museum <span>Archives</span></a>
<nav aria-label="Main"><a href="{root}index.html"{here}>Forums</a><a href="https://printermuseum.xyz/">Museum</a></nav>
<form action="{root}search/index.html" role="search"><input type="search" name="q" value="{esc(q)}" placeholder="Search" aria-label="Search the forums"></form></header>
<main id="main">{body}</main>
<footer><p>Printer Museum Archives. Posts and files belong to their authors.</p><p><a href="https://printermuseum.xyz/">printermuseum.xyz</a></p></footer></body></html>
''')


class ForumBuild:
    def __init__(self, site, src, search):
        self.site, self.src, self.search = site, src, search
        self.meta = load(os.path.join(src, 'forum.json'))
        self.id = re.sub(r'[^a-z0-9-]', '-', self.meta['id'].lower())
        self.boards = {b['id']: b for b in self.meta['boards']}
        self.topics, self.postpage, self.used = {}, {}, set()

    def names(self):
        with os.scandir(os.path.join(self.src, 'topics')) as it:
            return sorted(e.name for e in it if e.name.endswith('.json'))

    def scan(self):
        for name in self.names():
            t = load(os.path.join(self.src, 'topics', name))
            posts = t['posts']
            self.used.add(t['board'])
            self.topics[t['id']] = (t['board'], t['title'], t['author'], t['date'] or '', len(posts), t['missing']['count'])
            if len(posts) > PER_PAGE:
                for i, p in enumerate(posts):
                    self.postpage[p['id']] = i // PER_PAGE + 1
        self.compact = sum(x[4] for x in self.topics.values()) > COMPACT_AT

    def topic_path(self, t, page=1):
        return f'{self.id}/t/{int(t) // 1000}/{int(t)}{"" if page == 1 else "-" + str(page)}.html'

    def copy_files(self):
        src = os.path.join(self.src, 'files')
        for base, _, names in os.walk(src):
            for n in names:
                rel = os.path.relpath(os.path.join(base, n), src)
                dest = os.path.join(self.site.out, self.id, 'files', served(rel))
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copyfile(os.path.join(base, n), dest)

    def body(self, text):
        """Cleaned HTML of FORMAT.md with our own schemes turned into relative links (from <forum>/t/N/)."""
        def topic(m):
            t, p = int(m[1]), int(m[2]) if m[2] else None
            if t not in self.topics:
                return 'href="#"'
            page = self.postpage.get(p, 1)
            return f'href="../../../{self.topic_path(t, page)}{"#p%d" % p if p else ""}"'
        text = re.sub(r'href="topic:(\d+)(?::(\d+))?"', topic, text)
        text = re.sub(r'href="board:(\d+)"', lambda m: f'href="../../b/{m[1]}.html"' if int(m[1]) in self.used else 'href="../../index.html"', text)
        text = text.replace('href="board:"', 'href="../../index.html"')
        return re.sub(r'(src|href)="files/([^"]+)"', lambda m: f'{m[1]}="../../files/{served(m[2])}"', text)

    def crumbs(self, root, board=None):
        out = f'<a href="{root}index.html">Forums</a> › '
        if board is None:
            return f'<p class="crumb">{out.rstrip(" ›")}</p>'
        return f'<p class="crumb">{out}<a href="{root}{self.id}/index.html">{esc(self.meta["name"])}</a></p>'

    def attachment(self, a):
        if a['file']:
            url = '../../files/' + served(a['file'][len('files/'):])
            name = f'<a href="{esc(url)}" download>{esc(a["name"])}</a>'
            pic = f'<span class="fpic shot"><img src="{esc(url)}" alt="" loading="lazy"></span>' if re.search(r'\.(jpe?g|png|gif|webp)$', a['file'], re.I) else ''
            note = size(a['size'])
        else:
            name = f'<a href="{esc(a["link"])}">{esc(a["name"])}</a>' if a.get('link') else esc(a['name'])
            pic, note = '', ' · '.join(x for x in (a.get('listed_size'), 'not saved', a.get('address')) if x)
        if a.get('caption'):
            note += f' · {a["caption"]}'
        pic = pic or '<span class="fpic">file</span>'
        return f'<li>{pic}<div>{name}<small>{esc(note)}</small></div></li>'

    def source(self, s):
        url = s.get('archive') or s.get('url')
        return f'<p class="source">Saved from <a href="{esc(url)}">{esc(s["url"])}</a>, {day(s["captured"])}</p>' if url else ''

    def topic_pages(self, t):
        board = self.boards.get(t['board'], {'id': t['board'], 'name': 'Board'})
        posts, missing = t['posts'], t['missing']['count']
        pages = max(1, (len(posts) + PER_PAGE - 1) // PER_PAGE)
        for page in range(1, pages + 1):
            path = self.topic_path(t['id'], page)
            root = '../' * path.count('/')
            head = self.crumbs(root, board['id']).replace('</p>', f' › <a href="../../b/{board["id"]}.html">{esc(board["name"])}</a></p>')
            note = ''
            if missing:
                gone = f'{plural(missing, "post")} {"is" if missing == 1 else "are"} missing.'
                if not posts:
                    gone = f'{"The one post" if missing == 1 else f"All {missing} posts"} of this topic {"is" if missing == 1 else "are"} missing.'
                    gone += f' Started by {esc(t["author"])}, {when(t["date"])}.' if t['author'] else ''
                if not posts and t.get('address'):
                    gone += f' It was at {esc(t["address"])}'
                note = f'<p class="missing">{gone}</p>'
            pager = ''
            if pages > 1:
                pager = '<nav class="pages" aria-label="Pages">' + ''.join(
                    f'<a href="../../../{self.topic_path(t["id"], n)}"{" aria-current=page" if n == page else ""}>{n}</a>' for n in range(1, pages + 1)) + '</nav>'
            items, sources = [], {}
            for p in posts[(page - 1) * PER_PAGE: page * PER_PAGE]:
                s = p['source']
                atts = [self.attachment(a) for a in p['attachments'] if not a.get('inline')]
                inline = [a for a in p['attachments'] if a.get('inline') and a['file']]
                body = self.body(p['body'])
                listed = f'<ul class="files">{"".join(atts)}</ul>' if atts else ''
                if inline:
                    listed += '<p class="inlinefiles">' + ' '.join(
                        f'<a href="../../files/{esc(served(a["file"][6:]))}" download>{esc(a["name"])}</a> <small>{size(a["size"])}</small>' for a in inline) + '</p>'
                source = self.source(s)
                if self.compact:
                    if source:
                        sources[source] = None
                    source = ''
                items.append(f'<article class="post" id="p{p["id"]}"><header><b>{esc(p["author"])}</b><a href="#p{p["id"]}">{when(p["date"], True)}</a></header>'
                             f'<div><div class="body">{body}</div>{listed}{source}</div></article>')
            title = t['title'] + (f', page {page}' if page > 1 else '')
            count = f'<p class="quiet">{plural(len(posts), "post")} · times are UTC</p>' if posts else ''
            self.site.page(path, title, f'{head}<h1 class="topic">{esc(t["title"])}</h1>{count}{note}{pager}{"".join(items)}{"".join(sources)}{pager}')

    def add_search(self, t, doc):
        title = words(t['title'])
        rest = set()
        for p in t['posts']:
            rest |= words(html.unescape(re.sub(r'<[^>]+>', ' ', p['body'])))
            rest |= words(p['author'])
            for a in p['attachments']:
                rest |= words(a['name'])
        rest |= words(t['author'] or '')
        for w in sorted(title | rest):     # a fixed order, so two builds give the same files
            if w not in STOP:
                self.search.add(w, doc * 2 + (w in title))

    def build(self, docs):
        for name in self.names():
            t = load(os.path.join(self.src, 'topics', name))
            self.topic_pages(t)
            self.add_search(t, docs[(self.id, t['id'])])
        self.copy_files()
        self.board_pages()
        self.forum_page()

    def by_board(self):
        found = {}
        for t, v in self.topics.items():
            found.setdefault(v[0], []).append(t)
        return found

    def board_pages(self):
        of = self.by_board()
        for bid, board in self.boards.items():
            rows = sorted(((self.topics[t][3], t) for t in of.get(bid, ())), reverse=True)
            if not rows:
                continue
            pages = max(1, (len(rows) + PER_LIST - 1) // PER_LIST)
            for page in range(1, pages + 1):
                name = f'{bid}{"" if page == 1 else "-" + str(page)}.html'
                body = []
                for date, t in rows[(page - 1) * PER_LIST: page * PER_LIST]:
                    _, title, author, _, have, missing = self.topics[t]
                    count = f'{have} of {have + missing}' if missing else str(have)
                    body.append(f'<tr><th scope="row"><a href="../../{self.topic_path(t)}">{esc(title)}</a></th><td class="who">{esc(author)}</td><td class="date" data-date="{esc(date)}">{when(date)}</td><td class="n" data-unit="{"post" if have + missing == 1 else "posts"}">{count}</td></tr>')
                pager = ''
                if pages > 1:
                    pager = '<nav class="pages" aria-label="Pages">' + ''.join(
                        f'<a href="{bid}{"" if n == 1 else "-" + str(n)}.html"{" aria-current=page" if n == page else ""}>{n}</a>' for n in range(1, pages + 1)) + '</nav>'
                sort = ' aria-sort="descending"' if pages == 1 else ''
                head = '<button type="button" data-sort>Started</button>' if pages == 1 else 'Started'
                desc = f'<p>{esc(board["description"])}</p>' if board.get('description') else ''
                table = (f'<table class="topics"><thead><tr><th scope="col">Topic</th><th scope="col">Author</th><th scope="col"{sort}>{head}</th><th scope="col">Posts</th></tr></thead><tbody>{"".join(body)}</tbody></table>'
                        )
                self.site.page(f'{self.id}/b/{name}', board['name'], f'{self.crumbs("../../", bid)}<h1>{esc(board["name"])}</h1>{desc}<p class="quiet">{plural(len(rows), "topic")}, newest first</p>{pager}{table}{pager}', scripts=('forum.js',))

    def counts(self):
        v = self.topics.values()
        return len(self.topics), sum(x[4] for x in v), sum(x[5] for x in v)

    def span(self, rows):
        years = [x[3][:4] for x in rows if x[3]]
        if not years:
            return ''
        return min(years) if min(years) == max(years) else f'{min(years)} to {max(years)}'

    def forum_page(self):
        n, have, missing = self.counts()
        groups = {}
        for b in (b for b in self.boards.values() if b['id'] in self.used):
            groups.setdefault(b.get('category') or '', []).append(b)
        rows = []
        of = self.by_board()
        for cat, boards in groups.items():
            if cat and len(groups) > 1 and [b['name'] for b in boards] != [cat]:
                rows.append(f'<tr class="cat"><th colspan="4" scope="colgroup">{esc(cat)}</th></tr>')
            for b in boards:
                mine = [self.topics[t] for t in of[b['id']]]
                desc = f'<small>{esc(b["description"])}</small>' if b.get('description') else ''
                rows.append(f'<tr><th scope="row"><a href="b/{b["id"]}.html">{esc(b["name"])}</a>{desc}</th><td class="n" data-label="Topics">{len(mine):,}</td><td class="n" data-label="Posts">{sum(x[4] for x in mine):,}</td><td class="date">{self.span(mine)}</td></tr>')
        saved = f'{plural(have, "post")} saved'
        years = self.meta.get('years')
        stated = self.meta.get('stated')
        counted = ''
        if stated:
            d = stated['as_of']
            boards_sum = f'; the numbers on its boards added up to {stated["board_posts"]:,} posts' if stated.get('board_posts') not in (None, stated['posts']) else ''
            counted = f'<p class="quiet">On {day(d)} the front page of the forum counted {stated["topics"]:,} topics and {stated["posts"]:,} posts{boards_sum}.</p>'
        facts = [plural(n, 'topic'), saved, f'{years[0]} to {years[1]}' if years else '', self.meta.get('platform', '')]
        body = (f'{self.crumbs("../")}<h1>{esc(self.meta["name"])}</h1><p class="about">{esc(self.meta.get("about", ""))}</p>'
                f'<p class="quiet">{" · ".join(esc(f) for f in facts if f)} · was at {esc(self.meta["address"])}</p>{counted}'
                f'<table class="boards"><thead><tr><th scope="col">Board</th><th scope="col">Topics</th><th scope="col">Posts</th><th scope="col">Years</th></tr></thead><tbody>{"".join(rows)}</tbody></table>')
        self.site.page(f'{self.id}/index.html', self.meta['name'], body)


class Search:
    """(word, topic) pairs go to one scratch file per two-letter prefix, then each is turned into one script."""

    def __init__(self, tmp):
        self.tmp, self.buf, self.n = tmp, {}, 0

    def add(self, word, ref):
        self.buf.setdefault(shard(word), []).append(f'{word} {ref}\n')
        self.n += 1
        if self.n >= 500000:
            self.flush()

    def flush(self):
        for k, lines in self.buf.items():
            with open(os.path.join(self.tmp, k), 'a', encoding='utf-8') as f:
                f.writelines(lines)
        self.buf, self.n = {}, 0

    def finish(self, site, docs):
        self.flush()
        for key in sorted(os.listdir(self.tmp)):
            terms = {}
            with open(os.path.join(self.tmp, key), encoding='utf-8') as f:
                for line in f:
                    w, ref = line.split()
                    terms.setdefault(w, []).append(int(ref))
            out = {}
            for w, refs in terms.items():
                if len(refs) > 2000 and len(refs) > docs * 0.15:   # in nearly everything: only keep title hits
                    refs = [r for r in refs if r & 1]
                    w = '!' + w
                refs.sort()
                out[w] = [r - (refs[i - 1] if i else 0) for i, r in enumerate(refs)]
            site.write(f'search/s/{key}.js', f'S({json.dumps(key)},{json.dumps(out, separators=(",", ":"), ensure_ascii=False)})\n')


def web_address(url):
    return url if re.match(r'https?://[^\s"<>]+$', str(url)) else ''


def elsewhere(path):
    """Communities that others already saved: [{intro, communities: [{name, url, note, since, topics, counted}]}]."""
    if not path or not os.path.exists(path):
        return '', []
    out, entries = [], []
    for i, group in enumerate(load(path)):
        rows = []
        for c in group['communities']:
            url = web_address(c['url'])
            if not url:
                continue
            since = str(c.get('since') or '')[:4]
            number = lambda k: f'{c[k]:,}' if isinstance(c.get(k), int) else ''
            note = f'<small>{esc(c["note"])}</small>' if c.get('note') else ''
            counted = day(c['counted']) if c.get('counted') else ''
            rows.append(f'<tr><th scope="row"><a href="{esc(url)}">{esc(c["name"])}</a>{note}</th><td class="n" data-label="Topics">{number("topics")}</td>'
                        f'<td class="date since">{since}</td><td class="date counted">{counted}</td></tr>')
            entries.append((c['name'], url, c.get('note', '')))
        if rows:
            heading = '<h2 class="elsewhere">Kept elsewhere</h2>' if not out else ''
            out.append(f'{heading}<p>{esc(group.get("intro", ""))}</p><table class="boards kept"><thead><tr><th scope="col">Community</th><th scope="col">Topics</th><th scope="col">Since</th>'
                       f'<th scope="col">Counted</th></tr></thead><tbody>{"".join(rows)}</tbody></table>')
    return ''.join(out), entries


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--museum', required=True, help='museum checkout: its site/static gives the style')
    ap.add_argument('--out', required=True)
    ap.add_argument('--all', help='build every forum folder found in this folder')
    ap.add_argument('--elsewhere', help='list of communities kept elsewhere (default: DIR/elsewhere.json with --all)')
    ap.add_argument('forums', nargs='*')
    a = ap.parse_args()
    if a.all:
        a.forums += sorted(os.path.join(a.all, n) for n in os.listdir(a.all) if os.path.isfile(os.path.join(a.all, n, 'forum.json')))
        a.elsewhere = a.elsewhere or os.path.join(a.all, 'elsewhere.json')
    if not a.forums:
        sys.exit('no forum folder given or found')
    kept, others = elsewhere(a.elsewhere)
    marker = os.path.join(a.out, '.forum-build')
    if os.path.isdir(a.out) and os.listdir(a.out):
        if not os.path.exists(marker):
            sys.exit(f'{a.out} is not empty and was not made by this tool')
        shutil.rmtree(a.out)
    site = Site(a.out)
    site.write('.forum-build', '')
    static = os.path.join(a.museum, 'site', 'static')
    for n in ('site.css', 'archivo.woff2', 'archivo-LICENSE.txt', 'icon.svg'):
        shutil.copyfile(os.path.join(static, n), os.path.join(a.out, n))
    for n in ('forum.css', 'forum.js', 'search.js'):
        shutil.copyfile(os.path.join(HERE, 'static', n), os.path.join(a.out, n))
    with tempfile.TemporaryDirectory(dir=os.path.dirname(os.path.abspath(a.out))) as tmp:
        search = Search(tmp)
        forums = [ForumBuild(site, f, search) for f in a.forums]
        for f in forums:
            f.scan()
        # search numbers in date order, so a higher number is a newer topic
        order = sorted((v[3], f.id, t) for f in forums for t, v in f.topics.items())
        docs = {(fid, t): i for i, (_, fid, t) in enumerate(order)}
        by = {f.id: f for f in forums}
        total = len(order) + len(others)
        for start in range(0, total, DOCS_PER_FILE):
            chunk = []
            for _, fid, t in order[start:start + DOCS_PER_FILE]:
                f = by[fid]
                board, title, author, date, have, _ = f.topics[t]
                chunk.append([title, f.topic_path(t), author, day(date), have, f.meta['name'], f.boards.get(board, {}).get('name', '')])
            for i in range(max(start, len(order)), min(start + DOCS_PER_FILE, total)):
                name, url, note = others[i - len(order)]     # found by its name
                chunk.append([name, url, '', '', None, 'Kept elsewhere', note])
                for w in sorted(words(name)):
                    search.add(w, i * 2 + 1)
            n = start // DOCS_PER_FILE
            site.write(f'search/d/{n}.js', f'D({n},{json.dumps(chunk, separators=(",", ":"), ensure_ascii=False)})\n')
        for f in forums:
            f.build(docs)
        search.finish(site, len(docs) + len(others))
    rows = []
    for f in forums:
        n, have, missing = f.counts()
        years = f.meta.get('years')
        rows.append(f'<tr><th scope="row"><a href="{f.id}/index.html">{esc(f.meta["name"])}</a><small>{esc(f.meta.get("about", ""))}</small></th><td class="n" data-label="Topics">{n:,}</td><td class="n" data-label="Posts">{have:,}</td><td class="date">{f"{years[0]} to {years[1]}" if years else ""}</td></tr>')
    site.page('index.html', '', f'<h1>Forums</h1><p>Saved copies of forums that have closed.</p><table class="boards"><thead><tr><th scope="col">Forum</th><th scope="col">Topics</th><th scope="col">Posts</th><th scope="col">Years</th></tr></thead><tbody>{"".join(rows)}</tbody></table>{kept}')
    site.page('search/index.html', 'Search', '<h1>Search</h1><form class="bigsearch" role="search"><input type="search" name="q" id="q" placeholder="Words in a title, post, name or file" aria-label="Search the forums"></form>'
              '<p class="quiet" id="count" aria-live="polite"></p><noscript><p>Search needs JavaScript. The boards list every topic.</p></noscript><ul class="results" id="results"></ul><p><button type="button" class="btn" id="more" hidden>More</button></p>', scripts=('search.js',))
    print(f'{len(forums)} forum(s), {len(order)} topics -> {a.out}')


if __name__ == "__main__":
    main()
