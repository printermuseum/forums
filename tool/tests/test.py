#!/usr/bin/python3 -I
"""Cleaning, merging and the Phorum reader on made-up pages.  python3 -I tests/test.py"""
import gzip, json, os, re, subprocess, sys, tempfile, unittest

TOOL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TOOL)
import forumlib as F
from readers import base


def clean(source, **kw):
    return F.Cleaner('http://forum.example.org/', **kw)(F.parse(source))


class Cleaning(unittest.TestCase):
    def test_script_and_style_go_with_their_text(self):
        self.assertEqual(clean('a<script>alert(1)</script><style>x{}</style>b'), 'ab')

    def test_event_handlers_and_unknown_attributes(self):
        out = clean('<p onclick="x()" style="x" class="y">hi <b onmouseover=z>there</b></p><div onload=1>ok</div>')
        self.assertEqual(out, '<p>hi <strong>there</strong></p>ok')

    def test_bad_link_schemes(self):
        for href in ('javascript:alert(1)', 'JAVA\tSCRIPT:alert(1)', ' javascript:x', 'data:text/html,x', 'vbscript:x', 'file:///etc/passwd'):
            self.assertNotIn('<a', clean(f'<a href="{href}">x</a>'), href)

    def test_broken_addresses_do_not_stop_a_run(self):
        for bad in ('http://[img]http://e.org/a.jpg', 'http://[x', '//[b]a.jpg'):
            self.assertEqual(F.join('http://forum.example.org/t/1', bad), '', bad)
            self.assertEqual(F.host(bad), '', bad)
            self.assertNotIn('[', clean(f'<img src="{bad}">'), bad)

    def test_no_markup_from_text_or_attributes(self):
        out = clean('&lt;script&gt;x&lt;/script&gt; <a href=\'http://e.org/"><script>\'>y</a>')
        self.assertNotIn('<script', out)

    def test_remote_pictures_become_links(self):
        out = clean('<img src="http://tracker.example.com/p.gif" onerror="x">')
        self.assertEqual(out, '<a href="http://tracker.example.com/p.gif">picture on tracker.example.com</a>')

    def test_frames_become_links(self):
        self.assertNotIn('<iframe', clean('<iframe src="http://www.youtube.com/embed/x"></iframe>'))

    def test_email_in_text_and_mailto(self):
        out = clean('write to Some.One+x@mail.example.co.uk or <a href="mailto:a@b.com">mail me</a> or bob [at] site [dot] com or joe at gmail dot com')
        self.assertNotIn('@', out)
        for bit in ('Some.One', 'mailto', 'site [dot]', 'gmail'):
            self.assertNotIn(bit, out)

    def test_email_in_code_and_address(self):
        self.assertNotIn('a@b.com', clean('<pre>a@b.com</pre>'))
        self.assertNotIn('a%40b.com', clean('<a href="http://e.org/?m=a%40b.com">x</a>'))

    def test_session_ids(self):
        out = clean('<a href="./viewtopic.php?t=1&amp;sid=0123456789abcdef0123456789abcdef">t</a> '
                    '<a href="http://e.org/a?PHPSESSID=abc&x=1">http://e.org/a?PHPSESSID=abc&x=1</a>')
        self.assertNotIn('sid=', out.lower())
        self.assertNotIn('PHPSESSID', out)
        self.assertIn('x=1', out)

    def test_versions_are_not_addresses(self):
        self.assertEqual(clean('pi at 192.168.1.20'), 'pi at 192.168.1.20')
        self.assertIn('removed', clean('my server 81.2.69.142'))

    def test_quote_and_code(self):
        out = clean('<blockquote><div><cite>Ann wrote:</cite>hi</div></blockquote><dl class="codebox"><dt>Code: <a href="#">Select all</a></dt><dd><code>G1 X1<br />G28</code></dd></dl>')
        self.assertEqual(out, '<blockquote><cite>Ann wrote:</cite>hi</blockquote><pre><code>G1 X1\nG28</code></pre>')

    def test_signature_block_goes(self):
        self.assertEqual(clean('a<div class="signature">my sig</div>'), 'a')


