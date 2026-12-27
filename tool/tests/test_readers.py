"""Each reader on a small made-up forum with the markup of its platform: python3 -I tool/tests/test_readers.py"""
import json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.dirname(HERE)
sys.path.insert(0, TOOL)
import readers
from readers import base

SITE = 'http://forum.example.org/'
PAGES = {
    'vbulletin5': [('forum', 'index.html'), ('forum/machines/delta/page2', 'board.html'), ('forum/machines/delta/5-belt?p=11', 'topic.html')],
    'invision4': [('', 'index.html'), ('forum/2-delta/page/2/', 'board.html'), ('topic/5-belt/?do=findComment&comment=11', 'topic.html')],
    'xenforo2': [('', 'index.html'), ('forums/delta.2/page-2', 'board.html'), ('threads/belt.5/post-11', 'topic.html')],
    'punbb': [('', 'index.html'), ('forum/2/delta/page/2/', 'board.html'), ('post/11/', 'topic.html'), ('viewtopic.php?pid=42', 'flux.html')],
    'smf': [('index.php', 'index.html'), ('index.php?board=2.0', 'board.html'), ('index.php?topic=5.0', 'topic.html')],
    'vbulletin': [('showthread.php/5-Belt-tension?s=0123456789abcdef0123456789abcdef', 'topic.html')],
    'xenforo': [('index.php?threads/belt-tension.5/', 'topic.html')],
    'invision': [('index.php?/topic/5-belt-tension/', 'topic.html')],
    'discourse': [('t/belt-tension/5', 'topic.html'), ('t/nozzle/7', 'crawler.html')],
}


def forum(key, folder, pages=None):
    """A data folder holding the fixture pages of one platform, read by forum.py."""
    data = os.path.join(folder, key)
    os.makedirs(os.path.join(data, 'raw'))
    with open(os.path.join(data, 'index.tsv'), 'w') as index:
        index.write('file\turl\tts\tsize\tsha\tmime\n')
        for i, (address, name) in enumerate(pages or PAGES[key]):
            shutil.copy(os.path.join(HERE, 'fixtures', key, name), os.path.join(data, 'raw', f'{i}.html'))
            index.write(f'{i}.html\t{SITE}{address}\t20190101000000\t0\t-\ttext/html\n')
    with open(os.path.join(data, 'config.json'), 'w') as f:
        json.dump({'id': key, 'name': 'Example', 'address': SITE, 'reader': key, 'platform': key}, f)
    subprocess.run([sys.executable, '-I', os.path.join(TOOL, 'forum.py'), 'read', key, '--data', folder], check=True, capture_output=True)
    return os.path.join(data, 'forum')


def load(*path):
    with open(os.path.join(*path), encoding='utf-8') as f:
        return json.load(f)


def content(folder, name):
    with open(os.path.join(folder, name), 'rb') as f:
        return f.read()


