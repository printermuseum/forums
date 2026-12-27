"""What the readers share: a small HTML tree, the allow-list cleaner, privacy rules and the writers.

All input is untrusted. Nothing here runs or fetches anything. Standard library only.
"""
import hashlib, html, json, os, re, shutil, urllib.parse as U
from html.parser import HTMLParser

VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr', 'param'}


class Node:
    __slots__ = ('tag', 'attrs', 'kids')

    def __init__(self, tag, attrs=None):
        self.tag, self.attrs, self.kids = tag, attrs or {}, []

    def cls(self):
        return (self.attrs.get('class') or '').split()

    def walk(self):
        stack = [self]
        while stack:
            n = stack.pop()
            yield n
            stack.extend(k for k in reversed(n.kids) if isinstance(k, Node))

    def find_all(self, tag=None, cls=None):
        return [n for n in self.walk() if (tag is None or n.tag == tag) and (cls is None or cls in n.cls())]

    def find(self, tag=None, cls=None):
        for n in self.walk():
            if n is not self and (tag is None or n.tag == tag) and (cls is None or cls in n.cls()):
                return n
        return None

    def text(self):
        out, stack = [], [self]
        while stack:
            n = stack.pop()
            if isinstance(n, str):
                out.append(n)
            elif n.tag not in ('script', 'style'):
                if n.tag == 'br':
                    out.append('\n')
                stack.extend(reversed(n.kids))
        return ''.join(out)


class _Tree(HTMLParser):
    CLOSES = {'li': {'li'}, 'p': {'p'}, 'dt': {'dt', 'dd'}, 'dd': {'dt', 'dd'}, 'tr': {'tr'}, 'td': {'td', 'th'}, 'th': {'td', 'th'}}
    STOP = {'ul', 'ol', 'div', 'dl', 'table', 'blockquote', 'root'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node('root')
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        closes = self.CLOSES.get(tag)
        if closes:
            for i in range(len(self.stack) - 1, 0, -1):
                if self.stack[i].tag in closes:
                    del self.stack[i:]
                    break
                if self.stack[i].tag in self.STOP:
                    break
        node = Node(tag, {k: (v or '') for k, v in attrs})
        self.stack[-1].kids.append(node)
        if tag not in VOID and len(self.stack) < 200:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].kids.append(Node(tag, {k: (v or '') for k, v in attrs}))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        self.stack[-1].kids.append(data)


def parse(source):
    t = _Tree()
    try:
        t.feed(source)
        t.close()
    except Exception:   # a broken page gives what was read so far
        pass
    return t.root


# ---- privacy
_EMAIL = re.compile(r'(?<![\w.+-])[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![\w-])')
_SPELLED = re.compile(r'(?<![\w.+-])[\w.+-]{2,}\s*[\[({<]\s*at\s*[\])}>]\s*[\w-]+(?:\s*(?:[\[({<]\s*dot\s*[\])}>]|\.)\s*[\w-]+)+', re.I)
_SPELLED2 = re.compile(r'(?<![\w.+-])[\w.+-]{2,}\s+at\s+(?:gmail|yahoo|hotmail|outlook|aol|comcast)\s+dot\s+com\b', re.I)
_IP = re.compile(r'(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])')
removed = {'e-mail addresses': 0, 'public IP addresses': 0, 'signatures': 0, 'session ids': 0}


def scrub(text):
    """Take e-mail addresses (and public IP addresses) out of post text."""
    for rx in (_EMAIL, _SPELLED, _SPELLED2):
        text, n = rx.subn('[e-mail removed]', text)
        removed['e-mail addresses'] += n

    def ip(m):
        a = [int(x) for x in m[0].split('.')]
        if a[0] in (0, 10, 127, 255) or a[:2] == [192, 168] or (a[0] == 172 and 16 <= a[1] < 32):
            return m[0]
        removed['public IP addresses'] += 1
        return '[IP address removed]'
    return _IP.sub(ip, text)


def has_email(text):
    return bool(_EMAIL.search(text))


