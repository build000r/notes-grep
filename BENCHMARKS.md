# Benchmarks

`ng` was written in Rust and is now written in [Blood](https://github.com/anomalyco/blood). This page compares the last Rust version, commit [`deff4af`](https://github.com/build000r/notes-grep/commit/deff4af655039a4b8222cbdf053e99c30176f51e), with the Blood version, on the same Mac and the same made-up notes.

They do the same work. `make parity` runs 2,404 command lines through both: 2,174 give the same output, and 230 differ on purpose. [CHANGELOG.md](CHANGELOG.md) has the main differences, and [`tests/parity.py`](tests/parity.py) has all of them.

In short: `ng index` takes about half as long as before, a search takes the same time, and commands that read the database itself take up to 1.3 ms longer. The program is larger and uses more memory. A release build takes about as long as before. The tests take much longer.

## Running `ng`

A store with 1,000 made-up notes in 29 folders and 3 accounts. Each time is the median of 40 runs, with the fastest run in parentheses, and includes starting the program.

| | Rust, ms | Blood, ms | Rust, peak MB | Blood, peak MB |
|---|---:|---:|---:|---:|
| `ng index` | 33.8 (29.4) | 18.2 (16.1) | 14.0 | 28.2 |
| `ng search invoice` | 6.2 (5.2) | 6.3 (5.4) | 8.7 | 11.9 |
| `ng search 'invoice [0-9]+' --regex` | 5.9 (5.2) | 6.1 (5.3) | 9.4 | 12.7 |
| `ng search garden --count` | 12.7 (11.4) | 6.2 (5.4) | 9.6 | 11.8 |
| `ng search invoice --json` | 5.9 (5.2) | 6.1 (5.2) | 8.7 | 11.9 |
| `ng search garden`, without a cache | 4.1 (3.5) | 5.4 (4.6) | 5.8 | 10.2 |
| `ng folder list` | 3.3 (2.7) | 3.4 (2.8) | 4.4 | 7.7 |
| `ng folder mv`, plan only | 3.3 (2.7) | 3.7 (3.2) | 4.5 | 7.8 |
| `ng note mv`, plan only | 3.1 (2.7) | 3.5 (3.0) | 4.4 | 7.9 |
| `ng --version` | 2.2 (2.0) | 2.1 (1.7) | 2.5 | 2.7 |

The cache was written before the searches. Without a cache, a search reads titles and snippets from the database.

## Building and testing `ng`

Wall-clock time, median of three runs for the first three rows and of five for the others, with the fastest run in parentheses.

| | Rust, s | Blood, s | Rust, CPU s | Blood, CPU s |
|---|---:|---:|---:|---:|
| Release build from nothing | 54.6 (48.7) | 56.5 (50.4) | 141.0 | 218.8 |
| Release build after deleting the build directory | 54.6 (48.7) | 18.4 (17.5) | 141.0 | 64.7 |
| All tests from nothing | 23.6 (22.9) | 55.5 (54.7) | 86.4 | 174.2 |
| Type check after a one-line edit | 0.3 (0.3) | 0.2 (0.1) | 0.3 | 0.1 |
| All tests after a one-line edit | 3.5 (3.4) | 26.6 (26.2) | 5.1 | 61.1 |
| All tests again, no edit | 1.6 (1.1) | 23.9 (23.6) | 1.5 | 57.9 |

"From nothing" means that no compiled code was left, but the dependencies had been downloaded. Blood also keeps compiled objects in `~/.cache/blood`, outside the project. The second row is a build that can use them, after only `.blood/` was deleted. Cargo has no such cache.

The edit is the same in both versions. It changes one number in the function that finds the text of a note, each time to a value that the compiler has not seen.

| | Rust | Blood |
|---|---:|---:|
| Size of the program | 4,991,664 bytes | 6,832,895 bytes |
| Build directory (`target/`, `.blood/`) after a release build | 134 MB | 278 MB |
| Build directory after all the steps above | 391 MB | 613 MB |
| Objects in `~/.cache/blood` by then | none | 144 MB |
| Peak memory, release build from nothing | 596 MB | 2,141 MB |
| Peak memory, all tests from nothing | 385 MB | 5,423 MB |
| Peak memory, type check | 139 MB | 49 MB |

### Which tests Blood skips

Blood remembers the result of a test that touches nothing outside the program, and skips the test until something it uses changes. `cargo test` runs every test every time.

| | Rust: run | Blood: run | Blood: skipped |
|---|---:|---:|---:|
| From nothing | 73 | 86 | 0 |
| After a one-line edit | 73 | 67 | 19 |
| Again, no edit | 73 | 61 | 25 |

61 of the 86 tests touch files or SQLite or use the `regex` package, so they always run. The edit makes 6 more run, which use the changed function.

## Limits of this comparison

- One Mac: an Apple M4 with 10 cores and 24 GB of memory, with macOS 26.6.2, Blood 0.0.22, cargo 1.93.1 and Apple clang 17.0.0.
- Other programs were running. The load average was between 10 and 25 during the builds and 5 during the runs. The two versions took turns, so both had the same disturbance.
- Both were built with their compiler's default release settings.
- The Rust version was also measured alone, before the rewrite began. The medians agree with the ones above: 54.1 s for a release build from nothing, and after a one-line edit 0.3 s for a type check and 3.0 s for all tests. One run of all tests from nothing took 23.6 s.
- The programs are not equal inside. The Rust version contains a copy of SQLite written in C. The Blood version reads with `bsqlite`, which is written in Blood, and writes with the SQLite library of macOS. The test suites also differ: the Rust one has 73 tests, the Blood one 86.
- The builds are of commit `90a0fbf`. The runs are of `58a610c`, which differs from it only in two messages.

## What Blood was like to use

This is Blood 0.0.22. Its README calls it "early pre-alpha" and says that it "will change a lot, with no backward compatibility before 1.0". `package.blood` therefore names the exact compiler, and moving to a newer one may need changes to the code. You need Blood only to build `ng`, not to run it.

What worked well:

- The type check is fast, and it covers more than types. The signature of a function lists what it may touch, such as files, the clock or other programs. The network is not on the list of `ng`'s main function, so its Blood code cannot reach it.
- Tests can replace the outside world. Some of the tests here run on a file system or a SQLite database in memory. One lets `ng index` fail at each rename, deletion and similar step in turn, and checks that notes are never taken for those of another store.
- Tests with random input are built in, and a failing one can be replayed. Here they cover the note decoder, folder paths, loops of folders and the rules of search.
- The result is one file that needs only libraries that come with macOS.

What did not:

- **`bsqlite` cannot write to the Notes database.** It refuses any file with auto-vacuum, and Core Data, which Notes uses, turns that on. Reading works. The two statements that `--apply` runs therefore go through the SQLite library of macOS.
- `bsqlite` has to lock a database in WAL mode to read it, so it cannot open a write-protected copy of the Notes database. The Rust version could. `bsqlite` also has no `WITH RECURSIVE`.
- Running the tests is slow. Skipping helps little here, because most of the tests touch files or SQLite or use the `regex` package, and those run every time.
- The compiler needs a lot of memory: see the table above.
- `~/.cache/blood` grows outside the project, and deleting `.blood/` does not empty it. `blood cache prune --max-gb N` limits it.
- A Mac that has never built a Blood project needs `blood pkg fetch` before the first `blood build`.
- There is no code formatter yet.
- On a Mac, the compiler needs macOS 15 and Apple silicon, so `ng` lost its Intel version.

## Repeat it

You need Blood 0.0.22, cargo and about 20 minutes:

```sh
make bench
```

[`benchmarks/bench.py`](benchmarks/bench.py) explains how it measures, and `--json FILE` saves every single run.