class Readers(unittest.TestCase):
    def test_every_platform(self):
        for key in PAGES:
            with self.subTest(key), tempfile.TemporaryDirectory() as tmp:
                out = forum(key, tmp)
                topic = load(out, 'topics', '5.json')
                self.assertEqual(topic['title'], 'Belt tension')
                self.assertEqual([p['author'] for p in topic['posts']], ['Ada', 'Bo'])
                first, second = (p['body'] for p in topic['posts'])
                self.assertIn('How tight?', first)
                self.assertIn('[e-mail removed]', first)
                self.assertIn('<blockquote><cite>Ada wrote:</cite>', second)
                self.assertIn('Tight.', second)
                self.assertNotIn('signature', first + second)
                self.assertNotIn('Joined', first)
                self.assertTrue(all(p['date'].startswith('201') for p in topic['posts']))
                boards = {b['id']: b['name'] for b in load(out, 'forum.json')['boards']}
                self.assertEqual(boards[topic['board']], 'Delta printers')
                everything = json.dumps(load(out, 'forum.json')) + json.dumps([p['body'] for p in topic['posts']])
                self.assertNotIn('example.org/index.php?PHPSESSID', everything)
                self.assertNotIn('ada@', everything)

    def test_known_but_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = forum('smf', tmp)
            lost = load(out, 'topics', '6.json')
            self.assertEqual((lost['posts'], lost['missing']['count'], lost['title']), ([], 1, 'Lost topic'))
            self.assertEqual(load(out, 'forum.json')['stated']['posts'], 3)

    def test_crawler_view(self):
        with tempfile.TemporaryDirectory() as tmp:
            topic = load(forum('discourse', tmp), 'topics', '7.json')
            self.assertEqual((topic['title'], topic['board'], topic['posts'][0]['author']), ('Nozzle', 2, 'Ada'))

    def test_recognition(self):
        kinds = readers.platforms()
        for key, name in [('punbb', 'index.html'), ('punbb', 'flux.html'), ('invision', 'old-index.html'),
                          ('invision4', 'index.html'), ('xenforo2', 'index.html'), ('vbulletin5', 'index.html')]:
            with self.subTest(key=key, name=name):
                page = content(os.path.join(HERE, 'fixtures', key), name).decode()
                self.assertEqual(next((k for k, cls in kinds.items() if cls.detect(page)), None), key)
                self.assertTrue(kinds[key]().valid('topic' if name == 'flux.html' else 'index', page))

    def test_punbb(self):
        p = readers.platforms()['punbb']({'address': SITE})
        self.assertEqual(p.kind_of(SITE + 'topic/5/belt/page/3/'), ('topic', (5, 3)))
        self.assertEqual(p.kind_of(SITE + 'forum/2/delta/page/2/'), ('board', (2, 2)))
        self.assertEqual(p.kind_of(SITE + 'viewtopic.php?pid=11#p11'), ('post', 11))
        self.assertEqual(p.kind_of(SITE + 'profile.php?id=8'), ('skip', None))
        with tempfile.TemporaryDirectory() as tmp:
            out = forum('punbb', tmp)
            self.assertEqual(load(out, 'forum.json')['stated']['board_posts'], 5)
            topic = load(out, 'topics', '5.json')
            self.assertEqual(topic['missing'], {'count': 3, 'ids': [18]})
            first, second = topic['posts']
            self.assertEqual(second['date'], '2018-12-31T10:20:30')
            self.assertIn('belt.png', first['body'])
            self.assertNotIn('loop.png', first['body'])
            self.assertEqual(first['attachments'][0]['listed_size'], '2.1 kb')
            flux = load(out, 'topics', '7.json')['posts'][0]
            self.assertEqual((flux['author'], flux['body']), ('Cy', '<pre><code>G28</code></pre>'))

    def test_old_ultimaker(self):
        p = readers.platforms()['invision']({'address': SITE})
        url = SITE + 'index.php?/topic/7-gears/?findpost=88'
        self.assertEqual(p.kind_of(url), ('topic', (7, 1000088)))
        self.assertEqual(p.post_of(url), 88)
        self.assertEqual(p.kind_of(SITE + 'index.php?/forum/2-delta/page-2?sort_key=last_post'), ('board', (2, (2, 'last_post'))))
        with tempfile.TemporaryDirectory() as tmp:
            out = forum('invision', tmp, [('', 'old-index.html'),
                                          ('index.php?/forum/2-delta/page-2?sort_key=last_post', 'old-board.html'),
                                          ('index.php?/topic/7-gears/page-2', 'old-topic.html')])
            self.assertEqual(load(out, 'forum.json')['stated']['board_posts'], 10)
            topic = load(out, 'topics', '7.json')
            self.assertEqual((topic['author'], topic['missing']['count']), ('Cy', 9))
            post = topic['posts'][0]
            self.assertEqual((post['id'], post['author'], post['date']), (88, 'Dee', '2014-01-07T18:23:45Z'))
            self.assertIn('<cite>Cy wrote:</cite>', post['body'])
            self.assertEqual(post['body'].count('<a '), 1)      # a linked picture we do not hold: one link
            self.assertEqual(load(out, 'topics', '8.json')['author'], 'Eve')

    def test_xenforo2(self):
        p = readers.platforms()['xenforo2']({'address': SITE})
        self.assertEqual(p.kind_of(SITE + 'goto/post?id=11'), ('post', 11))
        self.assertEqual(p.kind_of(SITE + 'threads/belt.5/page-3'), ('topic', (5, 3)))
        self.assertEqual(p.topic_of(SITE + 'threads/belt.5/post-11'), 5)
        with tempfile.TemporaryDirectory() as tmp:
            out = forum('xenforo2', tmp)
            self.assertEqual(load(out, 'forum.json')['stated']['posts'], 1204)
            topic = load(out, 'topics', '5.json')
            self.assertEqual(topic['missing']['count'], 4)      # one post is marked #6, two are held
            first, second = topic['posts']
            self.assertEqual(first['attachments'][0]['name'], 'wheel.png')
            self.assertEqual(first['date'], '2018-07-01T11:30:00Z')
            self.assertNotIn('Click to expand', second['body'])
            self.assertIn('<pre><code>G28</code></pre>', second['body'])

    def test_invision4(self):
        p = readers.platforms()['invision4']({'address': SITE})
        self.assertEqual(p.kind_of(SITE + 'topic/5-belt/page/3/'), ('topic', (5, 3)))
        self.assertEqual(p.kind_of(SITE + 'index.php?/forum/2-delta/page/2/'), ('board', (2, 2)))
        self.assertEqual(p.post_of(SITE + 'topic/5-belt/?do=findComment&comment=11'), 11)
        self.assertEqual(p.kind_of(SITE + 'profile/20-ada/'), ('skip', None))
        with tempfile.TemporaryDirectory() as tmp:
            out = forum('invision4', tmp)
            topic = load(out, 'topics', '5.json')
            self.assertEqual(topic['missing']['count'], 3)
            self.assertEqual(load(out, 'forum.json')['boards'][0]['category'], 'Machines')
            first, second = topic['posts']
            self.assertEqual([a['name'] for a in first['attachments']], ['belt.jpg'])
            self.assertNotIn('Edited', first['body'])
            self.assertNotIn('February', second['body'])
            self.assertNotIn('/user/', second['body'])
            self.assertIn('Tight. Ada', second['body'])
            self.assertIn('<pre><code>G28</code></pre>', second['body'])

    def test_vbulletin5(self):
        p = readers.platforms()['vbulletin5']({'address': SITE})
        url = SITE + 'forum/machines/delta/5-belt'
        self.assertEqual(p.kind_of(url + '/page3'), ('topic', (5, 3)))
        self.assertEqual(p.kind_of(url + '?p=11#post11'), ('topic', (5, 1000011)))
        self.assertEqual(p.kind_of(SITE + 'member/20-ada'), ('skip', None))
        self.assertEqual(p.kind_of(SITE + 'filedata/fetch?id=9&d=1'), ('attachment', 9))
        with tempfile.TemporaryDirectory() as tmp:
            out = forum('vbulletin5', tmp)
            self.assertEqual(load(out, 'forum.json')['stated']['posts'], 3)
            topic = load(out, 'topics', '5.json')
            self.assertEqual(topic['title'], 'Belt tension')
            self.assertEqual([b['id'] for b in load(out, 'forum.json')['boards']], [2])
            self.assertEqual(topic['missing'], {'count': 1, 'ids': [15]})
            first, second = topic['posts']
            self.assertEqual(first['attachments'][0]['listed_size'], '18.5 KB')
            self.assertEqual(second['attachments'][0]['name'], 'pulley.jpg')
            self.assertEqual(second['date'], '2017-05-22T16:12:34')

    def test_stray_bytes(self):
        page = base.Doc(SITE, '20190101000000', 'text/html', data=b'It\x92s 20 \xc2\xb0C')
        self.assertEqual(page.text(), 'It\u2019s 20 \u00b0C')

    def test_addresses(self):
        kinds = readers.platforms()
        cases = [('smf', 'index.php?topic=5.msg11#msg11', ('topic', (5, 1000011))), ('smf', 'index.php?action=profile;u=1', ('skip', None)), ('smf', 'index.php?topic=5.0;prev_next=next', ('skip', None)),
                 ('smf', 'index.php?action=dlattach;topic=5.0;attach=3', ('attachment', 3)), ('vbulletin', 'showthread.php?t=5&page=2', ('topic', (5, 2))),
                 ('vbulletin', 'showthread.php?5-name/page3', ('topic', (5, 3))), ('vbulletin', 'member.php/1-x', ('skip', None)),
                 ('xenforo', 'threads/name.5/page-2', ('topic', (5, 2))), ('xenforo', 'index.php?members/a.1/', ('skip', None)),
                 ('invision', 'index.php?/topic/5-name/page-3', ('topic', (5, 3))), ('invision', 'index.php?showtopic=5', ('topic', (5, 0))),
                 ('discourse', 't/name/5?page=2', ('topic', (5, 2))), ('discourse', 'u/ada', ('skip', None))]
        for key, address, want in cases:
            with self.subTest(address):
                self.assertEqual(kinds[key]({'address': SITE}).kind_of(SITE + address), want)

    def test_robots_rules_for_ai_crawlers_count(self):
        import live
        rp = live.Robots()
        rp.parse(['User-agent: claudebot', 'Disallow: /', '', 'User-agent: *', 'Allow: /', 'Crawl-delay: 7'])
        self.assertFalse(rp.allows(SITE))
        self.assertEqual(rp.delay(), 7)


