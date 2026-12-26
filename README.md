# Forum archives

Closed-down 3D printing forums as static pages: <https://printermuseum.xyz/forums/>

| Forum | Folder | Years | Saved |
|---|---|---|---|
| ConceptFORGE, for Nicholas Seward's printers | [conceptforge](conceptforge/) | 2013 to 2018 | 1,323 posts in 181 topics |

- `<forum>/`: one JSON file per topic and the attached files, in the format of [tool/FORMAT.md](tool/FORMAT.md). It is the same for every forum, whatever software it ran on.
- `tool/readers/`: one reader per forum software. `phpbb.py` reads phpBB 3. `phorum.py` reads Phorum and has not been tested on a whole forum yet.
- `tool/build.py`: makes the pages.

The ConceptFORGE posts come from the Internet Archive's copies. Part of the forum was never saved there; the pages say where posts are missing. E-mail addresses, profiles, signatures and avatars are left out.

Posts and files belong to their authors. The tool is under the [MIT licence](tool/LICENSE).

```
python3 -I tool/tests/test.py
python3 -I tool/build.py --museum ../archives --out out conceptforge
```
