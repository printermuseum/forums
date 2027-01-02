# Forum archives

Closed-down 3D printing forums as static pages: <https://printermuseum.xyz/forums/>

| Forum | Folder | Years | Saved |
|---|---|---|---|
| ConceptFORGE, for Nicholas Seward's printers | [conceptforge](conceptforge/) | 2013 to 2018 | 1,323 posts in 181 topics |

- `<forum>/`: one JSON file per topic and the attached files, in the format of [tool/FORMAT.md](tool/FORMAT.md). It is the same for every forum, whatever software it ran on.
- `elsewhere.json`: communities that others already saved. The site lists them under "Kept elsewhere".
- `tool/`: saves, reads, checks and builds. Python 3, standard library only.

| Software | Reader tried on |
|---|---|
| phpBB 3 | a whole forum (ConceptFORGE) |
| SMF 2, vBulletin 4 and 5, XenForo 1 and 2, Invision Power Board 3, Invision Community 4, PunBB / FluxBB, Discourse | some 15 to 20 saved pages of a real forum each, not yet a whole forum |
| Phorum 5 | test pages only |

The ConceptFORGE posts come from the Internet Archive's copies. Part of the forum was never saved there; the pages say where posts are missing. E-mail addresses, profiles, signatures and avatars are left out.

Posts and files belong to their authors. The tool is under the [MIT license](tool/LICENSE).

## Add a forum

You need Python 3 and, next to this repository, a checkout of [printermuseum/archives](https://github.com/printermuseum/archives) for the style of the site. Saved pages and working files stay in `work/`, which is never committed.

1. `python3 -I tool/forum.py new myforum http://forum.example.org/` finds the software and how much the Wayback Machine holds. Add `--live` for a forum that is online and whose rules allow a copy.
2. Open `work/myforum/config.json`: check `name`, write `about` (facts only).
3. `python3 -I tool/forum.py fetch myforum` saves the pages, slowly. Run it again to go on after a stop.
4. `python3 -I tool/forum.py read myforum`
5. `python3 -I tool/forum.py check myforum` gives counts per board, what is missing, a scan for private data, broken links and a sample of the Wayback links.
6. `python3 -I tool/forum.py preview myforum` serves the site on this computer only. Read some pages.
7. `python3 -I tool/forum.py stage myforum` copies what may be published into `myforum/` and updates the table above.
8. Look at the difference, then commit.

## Build and test

```
python3 -I tool/tests/test.py
python3 -I tool/tests/test_readers.py
python3 -I tool/build.py --museum ../archives --out out --all .
```
