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

## Readers

A reader is `readers/<platform>.py DATADIR CONFIG.json`, writing `DATADIR/forum/`. A new platform (SMF,
vBulletin, Discourse) needs only a new reader: parse, clean with `forumlib.Cleaner`, write with
`forumlib.write_json`, store files with `forumlib.put_file`. CONFIG holds `id, name, address, platform, about`
and optionally `other_hosts` whose links also point into this forum.

| reader | input | state |
|---|---|---|
| `phpbb.py` | phpBB 3 pages (prosilver) and Atom feeds, listed in `index.tsv` | used on ConceptFORGE |
| `phorum.py` | Phorum 5 WARC files from Wget | **not tested on real topics** |

## Run

```
python3 -I tool/fetch_wayback_phpbb.py DATADIR DOMAIN FORUMHOST [MANIFEST ROOT PREFIX]
python3 -I tool/readers/phpbb.py DATADIR DATADIR/config.json
python3 -I tool/build.py --museum MUSEUM_REPO --out OUT DATADIR/forum [MORE/forum ...]
python3 -I tool/tests/test.py
```
