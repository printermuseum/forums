#!/usr/bin/python3 -I
"""Fill the gaps of a dead phpBB 3 forum from the Wayback Machine.

usage: python3 -I fetch_wayback_phpbb.py DATADIR DOMAIN FORUMHOST [MANIFEST MANIFESTROOT PREFIX]

DATADIR/raw/ keeps the answers as they came, DATADIR/index.tsv says for each file
its address, capture time, size and sha256. Run it again to go on where it stopped.
One request every 4.5 s; it waits when the archive says it is busy or offline.
MANIFEST (path, sha256, size, web.archive.org address) adds files already in hand.
"""
import collections, hashlib, html, os, re, shutil, sys, time, urllib.error, urllib.parse as U, urllib.request

UA, GAP = 'file-archiver/1.0', 4.5
data, domain, forumhost = sys.argv[1], sys.argv[2], sys.argv[3]
RAW = os.path.join(data, 'raw'); INDEX = os.path.join(data, 'index.tsv'); os.makedirs(RAW, exist_ok=True)
last = [0.0]

def say(*a): print(time.strftime('%T'), *a, flush=True)

def offline(body): return b'Temporarily Offline' in body[:3000] or b'<title>429 Too Many' in body[:500]

def get(url, limit=40 << 20):
    """(final address, content type, bytes), or None when the archive has no answer for it."""
    for wait in (60, 120, 180, 300, 600, 600, 900, 900, 900, None):
        time.sleep(max(0, GAP - (time.time() - last[0])))
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=120) as r:
                body = r.read(limit + 1); last[0] = time.time()
                if len(body) > limit: say('too big, skipped', url); return None
                if not offline(body): return r.geturl(), r.headers.get('Content-Type', ''), body
                why = 'offline page'
        except urllib.error.HTTPError as e:
            last[0] = time.time()
            if e.code not in (429, 500, 502, 503, 504): say('no:', e.code, url); return None
            why = str(e.code)
        except Exception as e:
            last[0] = time.time(); why = type(e).__name__
        if wait is None: say('gave up (stopping):', why, url); sys.exit(4)
        say('busy:', why, '- waiting', wait, 's'); time.sleep(wait)

# ---- index of what we hold
have = {}  # original address -> row (the last one kept)
versions = {}  # (address, capture time) -> row
def load():
    if os.path.exists(INDEX):
        for line in open(INDEX, encoding='utf-8'):
            row = line.rstrip('\n').split('\t')
            if len(row) == 6 and row[0] != 'file': have[row[1]] = versions[row[1], row[2]] = row
def keep(name, url, ts, body, mime):
    with open(os.path.join(RAW, name), 'wb') as f: f.write(body)
    add([name, url, ts, str(len(body)), hashlib.sha256(body).hexdigest(), mime.split(';')[0]])
def add(row):
    new = not os.path.exists(INDEX)
    with open(INDEX, 'a', encoding='utf-8') as f:
        if new: f.write('file\turl\ttimestamp\tsize\tsha256\ttype\n')
        f.write('\t'.join(row) + '\n')
    have[row[1]] = versions[row[1], row[2]] = row

def is_challenge(body):
    head = body[:2000]
    return b'window.location.replace' in head and b'<title>Loading' in head

def sniff(body):
    if body[:3] == b'\xff\xd8\xff': return 'image/jpeg'
    if body[:8] == b'\x89PNG\r\n\x1a\n': return 'image/png'
    if body[:6] in (b'GIF87a', b'GIF89a'): return 'image/gif'
    h = body[:600].lstrip().lower()
    if h.startswith((b'<?xml', b'<!doctype', b'<html')) and b'<svg' not in h: return 'text/html'
    return 'application/octet-stream'

def files_in_hand():
    if len(sys.argv) < 7: return
    manifest, root, prefix = sys.argv[4:7]
    for line in open(manifest, encoding='utf-8'):
        p = line.rstrip('\n').split('\t')
        if len(p) < 4 or not p[0].startswith(prefix): continue
        m = re.match(r'https://web\.archive\.org/web/(\d+)id_/(.+)$', p[3])
        src = os.path.join(root, p[0])
        if not m or m[2] in have or not os.path.isfile(src) or 'avatar=' in m[2] or 'memberlist' in m[2]: continue
        body = open(src, 'rb').read()
        if not body or is_challenge(body) or offline(body): continue
        keep('hand-' + os.path.basename(src)[:150], m[2], m[1], body, sniff(body))

