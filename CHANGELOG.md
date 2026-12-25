# Changelog

Scope window: from the first commit on 2026-05-09 to version 0.2.0 on 2026-12-24. Written from the git history, the tag and the code. The links go to commits that are on GitHub.

## Version Timeline

| Version | Date | State |
|---|---|---|
| 0.2.0 | 2026-12-24 | Finished, but not released. It becomes a GitHub release with the tag `v0.2.0`. |
| 0.1.0 | 2026-05-12 | Tag [`v0.1.0`](https://github.com/build000r/notes-grep/tree/v0.1.0). It has no GitHub release and was never on crates.io. |

## 0.2.0

`ng` is now written in [Blood](https://github.com/anomalyco/blood) instead of Rust. Commands, JSON fields, exit codes and cache files are the same apart from the changes below. [BENCHMARKS.md](BENCHMARKS.md) compares the two versions.

This version needs macOS 15 or later on Apple silicon. If you have an Intel Mac or an older macOS, stay with the last Rust commit, [`deff4af`](https://github.com/build000r/notes-grep/commit/deff4af655039a4b8222cbdf053e99c30176f51e).

After the upgrade, run `ng index` once. A cache from an older version still works, but it has stray characters in front of short notes.

### Added

- `install.sh` installs `ng` without sudo, from a release archive or from source.
- `ng doctor` says how many notes the cache has and when it was written.
- Hints on standard error say when more notes match than `--limit` shows, when there is no cache or an old one, and when no note is in the folder you named.
- `ng grep` and `ng find` are `ng search`, `ng folder ls` is `ng folder list`, and `move` and `rename` are `mv`. `-i` and `--dry-run` are accepted.
- `ng --completions` prints completions for bash, zsh and fish.
- New since 0.1.0, still in Rust at the time: `--regex` ([`29b55a2`](https://github.com/build000r/notes-grep/commit/29b55a2)), `--count`, `--id-only` and `--quiet` ([`00b0234`](https://github.com/build000r/notes-grep/commit/00b0234)), `--after` and `--before` ([`9672c14`](https://github.com/build000r/notes-grep/commit/9672c14)), `--sort` ([`d33b671`](https://github.com/build000r/notes-grep/commit/d33b671)), `--no-snippet` ([`1cff536`](https://github.com/build000r/notes-grep/commit/1cff536)) and `--invert-match` ([`4e30714`](https://github.com/build000r/notes-grep/commit/4e30714)).
- A skill that teaches coding agents to search and tidy up Notes ([`856ebf0`](https://github.com/build000r/notes-grep/commit/856ebf0)).

### Changed

- `--folder` covers the folders below the one you name ([`3d008c1`](https://github.com/build000r/notes-grep/commit/3d008c1)), now also when you name a nested folder without its path.
- A search without a match exits with 1, whatever it prints ([`5b5f6ba`](https://github.com/build000r/notes-grep/commit/5b5f6ba)).
- With `--regex`, the snippet is the line that matched.
- Moves refuse Recently Deleted and Smart Folders.
- Only their owner can read the cache files, also in a `--cache-dir` that others can open.
- If a target folder exists in several accounts, `ng folder mv` says so. It used to say that there is no such folder.

### Fixed

- The text of short notes started with bytes of the file format.
- `ng folder mv --apply` could undo a rename that Notes saved in the same moment.
- Two `ng index` runs at the same time could fail, and a search during one could read half a cache.
- A relative `--db` path could match the cache of another store. The cache as such has belonged to one store since [`ee02bcb`](https://github.com/build000r/notes-grep/commit/ee02bcb).
- Reading a store that nothing else has open left `-wal` and `-shm` files next to it.
- Capital and small letters outside ASCII match before the first `ng index` too ([`05f9476`](https://github.com/build000r/notes-grep/commit/05f9476), [`c4d78ce`](https://github.com/build000r/notes-grep/commit/c4d78ce)).
- Escape sequences in a note no longer reach the terminal ([`d24cb48`](https://github.com/build000r/notes-grep/commit/d24cb48), [`ea22fbf`](https://github.com/build000r/notes-grep/commit/ea22fbf)).
- A damaged or hostile note can no longer use up all memory ([`7ac6018`](https://github.com/build000r/notes-grep/commit/7ac6018)).

### Removed

- The Rust sources and `cargo install`. The tests and benchmarks still build the last Rust commit to compare with it.
- Support for Intel Macs and for macOS 14 and older.
- Reading a write-protected store in WAL mode, the mode that Notes uses. The new version has to lock such a store to read it, so copy it to a folder of yours first.

## 0.1.0

The first version, written in Rust.

- `ng doctor` and `ng stats` check access to the store and count what is in it.
- `ng index` unpacks the text of all notes into a local cache, and `ng search` looks through it. Without a cache, search covers titles and snippets.
- `ng folder list`, `ng folder mv` and `ng note mv` list and move things inside one account. Moves print a plan until you add `--apply`, and they refuse cycles, duplicate names and other accounts.
- `ng open` opens a note in Notes.

### Representative commits

- [`e35a3d0`](https://github.com/build000r/notes-grep/commit/e35a3d0) added indexing and search.
- [`8cb8050`](https://github.com/build000r/notes-grep/commit/8cb8050) added the folder list and both kinds of moves.
- [`b9deec4`](https://github.com/build000r/notes-grep/commit/b9deec4) documented what moves may do.
- [`923ca6b`](https://github.com/build000r/notes-grep/commit/923ca6b) prepared the 0.1.0 crate.