# ---- links
_SESSION = re.compile(r'^(sid|phpsessid|s|sessionid|session_id|phorum_session\w*)$', re.I)


def clean_url(url):
    """An http(s) address without session ids, or None."""
    url = ''.join(c for c in (url or '').strip() if c > ' ')
    try:
        u = U.urlsplit(url)
        if u.scheme.lower() not in ('http', 'https') or not u.hostname or u.username or u.password:
            return None
        q = u.query
        if q:
            keep = []
            for part in q.split('&'):
                name = part.split('=', 1)[0]
                if _SESSION.match(name) and not (name == 's' and len(part) < 30):
                    removed['session ids'] += 1
                else:
                    keep.append(part)
            q = '&'.join(keep)
        out = U.urlunsplit((u.scheme.lower(), u.netloc, u.path, q, u.fragment))
    except ValueError:
        return None
    if has_email(U.unquote(out)):
        removed['e-mail addresses'] += 1
        return None
    return out


def join(base, url):
    """The address a link leads to; '' for one that is no address, such as http://[img]x."""
    try:
        return U.urljoin(base, url)
    except ValueError:
        return ''


def split(url):
    """The parts of an address; all empty for one that is no address."""
    try:
        return U.urlsplit(url)
    except ValueError:
        return U.urlsplit('')


def host(url):
    return (split(url).hostname or '').removeprefix('www.')


# ---- the cleaner
DROP = {'script', 'style', 'noscript', 'template', 'object', 'applet', 'form', 'select', 'textarea', 'button', 'input', 'head', 'title', 'meta', 'link', 'svg', 'math'}
SIMPLE = {'p': 'p', 'ul': 'ul', 'ol': 'ol', 'li': 'li', 'b': 'strong', 'strong': 'strong', 'i': 'em', 'em': 'em', 's': 's', 'strike': 's', 'del': 's', 'sub': 'sub', 'sup': 'sup', 'u': 'u', 'code': 'code', 'tt': 'code'}
BLOCK = {'p', 'ul', 'ol', 'blockquote', 'pre'}


