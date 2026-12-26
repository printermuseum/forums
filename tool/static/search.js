// Search in the browser. The index is small scripts, loaded as needed, so it also works from a plain folder.
(() => {
  const root = document.body.dataset.root, shards = new Map(), docs = new Map(), waiting = new Map();
  window.S = (key, words) => shards.set(key, words);
  window.D = (n, rows) => docs.set(n, rows);
  const load = (path) => {
    if (!waiting.has(path)) waiting.set(path, new Promise((done) => {
      const s = document.createElement('script');
      s.src = root + 'search/' + path; s.onload = s.onerror = () => done();
      document.head.append(s);
    }));
    return waiting.get(path);
  };
  const fold = (t) => t.toLowerCase().normalize('NFKD').replace(/\p{M}/gu, '');
  const key = (w) => [...w].slice(0, 2).map((c) => (/[a-z0-9]/.test(c) ? c : '_')).join('');
  const input = document.getElementById('q'), list = document.getElementById('results');
  const count = document.getElementById('count'), more = document.getElementById('more');
  let found = [], shown = 0, turn = 0;

  async function match(word) {
    const k = key(word);
    await load(`s/${k}.js`);
    const words = shards.get(k) || {}, hits = new Map();
    for (const name in words) {
      if (!name.replace(/^!/, '').startsWith(word)) continue;
      let ref = 0;
      for (const step of words[name]) {
        ref += step;
        const doc = ref >> 1, score = (ref & 1) * 2 + (name.replace(/^!/, '') === word ? 1 : 0);
        if (!(hits.get(doc) >= score)) hits.set(doc, score);
      }
    }
    return hits;
  }

  async function show(mine) {
    const next = found.slice(shown, shown + 50);
    await Promise.all([...new Set(next.map(([d]) => Math.floor(d / 1000)))].map((n) => load(`d/${n}.js`)));
    if (mine !== turn) return;
    for (const [d] of next) {
      const [title, path, author, date, posts, forum, board] = docs.get(Math.floor(d / 1000))[d % 1000];
      const li = document.createElement('li'), a = document.createElement('a'), small = document.createElement('small');
      a.href = /^https?:/.test(path) ? path : root + path; a.textContent = title;
      small.textContent = [forum, board, author, date, posts === null ? '' : posts === 0 ? 'posts missing' : posts === 1 ? '1 post' : `${posts} posts`].filter(Boolean).join(' · ');
      li.append(a, small); list.append(li);
    }
    shown += next.length;
    more.hidden = shown >= found.length;
  }

  async function run() {
    const mine = ++turn, words = (fold(input.value).match(/[\p{L}\p{N}]+/gu) || []).filter((w) => w.length > 1).slice(0, 8);
    list.textContent = ''; more.hidden = true; shown = 0;
    if (!words.length) { count.textContent = input.value.trim() ? 'Type at least two letters.' : ''; return; }
    const skip = new Set('the and for you that this with have are was but not can will your from they them has had been one out about would there their what when which who how all any some more just get got then than also into over only very'.split(' '));
    const used = words.filter((w) => !skip.has(w));
    const all = await Promise.all((used.length ? used : words).map(match));
    if (mine !== turn) return;
    let hits = all[0];
    for (const other of all.slice(1)) hits = new Map([...hits].filter(([d]) => other.has(d)).map(([d, s]) => [d, s + other.get(d)]));
    found = [...hits].sort((a, b) => b[1] - a[1] || b[0] - a[0]);
    count.textContent = found.length === 1 ? '1 topic' : `${found.length.toLocaleString('en')} topics`;
    await show(mine);
  }

  let timer;
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(() => { history.replaceState(null, '', '?q=' + encodeURIComponent(input.value)); run(); }, 200); });
  input.form.addEventListener('submit', (e) => { e.preventDefault(); run(); });
  more.addEventListener('click', () => show(turn));
  input.value = new URLSearchParams(location.search).get('q') || '';
  run();
})();