def copy_of(via, ts, text, atts=()):
    return {'id': 1, 'via': via, 'ts': ts, 'words': len(text.split()), 'atts': [{'id': i} for i in atts], 'date': None, 'text': text}


class Merging(unittest.TestCase):
    def test_longer_feed_beats_short_page(self):
        self.assertEqual(base.merge(copy_of('page', '2', 'one two'), copy_of('feed', '3', 'one two ' * 20))['via'], 'feed')

    def test_page_wins_a_tie(self):
        self.assertEqual(base.merge(copy_of('feed', '3', 'a b c'), copy_of('page', '2', 'a b c'))['via'], 'page')

    def test_later_edit_wins_unless_cut(self):
        self.assertEqual(base.merge(copy_of('page', '2', 'a b c d'), copy_of('page', '3', 'a b c e'))['ts'], '3')
        self.assertEqual(base.merge(copy_of('page', '3', 'gone'), copy_of('page', '2', 'a b c d e f'))['ts'], '2')

    def test_attachments_are_joined(self):
        m = base.merge(copy_of('page', '2', 'a', [1]), copy_of('feed', '3', 'a', [1, 2]))
        self.assertEqual([a['id'] for a in m['atts']], [1, 2])


class WaybackLinks(unittest.TestCase):
    def test_exact_capture_in_the_link_and_no_link_without_one(self):
        site = 'http://forum.example.org/'
        sid = '0123456789abcdef0123456789abcdef'
        url = f'{site}viewtopic.php?f=1&t=5&sid={sid}'
        other = f'{site}viewforum.php?f=9&sid={sid}'
        page = f'''<h2><a href="./viewtopic.php?f=1&amp;t=5">Belts</a></h2>
<div id="p7" class="post bg2"><p class="author">by <strong>Ann</strong> &raquo; Tue Dec 10, 2013 2:00 am</p>
<div class="content"><a href="./viewforum.php?f=9">board nine</a>, <a href="./faq.php?sid={sid}">the rules</a></div>
<dl class="attachbox"><dt>Attachments</dt><dd><dl class="file"><dt><a href="./download/file.php?id=462">a.stl</a></dt><dd>(1 KiB)</dd></dl></dd></dl></div>'''
        listing = '''<ul><li class="row"><dl><dt><a href="./viewtopic.php?f=1&amp;t=6" class="topictitle">Lost</a><br />by Bo &raquo; Tue Dec 10, 2013 2:00 am</dt>
<dd class="posts">2 <dfn>Replies</dfn></dd></dl></li></ul>'''
        with tempfile.TemporaryDirectory() as d:
            os.mkdir(f'{d}/raw')
            rows = 'file\turl\ttimestamp\tsize\tsha256\ttype\n'
            for name, address, ts, text in (('a', url, '20160704001739', page), ('b', f'{site}viewforum.php?f=1', '20160101000000', listing)):
                with open(f'{d}/raw/{name}', 'w') as f:
                    f.write(text)
                rows += f'{name}\t{address}\t{ts}\t1\t-\ttext/html\n'
            with open(f'{d}/index.tsv', 'w') as f:
                f.write(rows)
            with open(f'{d}/cdx-full.txt', 'w') as f:
                f.write(f'20150101000000 {other} 200 text/html X 1\n')
            os.rename(f'{d}/raw', f'{d}/x/raw') if os.makedirs(f'{d}/x') is None else None
            os.rename(f'{d}/index.tsv', f'{d}/x/index.tsv')
            os.rename(f'{d}/cdx-full.txt', f'{d}/x/cdx-full.txt')
            with open(f'{d}/x/config.json', 'w') as f:
                json.dump({'id': 'x', 'name': 'X', 'address': site, 'reader': 'phpbb'}, f)
            museum = f'{d}/museum/site/static'
            os.makedirs(museum)
            for n in ('site.css', 'archivo.woff2', 'archivo-LICENSE.txt', 'icon.svg'):
                open(f'{museum}/{n}', 'w').close()
            for cmd in ([f'{TOOL}/forum.py', 'read', 'x', '--data', d], [f'{TOOL}/build.py', '--museum', f'{d}/museum', '--out', f'{d}/out', f'{d}/x/forum']):
                subprocess.run([sys.executable, '-I', *cmd], check=True, capture_output=True)
            with open(f'{d}/out/x/t/0/5.html') as f:
                topic = f.read()
            with open(f'{d}/out/x/t/0/6.html') as f:
                lost = f.read()
        hrefs = re.findall(r'href="([^"]*)"', topic)
        self.assertIn(f'https://web.archive.org/web/20160704001739/{url}'.replace('&', '&amp;'), hrefs)
        self.assertIn(f'https://web.archive.org/web/20150101000000/{other}'.replace('&', '&amp;'), hrefs)
        self.assertNotIn('sid', re.sub(r'<[^>]+>', '', topic))
        self.assertFalse([h for h in hrefs if 'file.php' in h or 'faq.php' in h or '/web/2016/' in h])
        self.assertIn(f'{site}download/file.php?id=462', topic)
        self.assertIn(f'the rules ({site}faq.php)', topic)
        self.assertNotIn('web.archive.org', lost)
        self.assertIn(f'It was at {site}viewtopic.php?f=1&amp;t=6', lost)


