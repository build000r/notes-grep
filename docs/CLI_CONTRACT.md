# `ng` command reference

What scripts and coding agents can rely on. `ng --help` and `ng COMMAND --help` list the same commands and options.

"The store" is the SQLite file in which Notes keeps your notes: `~/Library/Group Containers/group.com.apple.notes/NoteStore.sqlite`.

## Commands

| Command | What it does |
|---|---|
| `ng` | Says whether `ng` can work, which store it uses and what to run next. Exits with 0 even if it cannot read the store. |
| `ng doctor` | Checks that the store can be read, and describes the cache. |
| `ng stats` | Counts notes, folders and accounts. |
| `ng index` | Writes the text of every note to the cache. |
| `ng search QUERY` | Finds notes by title, snippet and text. |
| `ng folder list` | Lists every folder with its full path. |
| `ng folder mv SOURCE TARGET` | Plans a rename or move of a folder. With `--apply`, does it. |
| `ng note mv NOTE_ID FOLDER` | Plans the move of a note to another folder. With `--apply`, does it. |
| `ng open NOTE_ID` | Opens a note in Notes. |

`grep` and `find` also mean `search`, `folders` means `folder`, `notes` means `note`, `ls` means `list`, `move` means `mv`, and `ng folder rename` is `ng folder mv`.

These options go with every command, before or after it:

| Option | Meaning |
|---|---|
| `--json` | Print JSON. |
| `--db PATH` | Use this store. The environment variable `NG_NOTES_DB` does the same; `--db` wins. |
| `--cache-dir DIR` | Keep the cache in this folder. |
| `-h`, `--help` | Print help. |
| `-V`, `--version` | Print the version. |

`ng --completions zsh` prints a completion script. `bash` and `fish` work too.

## Output

Results go to standard output. Errors and hints go to standard error, with `ng:` or `ng: hint:` in front. `ng` never asks a question.

| Exit code | Meaning |
|---:|---|
| 0 | Success. For `search`, at least one note matches. |
| 1 | No note matches, or `ng` refused or failed. If it refused or failed, standard error says why. |
| 2 | The store is missing or may not be read, or the command line is wrong. |
| 3 | The database is not a Notes store that `ng` knows. |
| 4 | Notes could not open the note. |

Plain output is for people: it shortens long titles and snippets, and shows control characters as `�`. Use `--json` in scripts. Its fields keep their names and meaning; later versions may add new ones.

| Command | JSON |
|---|---|
| `ng` | `tool`, `status`, `db`, `commands` |
| `ng doctor` | `status`, `db`, `notes`, `folders`, `cache_dir`, `cached_notes`, `indexed_at`. The last two are `null` if there is no cache. |
| `ng stats` | `notes`, `folders`, `accounts` |
| `ng index` | `status`, `db`, `cache_file`, `notes`, `body_notes` |
| `ng search` | A list, one object per note: `id`, `db_id`, `title`, `folder`, `folder_path`, `account_path`, `snippet`, `modified` |
| `ng folder list` | A list, one object per folder: `id`, `name`, `parent_id`, `account_id`, `account`, `path`, `account_path` |
| `ng folder mv` | `status`, `applied`, `changed`, `source`, `target`, `descendant_folders`, `notes` |
| `ng note mv` | `status`, `applied`, `changed`, `note_id`, `note_db_id`, `note_title`, `source_folder_path`, `target_folder_path` |
| `ng open` | `status`, `note_id` |

`status` is `ok`, or `dry-run` for a move that was only planned. For plain `ng` it is `ready`, `missing-notes-db`, `needs-full-disk-access`, `unrecognized-notes-schema` or `needs-attention`.

All times are in UTC, written `YYYY-MM-DD HH:MM:SS`.

## Search

```console
$ ng search kettle --json
[
  {
    "id": "x-coredata://5EED0000-F1C7-4000-8000-00000000CAFE/ICNote/p102",
    "db_id": 102,
    "title": "Kettle refund",
    "folder": "Receipts",
    "folder_path": "Finance/Receipts",
    "account_path": "iCloud/Finance/Receipts",
    "snippet": "Kettle refund",
    "modified": "2026-05-08 05:13:20"
  }
]
```

`id` is what `ng note mv` and `ng open` take. `snippet` is the preview that Notes keeps, or the line with the match if the preview has none. `folder`, `snippet` and `modified` can be `null`. `folder_path` and `account_path` are left out if the note's folder no longer exists.

| Option | Meaning |
|---|---|
| `-f`, `--folder FOLDER` | Only notes in this folder and the folders below it. |
| `-e`, `--regex` | QUERY is a regular expression. |
| `--after DATE` | Only notes changed on this date or later. |
| `--before DATE` | Only notes changed before this date. |
| `-v`, `--invert-match` | The notes that do not match. |
| `-s`, `--sort KEY` | `date` puts the newest first, which is also the order without this option. `title` sorts by title. |
| `-n`, `--limit N` | At most N notes. 20 if not given, never more than 10,000. |
| `-c`, `--count` | Only the number of matching notes, whatever the limit. |
| `-l`, `--id-only` | Only the IDs, one per line. |
| `-q`, `--quiet` | No results. The exit code says whether a note matches. |
| `--no-snippet` | Leave the snippets out of plain output. |
| `-i`, `--ignore-case` | Accepted out of habit. Search always ignores case. |