class Cleaner:
    """Turn a post body into the allow-list HTML of FORMAT.md.

    base     address the body was served at (for relative links)
    on_link  (url) -> None to keep it as it is, (new_href,), (None,) to drop the link,
             or (None, address) to show the address as words
    on_image (url, alt) -> ('src', path) | ('link', url) | ('text', text) | ('drop',)
    """

    def __init__(self, base, on_link=None, on_image=None):
        self.base, self.on_link, self.on_image = base, on_link, on_image

    def __call__(self, node):
        out = self.kids(node, False, 0)
        out = re.sub(r' *<br> *', '<br>', out)
        out = re.sub(r'(?:\s*<br>){3,}', '<br><br>', out)
        out = re.sub(r'\s*(?:<br>\s*)*(</?(?:blockquote|ul|ol|li|pre|p)\b[^>]*>)\s*(?:<br>\s*)*', r'\1', out)
        out = re.sub(r'^(?:\s|<br>)+|(?:\s|<br>)+$', '', out)
        return out

    def url(self, raw):
        try:
            return clean_url(U.urljoin(self.base, (raw or '').strip()))
        except ValueError:
            return None

    def kids(self, node, pre, depth):
        return ''.join(self.one(k, pre, depth) for k in node.kids)

    def one(self, n, pre, depth):
        if isinstance(n, str):
            t = scrub(n)
            if not pre:
                t = re.sub(r'[ \t\r\n\f]+', ' ', t)
            return html.escape(t, quote=False)
        tag, cls = n.tag, n.cls()
        if tag in DROP or depth > 60 or 'signature' in cls or 'message-options' in cls:
            return ''
        d = depth + 1
        if tag == 'br':
            return '\n' if pre else '<br>'
        if tag == 'a':
            return self.anchor(n, pre, d)
        if tag == 'img':
            return self.image(n)
        if tag in ('iframe', 'embed', 'video', 'audio', 'source'):
            u = self.url(n.attrs.get('src'))
            return f'<a href="{html.escape(u)}">embedded media on {html.escape(host(u))}</a>' if u else self.kids(n, pre, d)
        if tag == 'blockquote':
            return self.quote(n, d)
        if tag == 'pre':
            return f'<pre><code>{self.code_text(n)}</code></pre>'
        if tag == 'dl' and 'codebox' in cls:
            code = n.find('code') or n.find('dd')
            return f'<pre><code>{self.code_text(code)}</code></pre>' if code else ''
        if tag == 'span':
            inner, style = self.kids(n, pre, d), n.attrs.get('style', '').replace(' ', '').lower()
            if inner.strip():
                if 'font-weight:bold' in style:
                    inner = f'<strong>{inner}</strong>'
                if 'font-style:italic' in style:
                    inner = f'<em>{inner}</em>'
                if 'line-through' in style:
                    inner = f'<s>{inner}</s>'
            return inner
        inner = self.kids(n, pre, d)
        if tag in SIMPLE:
            name = SIMPLE[tag]
            if name == 'li':
                return f'<li>{inner}</li>'
            return f'<{name}>{inner}</{name}>' if inner.strip() else inner
        if tag in ('div', 'tr', 'table', 'dt', 'dd', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr'):
            return inner + '<br>' if inner.strip() else inner
        if tag in ('td', 'th'):
            return inner + ' '
        return inner

    def code_text(self, node):
        t = node.text().replace('\xa0', ' ').strip('\n')
        return html.escape(scrub(t), quote=False)

    def quote(self, n, depth):
        # phpBB: <blockquote><div><cite>NAME wrote:</cite>text  |  Phorum: <blockquote>Quote<div><strong>NAME</strong><br />text
        body = n
        inner_divs = [k for k in n.kids if isinstance(k, Node) and k.tag == 'div']
        if inner_divs:
            body = inner_divs[0]
        author, kids = n.attrs.get('data-author') or None, list(body.kids)
        if 'data-author' in n.attrs:     # set by a reader that found the name itself
            body, kids = n, list(n.kids)
        first = next((i for i, k in enumerate(kids) if not (isinstance(k, str) and not k.strip())), None)
        if first is not None and isinstance(kids[first], Node):
            f = kids[first]
            phorum = 'bbcode' in n.cls() and f.tag == 'strong'
            if f.tag == 'cite' or phorum:
                author = re.sub(r'\s*wrote:\s*$', '', f.text()).strip()
                del kids[first]
        holder = Node('div')
        holder.kids = kids
        text = self.kids(holder, False, depth)
        text = re.sub(r'^(?:\s|<br>)+|(?:\s|<br>)+$', '', text)
        if not text and not author:
            return ''
        cite = f'<cite>{html.escape(scrub(author), quote=False)} wrote:</cite>' if author else ''
        return f'<blockquote>{cite}{text}</blockquote>'

    def anchor(self, n, pre, depth):
        inner = self.kids(n, pre, depth)
        href = (n.attrs.get('href') or '').strip()
        if href.lower().startswith('mailto:'):
            removed['e-mail addresses'] += 1
            return inner if not has_email(n.text()) else '[e-mail removed]'
        if href.startswith('#'):
            return inner
        u = self.url(href) if href else None
        if not u:
            return inner
        if re.match(r'\s*(?:https?://|www\.)', n.text()):     # a bare address as link text may carry a session id
            inner = re.sub(r'([?&;]|&amp;)(?:sid|PHPSESSID)=[0-9a-fA-F]+', '', inner)
        if self.on_link:
            r = self.on_link(u)
            if r is not None:
                u = r[0]
                if not u and len(r) > 1:     # no copy to link to: say where it was
                    was = html.escape(scrub(r[1]), quote=False)
                    return inner if html.escape(r[1], quote=False) in inner or re.match(r'\s*(?:https?://|www\.)', n.text()) else f'{inner} ({was})'

        if not u:
            return inner
        if not inner.strip():
            inner = html.escape(host(u) if u.startswith('http') else 'link', quote=False)
        inner = re.sub(r'</?a\b[^>]*>', '', inner)      # a linked picture or video we do not hold: one link, not two
        return f'<a href="{html.escape(u)}">{inner}</a>'

    def image(self, n):
        alt = scrub(n.attrs.get('alt', '')).strip()
        src = (n.attrs.get('src') or '').strip()
        u = self.url(src)
        r = self.on_image(u, alt) if (u and self.on_image) else (('link', u) if u else ('drop',))
        if r[0] == 'src':
            return f'<img src="{html.escape(r[1])}" alt="{html.escape(alt or "picture")}" loading="lazy">'
        if r[0] == 'link' and r[1]:
            return f'<a href="{html.escape(r[1])}">picture on {html.escape(host(r[1]))}</a>'
        if r[0] == 'text':
            return html.escape(r[1], quote=False)
        return ''


def plain(body_html):
    """The words of cleaned HTML, for search and for comparing two copies of a post."""
    t = re.sub(r'<br>|</(?:p|li|blockquote|pre|cite)>', ' ', body_html)
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', '', t))).strip()


# ---- files and writers
def safe_name(name):
    name = os.path.basename(str(name).replace('\\', '/'))
    name = re.sub(r'[^A-Za-z0-9._+-]+', '_', name).strip('._')
    return scrub(name)[-80:] or 'file'


def image_kind(path):
    with open(path, 'rb') as f:
        h = f.read(16)
    if h[:3] == b'\xff\xd8\xff':
        return 'jpg'
    if h[:8] == b'\x89PNG\r\n\x1a\n':
        return 'png'
    if h[:6] in (b'GIF87a', b'GIF89a'):
        return 'gif'
    if h[:4] == b'RIFF' and h[8:12] == b'WEBP':
        return 'webp'
    return None


def strip_jpeg_metadata(data):
    """Drop EXIF, XMP, IPTC and comments from a JPEG (camera serials, places), keeping the turn of the picture."""
    if data[:3] != b'\xff\xd8\xff':
        return data
    out, i, turn = [b'\xff\xd8'], 2, None
    while i + 4 <= len(data) and data[i] == 0xff:
        m = data[i + 1]
        if m == 0xda:
            break
        n = int.from_bytes(data[i + 2:i + 4], 'big')
        seg = data[i:i + 2 + n]
        if m == 0xe1 and seg[4:10] == b'Exif\0\0':
            t = seg[10:]
            order = 'little' if t[:2] == b'II' else 'big'
            off = int.from_bytes(t[4:8], order)
            for k in range(int.from_bytes(t[off:off + 2], order)):
                e = t[off + 2 + 12 * k:off + 14 + 12 * k]
                if len(e) == 12 and int.from_bytes(e[:2], order) == 0x112:
                    turn = int.from_bytes(e[8:10], order)
        if not (m in (0xe1, 0xed, 0xfe)):
            out.append(seg)
        i += 2 + n
    if turn and 1 < turn <= 8:
        tiff = b'II*\0\x08\0\0\0\x01\0\x12\x01\x03\0\x01\0\0\0' + turn.to_bytes(2, 'little') + b'\0\0\0\0\0\0'
        out.insert(1, b'\xff\xe1' + (len(tiff) + 8).to_bytes(2, 'big') + b'Exif\0\0' + tiff)
    return b''.join(out) + data[i:]


def put_file(forum_dir, src, name, data=None):
    """Copy a file in hand into forum_dir/files/ under its content hash. Returns (relative path, size)."""
    if data is None:
        with open(src, 'rb') as f:
            data = f.read()
    data = strip_jpeg_metadata(data)
    name = safe_name(name)
    rel = f'files/{hashlib.sha256(data).hexdigest()[:12]}/{name}'
    path = os.path.join(forum_dir, rel)
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)
    return rel, len(data)


def write_json(path, value):
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=1)
        f.write('\n')


def reset_output(forum_dir):
    """Remove what an earlier run of a reader wrote, and nothing else."""
    for sub in ('topics', 'files'):
        p = os.path.join(forum_dir, sub)
        if os.path.isdir(p):
            shutil.rmtree(p)
    os.makedirs(os.path.join(forum_dir, 'topics'), exist_ok=True)