class Phorum(unittest.TestCase):
    def test_reader_on_a_made_up_topic(self):
        site = 'https://forum.example.org/forum/'
        msg = lambda m, who, body: f'''<a name="msg-{m}"></a><div class="message"><div class="generic"><table><tr><td><div class="message-author icon-user"><a href="{site}profile.php?1,5">{who}</a></div>
<small><strong><a href="{site}read.php?1,10,{m}#msg-{m}">Re: Belts</a></strong><br />July 09, 2014 01:05PM</small></td><td class="message-user-info">Registered: 1 year ago<br />IP: 81.2.69.142</td></tr></table></div>
<div class="message-body">{body}<div class="message-options"><a href="x">Reply</a></div></div></div>'''
        page = '<html><body><div id="phorum">' + msg(10, 'Ann', 'First<br />\n<br />\nme@example.org') + msg(11, 'Bo', '<blockquote class="bbcode">Quote<div><strong>Ann</strong><br />\nFirst</div></blockquote>Yes<br />\n<br />\n--<br />\nmy signature') + '</div></body></html>'
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(f'{d}/x/warc')
            http = b'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\n' + page.encode()
            head = f'WARC/1.0\r\nWARC-Type: response\r\nWARC-Date: 2026-12-26T00:00:00Z\r\nWARC-Target-URI: <{site}read.php?1,10>\r\nContent-Length: {len(http)}\r\n\r\n'.encode()
            with gzip.open(f'{d}/x/warc/a.warc.gz', 'wb') as f:
                f.write(head + http + b'\r\n\r\n')
            with open(f'{d}/x/config.json', 'w') as f:
                json.dump({'id': 'x', 'name': 'X', 'address': site, 'reader': 'phorum'}, f)
            subprocess.run([sys.executable, '-I', f'{TOOL}/forum.py', 'read', 'x', '--data', d], check=True, capture_output=True)
            with open(f'{d}/x/forum/topics/10.json') as f:
                t = json.load(f)
        self.assertEqual(t['title'], 'Belts')
        self.assertEqual([p['author'] for p in t['posts']], ['Ann', 'Bo'])
        self.assertEqual(t['posts'][0]['date'], '2014-07-09T13:05:00')
        text = json.dumps(t)
        for gone in ('me@example.org', '81.2.69.142', 'my signature', 'Registered', 'profile.php', 'Reply</a>'):
            self.assertNotIn(gone, text)
        self.assertIn('<blockquote><cite>Ann wrote:</cite>First</blockquote>Yes', t['posts'][1]['body'])


if __name__ == '__main__':
    unittest.main()