# ---- CDX
def cdx():
    path = os.path.join(data, 'cdx-full.txt')
    good = os.path.exists(path) and re.match(r'\d{14} ', open(path, errors='replace').read(20))
    if not good:
        q = f'https://web.archive.org/cdx/search/cdx?url={domain}&matchType=domain&fl=timestamp,original,statuscode,mimetype,digest,length'
        r = get(q)
        if not r or not re.match(rb'\d{14} ', r[2][:20]): say('CDX failed'); sys.exit(5)
        open(path, 'wb').write(r[2])
    rows = []
    for line in open(path, errors='replace'):
        p = line.split()
        if len(p) == 6: rows.append(dict(ts=p[0], url=p[1], code=p[2], mime=p[3], digest=p[4], length=int(p[5]) if p[5].isdigit() else 0))
    return rows

def parts(url):
    u = U.urlsplit(url); q = dict(U.parse_qsl(u.query.replace('&amp;', '&')))
    return u.hostname or '', u.path, q

def num(v):
    m = re.match(r'\d+', v or ''); return int(m[0]) if m else None

def stem(url):
    h, path, q = parts(url); q.pop('sid', None)
    s = re.sub(r'[^A-Za-z0-9]+', '_', path.strip('/') + '_' + '_'.join(f'{k}{v}' for k, v in sorted(q.items())))
    return s[:90] + '-' + hashlib.sha256(url.encode()).hexdigest()[:8]

def fetch_best(caps, check, label):
    """Try the captures of one thing, newest first, until one passes check()."""
    tried = 0
    for c in caps:   # newest first; stop at the first one already held
        if (c['url'], c['ts']) in versions:
            return open(os.path.join(RAW, versions[c['url'], c['ts']][0]), 'rb').read()
        key = c['ts'] + ' ' + c['url']
        if key in bad: continue
        if tried == 4: break
        tried += 1
        r = get(f"https://web.archive.org/web/{c['ts']}id_/{c['url']}")
        if r and not is_challenge(r[2]) and check(r[2]):
            m = re.search(r'/web/(\d+)id_/', r[0]); ts = m[1] if m else c['ts']
            url = r[0].split('id_/', 1)[1] if 'id_/' in r[0] else c['url']     # a redirect may change the session id
            if (url, ts) != (c['url'], c['ts']): bad.add(key); open(BAD, 'a').write(key + '\n')
            keep(stem(url) + '-' + ts, url, ts, r[2], sniff(r[2]))
            say('got', label, ts, len(r[2])); return r[2]
        bad.add(key); open(BAD, 'a').write(key + '\n')
        say('unusable', label, c['ts'])
    return None

BAD = os.path.join(data, 'unusable.txt')
bad = set(open(BAD).read().splitlines()) if os.path.exists(BAD) else set()

def post_ids(body):
    t = body.decode('utf-8', 'replace')
    return {int(x) for x in re.findall(r'<div id="p(\d+)" class="post[ "]', t)}

def is_topic(body): return bool(post_ids(body)) or b'class="postbody"' in body or b'<div class="author">' in body
def is_list(body): return b'viewtopic.php' in body or b'topiclist' in body or b'forumlink' in body
def is_index(body): return b'viewforum.php' in body and b'Total' in body
def is_file(body): return bool(body) and sniff(body) != 'text/html'

