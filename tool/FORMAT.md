# Forum format 1

A reader turns saved pages of one forum into one folder. The site generator reads only that folder.

```
<forum>/
  forum.json
  topics/<id>.json     one file per topic (<id> is the forum's own topic number)
  files/<hash>/<name>  attachments and pictures we hold (<hash>: first 12 of the sha256)
```

## forum.json

| key | meaning |
|---|---|
| `format` | 1 |
| `id` | short name, `a-z0-9-`, used as the folder name in the site |
| `name`, `address`, `platform` | name, original address, forum software |
| `about` | one or two sentences, facts only |
| `years` | `[first, last]` of the saved posts, or null |
| `boards` | `[{id, name, description, category, order}]`, `id` a number |
| `stated` | the forum's own last known count `{topics, posts, as_of}` (and `board_posts`, the sum of its boards), or null |

## topics/<id>.json

```
{ "id": 9, "board": 7, "title": "...", "author": "user name", "date": "2014-01-07T01:10:33Z",
  "posts": [ { "id": 330, "author": "...", "date": "...", "body": "<allow-list HTML>",
      "attachments": [ {"name", "size", "listed_size", "file", "link", "address", "caption", "inline"} ],
      "source": {"url": "original address", "captured": "YYYY-MM-DD", "archive": "web archive address or null", "via": "page|feed"} } ],
  "missing": { "count": 3, "ids": [331] },      // ids: the missing post numbers that are known
  "source": {...}, "address": "where the topic was" }
```

- Posts are in date order. `posts` may be empty: a topic known only from a board list.
- Dates are ISO 8601. `Z` when the zone is known; without it, the server's own clock.
- `file` is a path under the forum folder, or null. Then `link` is a copy to go to; without one,
  `address` is shown as plain text.
- A link to the Wayback Machine carries the exact captured address and time, session id included:
  the archive does not find the capture without it. The words shown leave it out. With no capture
  there is no link, only the address.
- `inline`: the picture or file is already shown in the body.

## Body HTML

Only: `p br strong em u s sub sup ul ol li blockquote cite pre code a img`.

- `a` has only `href`: http(s), `files/...`, `topic:<id>`, `topic:<id>:<post>`, `board:<id>` or `board:`
  (the forum's front page). The generator turns the last four into relative links.
- `img` has only `src` (a `files/...` path), `alt`, `loading`. A picture we do not hold is a link.
- A quote is `<blockquote><cite>Name wrote:</cite>...</blockquote>`.

## Privacy

Kept: the user name, as credit. Never written: e-mail addresses (also in text), public IP addresses,
profiles, signatures, avatars, locations, join dates, post counts of users, private messages, member lists,
session ids (except inside Wayback link addresses, above). Picture metadata (EXIF, comments) is removed from JPEGs.

## elsewhere.json (repository root, optional)

```
[ { "intro": "one sentence", "communities": [
    { "name": "...", "url": "https://...", "note": "", "since": "2012-12", "topics": 100, "counted": "2026-01-01" } ] } ]
```

Only `name` and `url` are needed. A value that is not known is left out. The search finds these by name.

## Config (DATADIR/config.json)

| key | meaning |
|---|---|
| `id`, `name`, `address`, `about` | as in forum.json; `address` is the forum's root, ending in `/` |
| `reader` | module in `readers/`: `phpbb`, `smf`, `punbb` (also FluxBB), `vbulletin`, `vbulletin5`, `xenforo`, `xenforo2`, `invision`, `invision4`, `discourse`, `phorum` |
| `platform` | the software's name, as shown |
| `route` | `wayback` or `live` |
| `domain`, `match` | what to ask the Wayback Machine's list for (`match`: `domain` or `prefix`) |
| `other_hosts` | host names whose addresses also belong to this forum |
| `wait` | live route: seconds between requests (a longer Crawl-delay in robots.txt wins) |
| `day_first` | dates are written day-month-year |

## Where the pages come from

A data folder holds `raw/` with `index.tsv` (Wayback route) or `warc/*.warc.gz` (live route, or any WARC file
put there). `wayback.py` asks the archive's list what exists and takes the best capture of each thing, one
request every 4 to 5 seconds. `live.py` uses GNU Wget 1.x, obeys robots.txt and its crawl delay, takes a
forum only if it also allows the crawlers of AI services, stops on 403 or 429, and on a later run fetches
only topics with new posts. Both can be stopped and run again.

## A new platform

One module in `readers/` with a subclass of `readers.base.Platform`:

- `classify(path, query)`: which addresses are the index, a board, a topic, a post, an attachment, a feed, a print view, or to be skipped.
- `detect(page)`, `valid(kind, page)`, `bodies(root)`: recognise the software, a good page and the post bodies.
- `read(kind, page, doc, store)`: put boards, topics and posts into the store. Cleaning, privacy rules, links, files and writing are shared.

Add it only with real saved pages to try it on, and add a small made-up page of the same markup to `tests/`.

## A very large forum

Above 50,000 posts the generator names each saved page once at the end of a topic page instead of under every post.
A site on GitHub Pages may hold 1 GB: a forum of 540,000 posts takes about 0.7 GB of pages and search before any files.

## Run

`tool/forum.py new | fetch | read | check | preview | stage` (see `README.md`), `tool/build.py --all DIR`.