class Site(unittest.TestCase):
    def test_all_forums_in_a_folder_and_the_same_files_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            museum = os.path.join(tmp, 'museum')
            static = os.path.join(museum, 'site', 'static')
            os.makedirs(static)
            for name in ('site.css', 'archivo.woff2', 'archivo-LICENSE.txt', 'icon.svg'):
                open(os.path.join(static, name), 'w').close()
            repo = os.path.join(tmp, 'repo')
            for key in ('smf', 'xenforo'):
                shutil.copytree(forum(key, os.path.join(tmp, 'data')), os.path.join(repo, key))
            with open(os.path.join(repo, 'elsewhere.json'), 'w') as f:
                json.dump([{'intro': 'Saved by others.', 'communities': [{'name': 'Gearheads', 'url': 'https://example.net/c/1', 'topics': 1200},
                                                                       {'name': 'Bad', 'url': 'javascript:alert(1)'}]}], f)
            outs = []
            for i in (1, 2):
                out = os.path.join(tmp, f'out{i}')
                subprocess.run([sys.executable, '-I', os.path.join(TOOL, 'build.py'), '--museum', museum, '--out', out, '--all', repo], check=True, capture_output=True)
                files = {os.path.relpath(os.path.join(d, n), out): content(d, n) for d, _, names in os.walk(out) for n in names}
                outs.append(files)
            self.assertEqual(outs[0], outs[1])
            index = outs[0]['index.html'].decode()
            for bit in ('smf/index.html', 'xenforo/index.html', 'Kept elsewhere', 'https://example.net/c/1', '1,200'):
                self.assertIn(bit, index)
            self.assertNotIn('javascript:', index)
            self.assertIn(b'Gearheads', outs[0]['search/d/0.js'])


if __name__ == '__main__':
    unittest.main()
