# Working on notes-grep

`ng` searches Apple Notes, and moves notes and folders. It is written in [Blood](https://github.com/anomalyco/blood). Blood is pre-alpha and breaks between releases, so use exactly the version that `package.blood` names. [README.md](README.md#build-and-test) shows how to get it.

## Never touch real notes

Without options, `ng` opens the Notes database of whoever runs it and writes to their cache. Give every trial run a made-up store and a home folder of its own:

```sh
python3 tests/fixture.py --demo /tmp/notes.sqlite
HOME=$(mktemp -d) NG_NOTES_DB=/tmp/notes.sqlite dist/ng search order
```

`install.sh` replaces the `ng` you use yourself unless you pass `--prefix` with a temporary folder. Never commit a real store, a cache or anything copied from a note.

## Commands

| Command | What it does |
|---|---|
| `make test` | Type check, lint and all Blood tests. Takes about a minute and up to 5 GB of memory. |
| `make build` | Builds `dist/ng`. |
| `make parity` | Runs some 2,400 command lines through this version and the last Rust version, and compares. Needs cargo. |
| `make install-test` | Runs `install.sh` against stand-ins for GitHub and the compiler. |
| `make bench` | Measures what [BENCHMARKS.md](BENCHMARKS.md) reports. Takes about 20 minutes. |

## Where things are

| File in `src/` | What it does |
|---|---|
| `main.blood`, `cli.blood`, `commands.blood` | The entry point, the command line, and what each command prints |
| `store.blood` | Reads notes and folders from a store |
| `body.blood` | Gets the text out of a note's gzipped protobuf |
| `cache.blood`, `search.blood` | The cache, and which notes a search finds |
| `folder.blood`, `moves.blood` | Folder paths, the rules for moves, and the two `UPDATE` statements |
| `writer.blood` | Runs an `UPDATE` through the SQLite library that comes with macOS |
| `text.blood`, `error.blood` | Case folding and safe terminal text; error messages and exit codes |
| `*_tests.blood` | Tests, named after the file they test |

`tests/fixture.py` makes the stores, `tests/parity.py` and `tests/install_test.py` use them, and `scripts/package.sh` makes a release archive.

## Rules

- [docs/CLI_CONTRACT.md](docs/CLI_CONTRACT.md) is what scripts rely on. If you change output, JSON fields or exit codes, change it too, and list the difference in `different_on_purpose` in `tests/parity.py`.
- Results go to standard output, everything else to standard error.
- Only `--apply` writes to a store, and only through `Writer`. Each `UPDATE` repeats the checks of the plan in its `WHERE` clause, because Notes can write in between.
- Reading uses Blood's `bsqlite`. It cannot write to a store with auto-vacuum, and every Core Data store has that, so writing uses the system's SQLite. Never have both open on one file in one process: closing one drops the locks of the other.

The rest of this file is for the maintainer's own agents. The issues themselves are not in this repository.

<!-- br-agent-instructions-v1 -->

---

## Beads Workflow Integration

This project uses [beads_rust](https://github.com/Dicklesworthstone/beads_rust) (`br`) for issue tracking. Issues are stored in `.beads/`, which git ignores except for its settings.

### Essential Commands

```bash
# View ready issues (open, unblocked, not deferred)
br ready

# List and search
br list --status=open # All open issues
br show <id>          # Full issue details with dependencies
br search "keyword"   # Full-text search

# Create and update
br create --title="..." --description="..." --type=task --priority=2
br update <id> --status=in_progress
br close <id> --reason="Completed"
br close <id1> <id2>  # Close multiple issues at once

# Sync with git
br sync --flush-only  # Export DB to JSONL
br sync --status      # Check sync status
```

### Workflow Pattern

1. **Start**: Run `br ready` to find actionable work
2. **Claim**: Use `br update <id> --status=in_progress`
3. **Work**: Implement the task
4. **Complete**: Use `br close <id>`
5. **Sync**: Always run `br sync --flush-only` at session end

### Key Concepts

- **Dependencies**: Issues can block other issues. `br ready` shows only open, unblocked work.
- **Priority**: P0=critical, P1=high, P2=medium, P3=low, P4=backlog (use numbers 0-4, not words)
- **Types**: task, bug, feature, epic, chore, docs, question
- **Blocking**: `br dep add <issue> <depends-on>` to add dependencies

### Session Protocol

**Before ending any session, run this checklist:**

```bash
git status              # Check what changed
git add <files>         # Stage code changes
br sync --flush-only    # Export beads changes to JSONL
git commit -m "..."     # Commit everything
git push                # Push to remote
```

### Best Practices

- Check `br ready` at session start to find available work
- Update status as you work (in_progress → closed)
- Create new issues with `br create` when you discover tasks
- Use descriptive titles and set appropriate priority/type
- Always sync before ending session

<!-- end-br-agent-instructions -->
