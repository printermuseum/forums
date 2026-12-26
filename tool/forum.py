#!/usr/bin/python3 -I
"""One forum, from nothing to a folder of this repository.

  forum.py new ID ADDRESS [--live]   write the config: platform, host names, how many pages
  forum.py fetch ID                  save the pages (run again to go on, or to add new posts)
  forum.py read ID                   turn them into the common format
  forum.py check ID                  counts, what is missing, private data, broken links
  forum.py preview ID [PORT]         build the site and serve it on this computer only
  forum.py stage ID                  copy what may be published into this repository

Saved pages and working files stay in DATA/ID/ (--data, or FORUM_DATA; default: work/).
"""
import argparse, collections, functools, html, http.server, json, os, random, re, shutil, subprocess, sys, tempfile, time, urllib.parse as U

TOOL = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TOOL)
sys.path.insert(0, TOOL)
import forumlib as F
import live, readers, wayback
from readers import base


def die(text):
    sys.exit(text)


class Forum:
    def __init__(self, args, need_config=True):
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', args.id):
            die('the ID is a short name: small letters, digits and "-" (it becomes the folder and the address)')
        self.args, self.id = args, args.id
        self.root = os.path.abspath(args.data or os.environ.get('FORUM_DATA') or os.path.join(REPO, 'work'))
        self.data = os.path.join(self.root, self.id)
        self.config = os.path.join(self.data, 'config.json')
        if need_config:
            if not os.path.exists(self.config):
                die(f'no config for "{self.id}" yet. Start with: forum.py new {self.id} ADDRESS')
            with open(self.config, encoding='utf-8') as f:
                self.cfg = json.load(f)
            kinds = readers.platforms()
            if self.cfg.get('reader') not in kinds:
                die(f'"reader" in {self.config} must be one of: {", ".join(kinds)}')
            self.platform = kinds[self.cfg['reader']](self.cfg)

    def museum(self):
        path = os.path.abspath(self.args.museum or os.environ.get('MUSEUM') or os.path.join(REPO, '..', 'archives'))
        if not os.path.exists(os.path.join(path, 'site', 'static', 'site.css')):
            die(f'the site takes its style from the printermuseum/archives checkout; none at {path} (use --museum)')
        return path


