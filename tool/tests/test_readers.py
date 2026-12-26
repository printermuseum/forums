"""Each reader on a small made-up forum with the markup of its platform: python3 -I tool/tests/test_readers.py"""
import json, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.dirname(HERE)
sys.path.insert(0, TOOL)
import readers

SITE = 'http://forum.example.org/'
PAGES = {
    'smf': [('index.php', 'index.html'), ('index.php?board=2.0', 'board.html'), ('index.php?topic=5.0', 'topic.html')],
    'vbulletin': [('showthread.php/5-Belt-tension?s=0123456789abcdef0123456789abcdef', 'topic.html')],
    'xenforo': [('index.php?threads/belt-tension.5/', 'topic.html')],
    'invision': [('index.php?/topic/5-belt-tension/', 'topic.html')],
    'discourse': [('t/belt-tension/5', 'topic.html'), ('t/nozzle/7', 'crawler.html')],
}


def forum(key, folder):
    """A data folder holding the fixture pages of one platform, read by forum.py."""
    data = os.path.join(folder, key)
    os.makedirs(os.path.join(data, 'raw'))
    with open(os.path.join(data, 'index.tsv'), 'w') as index:
        index.write('file\turl\tts\tsize\tsha\tmime\n')
        for i, (address, name) in enumerate(PAGES[key]):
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