- A note matches if QUERY is somewhere in its title, its snippet or its text. Several words are one phrase; for either of two words, use `--regex 'one|two'`. Capital and small letters are the same in every script, but accents count: `cafe` does not find `café`.
- An empty QUERY matches every note, so `ng search "" --folder Archive` lists a folder.
- FOLDER is a full path or part of one. `iCloud/Work/Clients`, `Work/Clients` and `Clients` all cover `iCloud/Work/Clients/Acme`. Write names with the capitals they have in Notes. If several folders fit, search covers them all.
- DATE is `YYYY-MM-DD` or `YYYY-MM-DD HH:MM:SS`, in UTC. A note without a date never matches.
- Regular expressions have the [syntax of Rust's regex crate](https://docs.rs/regex/latest/regex/#syntax), which is also ripgrep's default. There are no backreferences and no look-around. `^` and `$` mean the start and end of the title, snippet or text; with `(?m)` in front, of every line. `(?-i)` makes a pattern case-sensitive.
- `--count` and `--id-only` print the same with and without `--json`.
- If more notes match than the limit allows, a hint says so.

## The cache

`ng index` reads the store, unpacks the text of every note and writes three files to `~/Library/Application Support/notes-grep`, or to the folder given with `--cache-dir`:

- `notes.jsonl` has one line for each note, with the fields that `ng search --json` prints plus `body`, the text. `body` is `null` if `ng` cannot read the text, for example because the note is locked.
- `manifest.json` names the store and the time.
- `index.lock` is empty. It makes overlapping runs take turns.

**The cache is a plain copy of your notes.** Only your user account can read it. To get rid of it, delete the folder.

To read one note in full, take its line from the cache by its `db_id`:

```sh
grep -F '"db_id":102,' ~/Library/Application\ Support/notes-grep/notes.jsonl
```

Search reads the cache if it was made from the same store. Without one, it reads the titles and snippets in the store and says so in a hint.

The cache does not follow changes in Notes. Run `ng index` again to refresh it, and always after a move with `--apply`. Search gives a hint when the cache is more than a day old. A run that is interrupted leaves the old cache or none, never a mix.

## Moving folders and notes

Both `mv` commands print a plan and change nothing until you add `--apply`. (`--dry-run` is accepted and is the default.)

```console
$ ng folder mv Finance/Receipts Archive/Receipts
folder-move: dry-run
source: iCloud/Finance/Receipts
target: iCloud/Archive/Receipts
changed: true
descendant-folders: 0
notes: 2
next: rerun with --apply to write this folder move
```

Folders are named by their full path, as `ng folder list` prints it. The account in front is needed only if several accounts have the path.

TARGET is the folder's new full path. A single name renames the folder where it is:

| Command | Result |
|---|---|
| `ng folder mv Finance Money` | `Finance` is called `Money`. |
| `ng folder mv Finance Personal/Finance` | `Finance` is inside `Personal`. |
| `ng folder mv Finance/Receipts Archive/Bills` | `Receipts` is inside `Archive` and is called `Bills`. |
| `ng folder mv Finance/Receipts iCloud/Receipts` | `Receipts` is at the top level. |

NOTE_ID is the `id` or the `db_id` from `ng search --json`.

`ng` refuses, with exit code 1 and without writing anything:

- a folder or note that does not exist, or a path that fits several folders
- a move to another account
- a folder moved into itself or into a folder below it
- a name that another folder in the same place already has
- Recently Deleted, Smart Folders and folders inside them, as the folder to move or as the target
- a move that no longer fits, because Notes changed the folder or note between the plan and the write

A move changes one row in one transaction. For a folder that is its name, parent, account and move date, and for a note its folder and move date. In both cases `ng` also adds 1 to the row's version number, `Z_OPT`, by which Core Data notices that a row has changed. `ng` never writes the text of a note.

Apple does not document the store, so nobody can promise how Notes takes a change made by another program. Quit Notes and make a backup before `--apply`, and look at the result in Notes afterwards. Whether iCloud passes such a move on to your other devices is untested.

Do not move a folder into `Notes`, the folder that every account starts with. Notes does not allow folders there, and `ng` does not check it.

## What `ng` does not do

- Create, edit or delete notes, or create or delete folders.
- Move anything between accounts.
- Read locked notes, or text in tables, drawings, scans and other attachments.
- Rank results or search by meaning.
- Read a write-protected store in WAL mode, the mode that Notes uses, because it has to lock such a store. Copy it to a folder of yours, with the `-wal` file next to it if there is one, and pass `--db`.
- Use the network.