# ---- new
def new(args):
    forum = Forum(args, need_config=False)
    if os.path.exists(forum.config):
        die(f'{forum.config} exists already. Edit it, or delete it to start again.')
    address = args.address if '://' in args.address else 'http://' + args.address
    u = U.urlsplit(address)
    path = re.sub(r'[^/]*\.(?:php|html?)$', '', u.path or '/')
    netloc = u.netloc.rsplit('@', 1)[-1].lower().removesuffix(':80')
    address = U.urlunsplit((u.scheme, netloc, path if path.endswith('/') else path + '/', '', ''))
    host = F.host(address)
    os.makedirs(forum.data, exist_ok=True)
    cfg = {'id': args.id, 'name': args.name or args.id, 'address': address, 'reader': args.platform or '', 'platform': '', 'route': 'live' if args.live else 'wayback',
           'domain': host, 'other_hosts': [], 'about': ''}
    kinds = readers.platforms()
    web = wayback.Web()
    pages = []      # (address, text) to look at
    rows = []
    if args.live:
        rp = live.robots(address)
        if not rp.allows(address):
            die('robots.txt does not allow a copy of this forum. Nothing was written.')
        r = web.get(address, patience=())
        if r:
            pages.append((address, r[2].decode('utf-8', 'replace')))
    else:
        if u.path not in ('', '/'):
            cfg['match'] = 'prefix'
            cfg['domain'] = host + path
        rows = wayback.cdx(web, forum.data, cfg)
        if not rows:
            die('the Wayback Machine has no captures of this address')
        good = [c for c in rows if c['code'] == '200' and 'html' in c['mime']]
        hosts = collections.Counter(F.host(c['url']) for c in good)
        print('host names with saved pages:', ', '.join(f'{h} ({n})' for h, n in hosts.most_common(6)))
        roots = [c for c in good if base.relative(c['url'], address) in ('', 'index.php')]
        cfg['other_hosts'] = sorted(h for h in hosts if h != host and h == 'www.' + host)
        # look at the front page and at a few other pages, the latest first
        look = sorted(roots, key=lambda c: c['ts'], reverse=True)[:3] + random.Random(1).sample(good, min(3, len(good)))
        for c in look:
            r = web.get(f"https://web.archive.org/web/{c['ts']}id_/{c['url']}")
            if r and not wayback.challenge(r[2]):
                pages.append((c['url'], r[2].decode('utf-8', 'replace')))
                if any(k.detect(pages[-1][1]) for k in kinds.values()):
                    break
    if not cfg['reader']:
        cfg['reader'] = next((key for _, text in pages for key, k in kinds.items() if k.detect(text)), '')
    if not cfg['reader']:
        die(f'the forum software is not one this tool reads ({", ".join(kinds)}). Look at a saved page; a new platform needs a module in tool/readers/. Nothing was written.')
    cfg['platform'] = kinds[cfg['reader']].name
    platform = kinds[cfg['reader']](cfg)
    if not args.name:
        m = next((m for _, text in pages for m in [re.search(r'<title>(.*?)</title>', text, re.S | re.I)] if m), None)
        if m:
            cfg['name'] = re.split(r'\s+(?:[-|•:]{1,2}|&bull;)\s+', html.unescape(m[1]).strip())[0][:60] or args.id
    with open(forum.config, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
        f.write('\n')
    print(f'platform: {cfg["platform"]}   name: {cfg["name"]}')
    if rows:
        found = wayback.group(rows, platform, cfg)
        total = sum(len(v) for k, v in found.items() if k not in ('post', 'print'))
        print('saved in the archive:', ', '.join(f'{len(v):,} {k}' for k, v in sorted(found.items())))
        print(f'about {total:,} requests, {total * wayback.GAP / 3600:.1f} hours')
    print(f'check "name" and write "about" (one or two sentences, facts only) in {forum.config}')
    print(f'next: forum.py fetch {args.id}')


def fetch(args):
    forum = Forum(args)
    job = live.Crawl if args.live or forum.cfg.get('route') == 'live' else wayback.Fetch
    job(forum.data, forum.cfg, forum.platform, args.limit).run()


def read(args):
    forum = Forum(args)
    reader = base.Reader(forum.data, forum.cfg, forum.platform)
    reader.read()
    r = reader.write()
    print(f'{r["topics"]:,} topics, {r["posts"]:,} posts, {r["missing_posts"]:,} posts missing, {r["files_held"]:,} files -> {reader.out}')
    print(f'next: forum.py check {args.id}')


# ---- check
def topics_of(folder):
    with os.scandir(os.path.join(folder, 'topics')) as it:
        for e in sorted(it, key=lambda e: e.name):
            if e.name.endswith('.json'):
                with open(e.path, encoding='utf-8') as f:
                    yield json.load(f)


PRIVATE = {
    'e-mail addresses': F._EMAIL,
    'phone numbers': re.compile(r'(?<![\w/.=,-])(?:\+1[ .-])?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?![\w/-])'),
    'session ids': re.compile(r'(?:\bsid|PHPSESSID)=[0-9a-f]{16,}', re.I),
}


def private_data(folder):
    """What should not be published, as (kind, where, words around it)."""
    found = []
    for t in topics_of(folder):
        for p in t['posts']:
            text = ' '.join([F.plain(p['body']), t['title'], p['author'], *(a['name'] + ' ' + a.get('caption', '') for a in p['attachments'])])
            for kind, rx in PRIVATE.items():
                for m in rx.finditer(text):
                    found.append((kind, f'topic {t["id"]} post {p["id"]}', text[max(0, m.start() - 30):m.end() + 30]))
            for url in re.findall(r'(?:href|src)="([^"]*)"', p['body']):
                if PRIVATE['session ids'].search(url):
                    found.append(('session ids', f'topic {t["id"]} post {p["id"]}', url[:90]))
    for root, _, names in os.walk(os.path.join(folder, 'files')):
        for n in names:
            path = os.path.join(root, n)
            with open(path, 'rb') as f:
                data = f.read()
            if data[:3] == b'\xff\xd8\xff' and F.strip_jpeg_metadata(data) != data:
                found.append(('picture metadata', os.path.relpath(path, folder), ''))
            if re.search(r'\.(txt|gcode|ini|cfg|h|py|scad|json|csv|log)$', n, re.I) and F._EMAIL.search(data.decode('utf-8', 'replace')):
                found.append(('e-mail addresses in a file', os.path.relpath(path, folder), ''))
    return found


def broken_links(site):
    bad, ids = [], {}
    for root, _, names in os.walk(site):
        for n in names:
            if not n.endswith('.html'):
                continue
            page = os.path.join(root, n)
            with open(page, encoding='utf-8') as f:
                text = f.read()
            for url in re.findall(r'(?:href|src|action)="([^"]*)"', text):
                url = html.unescape(url)
                if re.match(r'[a-z][a-z0-9+.-]*:', url, re.I):
                    continue
                path, _, anchor = url.partition('#')
                target = os.path.normpath(os.path.join(root, U.unquote(path.split('?')[0]))) if path else page
                if url.startswith('/') or not os.path.exists(target):
                    bad.append((os.path.relpath(page, site), url))
                elif anchor and anchor != 'main':
                    if target not in ids:
                        with open(target, encoding='utf-8') as f:
                            ids[target] = set(re.findall(r'id="([^"]+)"', f.read()))
                    if anchor not in ids[target]:
                        bad.append((os.path.relpath(page, site), url))
    return bad


def check(args):
    forum = Forum(args)
    folder = os.path.join(forum.data, 'forum')
    if not os.path.exists(os.path.join(folder, 'forum.json')):
        die(f'nothing read yet: forum.py read {args.id}')
    with open(os.path.join(folder, 'forum.json'), encoding='utf-8') as f:
        meta = json.load(f)
    boards = collections.defaultdict(lambda: [0, 0, 0])
    empty = complete = 0
    wayback_links = set()
    names = {b['id']: b['name'] for b in meta['boards']}
    with open(os.path.join(forum.data, 'missing.tsv'), 'w', encoding='utf-8') as out:
        out.write('topic\tboard\ttitle\tposts_held\tposts_missing\tknown_missing_post_ids\n')
        for t in topics_of(folder):
            have, gone = len(t['posts']), t['missing']['count']
            b = boards[t['board']]
            b[0] += 1
            b[1] += have
            b[2] += have + gone
            empty += not have
            complete += not gone
            if gone:
                out.write(f'{t["id"]}\t{names.get(t["board"], "")}\t{t["title"]}\t{have}\t{gone}\t{",".join(map(str, t["missing"]["ids"]))}\n')
            for p in t['posts']:
                wayback_links.update(u for u in [p['source'].get('archive'), *map(html.unescape, re.findall(r'href="(https://web\.archive\.org/web/[^"]+)"', p['body']))] if u)
    print(f'{"board":34} {"topics":>7} {"posts":>8} {"known":>8}')
    for bid, b in sorted(boards.items()):
        print(f'{names.get(bid, str(bid))[:34]:34} {b[0]:7,} {b[1]:8,} {b[2]:8,}')
    total = [sum(x) for x in zip(*boards.values())] or [0, 0, 0]
    print(f'{"all":34} {total[0]:7,} {total[1]:8,} {total[2]:8,}')
    stated = meta.get('stated')
    if stated:
        print(f'the forum itself counted {stated["topics"]:,} topics and {stated["posts"]:,} posts on {stated["as_of"]}')
    else:
        print('the forum\'s own count: none found')
    print(f'topics complete: {complete:,}; with no post at all: {empty:,}; list of gaps: {os.path.join(forum.data, "missing.tsv")}')

    found = private_data(folder)
    kinds = collections.Counter(k for k, _, _ in found)
    print('private data scan:', ', '.join(f'{n} {k}' for k, n in kinds.items()) or 'nothing found')
    with open(os.path.join(forum.data, 'private-data.tsv'), 'w', encoding='utf-8') as out:
        out.write(''.join(f'{k}\t{w}\t{c}\n' for k, w, c in found))
    for k, where, context in found[:8]:
        print(f'   {k}: {where}: {context}')

    with tempfile.TemporaryDirectory(dir=forum.data) as tmp:
        site = os.path.join(tmp, 'site')
        build_site(forum.museum(), site, [folder])
        bad = broken_links(site)
    print(f'broken links inside the site: {len(bad)}', *(f'\n   {p} -> {u}' for p, u in bad[:8]))

    sample = random.sample(sorted(wayback_links), min(args.links, len(wayback_links)))
    web, results = wayback.Web(), collections.Counter()
    for url in sample:
        r = web.get(url, patience=(60, 120))
        results['ok' if r else 'failed'] += 1
    if sample:
        print(f'links to the Wayback Machine: {results["ok"]} of {len(sample)} sampled answer ({len(wayback_links):,} in all)')


# ---- the site
def build_site(museum, out, folders):
    cmd = [sys.executable, '-I', os.path.join(TOOL, 'build.py'), '--museum', museum, '--out', out]
    if os.path.exists(os.path.join(REPO, 'elsewhere.json')):
        cmd += ['--elsewhere', os.path.join(REPO, 'elsewhere.json')]
    if subprocess.run(cmd + folders, stdout=subprocess.DEVNULL).returncode:
        die('the site did not build')


def preview(args):
    forum = Forum(args)
    mine = os.path.join(forum.data, 'forum')
    if not os.path.exists(os.path.join(mine, 'forum.json')):
        die(f'nothing read yet: forum.py read {args.id}')
    folders = {}
    for root in (REPO, forum.root):     # published forums, then the ones being worked on
        for name in sorted(os.listdir(root)):
            path = os.path.join(root, name) if root == REPO else os.path.join(root, name, 'forum')
            if os.path.exists(os.path.join(path, 'forum.json')):
                folders[name] = path
    out = os.path.abspath(args.out or os.path.join(forum.root, 'out'))
    build_site(forum.museum(), out, [folders[k] for k in sorted(folders)])
    print(f'built {len(folders)} forum(s) into {out}')
    if args.no_serve:
        return
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=out)
    with http.server.ThreadingHTTPServer(('127.0.0.1', args.port), handler) as server:
        print(f'http://127.0.0.1:{server.server_address[1]}/{args.id}/index.html   (Ctrl+C stops)', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


# ---- stage
def stage(args):
    forum = Forum(args)
    src, dest = os.path.join(forum.data, 'forum'), os.path.join(REPO, args.id)
    if not os.path.exists(os.path.join(src, 'forum.json')):
        die(f'nothing read yet: forum.py read {args.id}')
    found = [x for x in private_data(src) if x[0] != 'phone numbers']
    if found and not args.accept:
        die(f'not staged: {len(found)} things that should not be public (forum.py check {args.id}). Fix the reader, or --accept after looking at each.')
    os.makedirs(dest, exist_ok=True)
    for sub in ('topics', 'files'):
        if os.path.isdir(os.path.join(dest, sub)):
            shutil.rmtree(os.path.join(dest, sub))
    shutil.copy2(os.path.join(src, 'forum.json'), os.path.join(dest, 'forum.json'))
    for sub in ('topics', 'files'):
        if os.path.isdir(os.path.join(src, sub)):
            shutil.copytree(os.path.join(src, sub), os.path.join(dest, sub))
    readme_table()
    print(f'copied to {dest} and listed in README.md. Read the pages (forum.py preview {args.id}) before committing.')


def readme_table():
    readme = os.path.join(REPO, 'README.md')
    with open(readme, encoding='utf-8') as f:
        text = f.read()
    named = dict((folder, label) for label, folder in re.findall(r'^\| ([^|\n]+?) \| \[([a-z0-9-]+)\]\(', text, re.M))     # a label written by hand stays
    rows = []
    for name in sorted(os.listdir(REPO)):
        path = os.path.join(REPO, name, 'forum.json')
        if not os.path.exists(path):
            continue
        with open(path, encoding='utf-8') as f:
            meta = json.load(f)
        topics = posts = 0
        for t in topics_of(os.path.join(REPO, name)):
            topics, posts = topics + 1, posts + len(t['posts'])
        years = f'{meta["years"][0]} to {meta["years"][1]}' if meta.get('years') else ''
        rows.append((meta['name'].lower(), f'| {named.get(name, meta["name"])} | [{name}]({name}/) | {years} | {posts:,} posts in {topics:,} topics |'))
    table = '| Forum | Folder | Years | Saved |\n|---|---|---|---|\n' + ''.join(r + '\n' for _, r in sorted(rows))
    text = re.sub(r'\| Forum \| Folder \|[^\n]*\n(?:\|[^\n]*\n)*', lambda _: table, text, count=1)
    with open(readme, 'w', encoding='utf-8') as f:
        f.write(text)


def main():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--data', help='folder of the working data (default: FORUM_DATA, else work/)')
    common.add_argument('--museum', help='printermuseum/archives checkout (default: MUSEUM, else ../archives)')
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='command', required=True)
    for name, fn in (('new', new), ('fetch', fetch), ('read', read), ('check', check), ('preview', preview), ('stage', stage)):
        p = sub.add_parser(name, parents=[common])
        p.set_defaults(fn=fn)
        p.add_argument('id')
        if name == 'new':
            p.add_argument('address')
            p.add_argument('--platform', help='do not detect it')
            p.add_argument('--name')
        if name in ('new', 'fetch'):
            p.add_argument('--live', action='store_true', help='the forum is online and allows a copy')
        if name == 'fetch':
            p.add_argument('--limit', type=int, default=0, help='at most this many requests, for a first look')
        if name == 'check':
            p.add_argument('--links', type=int, default=10, help='Wayback links to try (0: none)')
        if name == 'preview':
            p.add_argument('port', nargs='?', type=int, default=0)
            p.add_argument('--out')
            p.add_argument('--no-serve', action='store_true')
        if name == 'stage':
            p.add_argument('--accept', action='store_true')
    args = ap.parse_args()
    try:
        args.fn(args)
    except wayback.Stopped as e:
        die(f'stopped: {e}')
    except KeyboardInterrupt:
        die('stopped by you; run the same command again to go on')


if __name__ == '__main__':
    main()