def main():
    load(); files_in_hand(); rows = cdx()
    say('captures known', len(rows), 'files in hand', len(have))
    pages, byp, prints, lists, index, files, feeds = (collections.defaultdict(list) for _ in range(7))
    for c in rows:
        if c['code'] != '200': continue
        host, path, q = parts(c['url']); path = re.sub(r'^/forum(?=/)', '', path)
        if path == '/viewtopic.php':
            t, p, start = num(q.get('t')), num(q.get('p')), num(q.get('start')) or 0
            if q.get('view') == 'print' and t: prints[(t, start)].append(c)
            elif t and not (p and 'start' not in q): pages[(t, start)].append(c)
            elif p: byp[p].append(c)
        elif path == '/viewforum.php' and num(q.get('f')): lists[(num(q['f']), num(q.get('start')) or 0)].append(c)
        elif path == '/index.php' or (path == '/' and (host == forumhost or '/forum/' in c['url'])): index['index'].append(c)
        elif path == '/download/file.php' and num(q.get('id')) and 'avatar' not in q: files[num(q['id'])].append(c)
        elif path == '/feed.php': feeds[(q.get('f'), q.get('t'))].append(c)
    for d in (pages, byp, prints, lists, index, files, feeds):
        for v in d.values(): v.sort(key=lambda c: c['ts'], reverse=True)
    say(f'topic pages {len(pages)} post-only {len(byp)} print {len(prints)} lists {len(lists)} attachments {len(files)} feeds {len(feeds)}')

    fetch_best(index['index'], is_index, 'index')
    for k, v in sorted(lists.items()): fetch_best(v, is_list, f'list f={k[0]} start={k[1]}')
    seen = set()
    for i, (k, v) in enumerate(sorted(pages.items())):
        body = fetch_best(v, is_topic, f'topic t={k[0]} start={k[1]} ({i + 1}/{len(pages)})')
        if body: seen |= post_ids(body)
    for k, v in sorted(feeds.items(), key=str):
        if any(c['url'] in have for c in v): continue
        body = fetch_best(v, lambda b: b'<entry>' in b, f'feed {k}')
    for p, row in list(have.items()):
        if '/feed.php' in p:
            seen |= {int(x) for x in re.findall(r'[?&;]p=(\d+)', open(os.path.join(RAW, row[0]), errors='replace').read())}
    for p, v in sorted(byp.items()):
        if p in seen: continue
        body = fetch_best(v, is_topic, f'post p={p}')
        if body: seen |= post_ids(body)
    for k, v in sorted(prints.items()):
        if k not in pages: fetch_best(v, is_topic, f'print t={k[0]} start={k[1]}')
    say('posts seen', len(seen))

    # the newest-posts feeds and the board lists changed over time: take every different version
    for kind, group, check in (('feed', feeds, lambda b: b'<entry>' in b), ('list', lists, is_list)):
        for k, v in sorted(group.items(), key=str):
            if kind == 'feed' and k != (None, None): continue
            digests = set()
            for c in v:
                if c['digest'] in digests: continue
                digests.add(c['digest'])
                fetch_best([c], check, f'{kind} {k} version {c["ts"]}')

    # attachments: full file first, thumbnail only if nothing else was kept
    held = {num(parts(u)[2].get('id')) for u, r in have.items() if '/download/file.php' in u and r[5] != 'text/html'}
    for i, v in sorted(files.items()):
        if i in held: continue
        v.sort(key=lambda c: ('t=1' in c['url'], c['mime'] == 'text/html', -int(c['ts'])))
        fetch_best(v, is_file, f'attachment {i}')

    # pictures inside posts
    pics = set()
    for u, row in list(have.items()):
        if '/viewtopic.php' in u or '/feed.php' in u:
            t = open(os.path.join(RAW, row[0]), errors='replace').read()
            body = ''.join(re.findall(r'<div class="content">(.*?)</div>\s*(?:<dl|<div|</div)', t, re.S) + re.findall(r'<content [^>]*><!\[CDATA\[(.*?)\]\]>', t, re.S))
            for src in re.findall(r'<img [^>]*\bsrc="([^"]+)"', body):
                src = U.urljoin(f'http://{forumhost}/', html.unescape(src))
                if '/images/smilies/' in src or '/download/file.php' in src or '/styles/' in src or not src.startswith(('http://', 'https://')): continue
                pics.add(src)
    say('pictures named in posts', len(pics))
    for src in sorted(pics):
        if src in have or ('pic ' + src) in bad: continue
        r = get('https://web.archive.org/web/2015id_/' + U.quote(src, safe=':/?&=%+,;@()!*~$#-._'))
        m = r and re.search(r'/web/(\d+)id_/', r[0])
        if r and m and sniff(r[2]).startswith('image/'):
            keep('pic-' + stem(src), src, m[1], r[2], sniff(r[2])); say('got picture', src[:100])
        else:
            bad.add('pic ' + src); open(BAD, 'a').write('pic ' + src + '\n')
    say('done')

main()
