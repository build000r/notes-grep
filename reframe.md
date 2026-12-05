# Reframe: notes-grep

_Source description_ (`README.md`, opening paragraphs and the body-decoder paragraph):

> `notes-grep` is a local-first Apple Notes search CLI. The package installs a short binary named `ng`. The target shape is: `xf` for Apple Notes, with `rg`-style search ergonomics. This repo is intentionally not a fork of `xf`; Apple Notes has a different data model, and the first product boundary is a clean Notes search tool with guarded folder-management commands. … The body decoder gzip-decodes Apple Notes `ZICNOTEDATA.ZDATA` blobs and walks their protobuf wire fields for UTF-8 note text. … Tantivy, semantic search, attachments, and OCR/table text are deferred.

**What the code actually does.** `ng` opens Apple's `NoteStore.sqlite` read-only. It gunzips each body blob and walks the protobuf bytes, keeping the longest readable string. It writes every note to one JSONL file and searches that file line by line, by substring or regex. There is no index and no ranking: hits come back newest first. Two commands (`folder mv`, `note mv`) write guarded `UPDATE`s straight into Apple's live database.

Where the code and the description differ:
- The cache is checked only against the database *path* (`cache_matches_db` in `src/cli.rs`). It is never checked against the database's *contents*.
- A body that fails to decode silently becomes "no body" (`decode_note_body(data).ok().flatten()` in `src/notes.rs`). About 1.5% of notes have no body (`docs/proof-apple-notes-access.md`), and nothing records why.
- The README says "search tool", but a large share of `src/notes.rs` (the plan and apply code for moves), plus most of `src/folder.rs`, serves writes.

## Which problem is this?

The description could name three different problems:

1. **Personal full-text search over a derived index.** Term: **inverted index**. Telling sign: the hard questions are query semantics, ranking, latency and keeping the index fresh. Success is "I find the note I meant."
2. **Forensic artifact parsing of an undocumented app store.** Term: **schema drift**. Telling sign: the hard questions are decoding blobs correctly and surviving every macOS and iOS schema change. Success is "every note's true text is recovered, with provenance."
3. **Out-of-band mutation of another app's synced database.** Term: **optimistic concurrency control**. Telling sign: the hard questions are not corrupting the store, not fighting Notes.app, and making iCloud carry the change. Success is "the move shows up on every device and nothing is lost."

**Pick: problem 1.** The README leads with "search CLI" and "`rg`-style search ergonomics". The CLI contract describes a read-heavy loop (search, open, refine), and the deferred roadmap (Tantivy, BM25, MCP, semantic) is all search. Problem 2 is the *ingestion stage* of problem 1, so its top terms rank high below. Problem 3 is real in the code and the organizer skill pushes toward it, but the non-goals ("No note edit/delete", no folder create or delete) keep it secondary. Its two most important terms are included because getting them wrong loses data.

## Expert terms

Ranked by how much each would change what gets built.

1. **Change data capture (CDC) / index freshness**: noticing what changed in the source of truth and updating only that part of a derived index.
   - *Names:* "searches the warmed JSONL cache when it exists". Today, freshness is checked by path only. After any edit in Notes.app, or any `ng note mv --apply`, search silently returns stale text and folders.
   - *Example:* Debezium "ingests changes from a different database by using that database's features for change data capture (CDC)" ([Debezium features](https://debezium.io/documentation/reference/stable/features.html)). That is log-based CDC, which "can capture deletes". Here you cannot hook Apple's log, so you need a polling signal, and polling misses things a log would not.
   - *Ask an agent for:* "Store a content fingerprint in `manifest.json`: note count, max `ZMODIFICATIONDATE1`, and the size and mtime of `NoteStore.sqlite` and its `-wal` file. On search, compare it and warn or auto-reindex when it differs. Re-index notes whose modification date is past the stored high-water mark, and also diff the set of note IDs (to catch deletions) and refresh every note's folder pointer." The high-water mark alone is not enough: `ng note mv --apply` sets `ZFOLDERMODIFICATIONDATE`, not `ZMODIFICATIONDATE1`, so it would miss `ng`'s own moves. Note that SQLite's [`PRAGMA data_version`](https://www.sqlite.org/pragma.html#pragma_data_version) is "only meaningful to compare … from the same database connection", so a one-shot CLI cannot persist it. It fits only a long-lived process such as an MCP server.

2. **Schema drift**: the source "often change[s] metadata. Fields, columns, and, types can be added, removed, or changed", so consumers bound to fixed column names break ([Azure Data Factory: schema drift](https://learn.microsoft.com/en-us/azure/data-factory/concepts-data-flow-schema-drift)).
   - *Names:* "Apple Notes has a different data model", and the `Unrecognized Notes database schema` exit code. The code hard-codes `ZACCOUNT8`, `ZTITLE1`, `ZTITLE2` and `ZMODIFICATIONDATE1`.
   - *Example:* the reference Notes parser detects the store version ("Guessed Notes Version: 15") and switches columns per version. Its note-account column moves from `ZACCOUNT2` to `ZACCOUNT3`, `ZACCOUNT4` and `ZACCOUNT7` across iOS releases ([apple_cloud_notes_parser README](https://github.com/threeplanetssoftware/apple_cloud_notes_parser), [AppleNoteStore.rb](https://raw.githubusercontent.com/threeplanetssoftware/apple_cloud_notes_parser/master/lib/AppleNoteStore.rb)). `ng` uses `ZACCOUNT8` on *folders*. That may be correct for this Mac, but nothing proves it for other versions.
   - *Ask an agent for:* "Add a store-version detector to `ng doctor`, map logical fields to physical columns per version, and build schema-only fixture databases for each macOS version we claim. Refuse writes on any version we have not mapped."

3. **Wire format vs. `.proto` schema**: the wire format is the raw tagged bytes; the `.proto` schema says what each field means. Without the schema, "the name and declared type for each field can only be determined on the decoding end." Decode against the schema instead of guessing from raw wire bytes.
   - *Names:* "walks their protobuf wire fields for UTF-8 note text". `body.rs` keeps every printable length-delimited field and picks the longest by `text_score`. The wire format cannot tell those fields apart: the LEN type covers "string, bytes, embedded messages, packed repeated fields" ([protobuf encoding](https://protobuf.dev/programming-guides/encoding/)).
   - *Example:* the reverse-engineered schema is `NoteStoreProto.document(2) → Document.note(3) → Note.note_text(2)`, with `repeated AttributeRun attribute_run = 5` carrying links, checklist state and `attachment_info` ([notestore.proto](https://github.com/threeplanetssoftware/apple_cloud_notes_parser/blob/master/proto/notestore.proto)). "The lengths of all of the messages in field 5 always added up to the length of the text" ([Ciofeca Forensics, The Protobuf](https://ciofecaforensics.com/2020/09/18/apple-notes-revisited-protobuf/)).
   - *Ask an agent for:* "Decode `note_text` by exact field path, and fall back to the heuristic only when that path is missing. Count how often the two disagree on my store. Then index attribute runs, so search can filter on links, unchecked checklist items and attachment types."

4. **Inverted index (full-text index)**: a map from each term to the documents that contain it, so a query reads posting lists instead of every document.
   - *Names:* "Tantivy … deferred", and the linear JSONL scan in `search_indexed_notes`. Google's "Code Search used an inverted index to identify candidate documents to be searched" ([Russ Cox](https://swtch.com/~rsc/regexp/regexp4.html)).
   - *Example:* SQLite FTS5 stores a "full-text index" and supports "external content" tables ([SQLite FTS5](https://www.sqlite.org/fts5.html)). The content table must be "within the same database" and kept current by you, for example with triggers. So the index must be a sidecar database that `ng` owns. It cannot point into Apple's store. FTS5 is already compiled in: the `rusqlite` `bundled` feature builds SQLite with `-DSQLITE_ENABLE_FTS5`.
   - *Ask an agent for:* "Replace `notes.jsonl` with `notes.db`, a regular table plus an FTS5 index, written atomically by `ng index`. Keep the JSONL export as an optional `--format jsonl`."

5. **Trigram index**: an inverted index over every 3-character substring, so substring and regex queries can use an index.
   - *Names:* "`rg`-style search ergonomics" and `--regex`. A word index would break today's substring semantics. A trigram index keeps them.
   - *Example:* Google Code Search turned each regex into "a query of ANDs and ORs" over trigrams, then ran the full regex only on the candidates ([Russ Cox, Regular Expression Matching with a Trigram Index](https://swtch.com/~rsc/regexp/regexp4.html)). FTS5's `trigram` tokenizer gives "indexed GLOB and LIKE pattern matching" ([SQLite FTS5](https://www.sqlite.org/fts5.html)).
   - *Ask an agent for:* "Use an FTS5 trigram table for literal queries, and a regex-to-trigram prefilter for `--regex`." Know the limits on the same page:
     - In a full-text query, substrings under 3 characters "do not match any rows". Only LIKE and GLOB fall back to a linear scan. So `ng` must route short queries to its own scan.
     - `LIKE … ESCAPE` is not indexed, and the current fallback SQL uses `ESCAPE`.
     - Turning on `remove_diacritics` disables indexed LIKE and GLOB.

6. **Optimistic concurrency control (version check)**: the write commits only if the row still has the version you read. Otherwise it reports a conflict.
   - *Names:* "guarded folder-management commands", and the `Z_OPT = COALESCE(Z_OPT, 0) + 1` in both apply paths. The pattern "prevents conflicts between concurrent business transactions by detecting a conflict and rolling back" ([Fowler, Optimistic Offline Lock](https://martinfowler.com/eaaCatalog/optimisticOfflineLock.html)).
   - *Example:* in Core Data SQLite stores, `Z_OPT` is "the version number of the data record. Each modification to the data will cause this value to increment by one" (a gist about Apple's Reminders store, quoting another article: [gist](https://gist.github.com/0xdevalias/ccc2b083ff58b52aa701462f2cfb3cc8)). An open-source Core Data reimplementation "updates and deletes WHERE Z_OPT matches", and says this is tested against Apple's Core Data ([FreeCoreData PR #53](https://github.com/ashalkhakov/FreeCoreData/pull/53)). That is not verified on Notes itself.
   - *Ask an agent for:* "Capture `Z_OPT` for the note or folder in the move plan, and add `AND Z_OPT = ?planned` to the apply `UPDATE`. If 0 rows are updated, report 'changed since plan'." The apply `UPDATE` already re-checks values (for example `ZFOLDER = source`) and requires exactly 1 updated row. That is a value-based guard. The gap is that `ng` bumps `Z_OPT` but never compares it, so a concurrent edit to some other column goes unnoticed.

7. **Single-table inheritance (entity discriminator)**: one table holds the rows for a whole class hierarchy ([Fowler, Single Table Inheritance](https://martinfowler.com/eaaCatalog/singleTableInheritance.html)). A type column says which class each row is.
   - *Names:* "Apple Notes has a different data model". Notes, folders and accounts all live in `ZICCLOUDSYNCINGOBJECT`, and `ng` tells them apart by which columns are non-null (`ZTITLE1 IS NOT NULL` means a note, `ZTITLE2 IS NOT NULL` means a folder). The reference parser does the same.
   - *Example:* in Core Data stores, `Z_PRIMARYKEY` maps each `Z_ENT` value to an entity name, and `Z_SUPER` explains why subclasses share one table. Shown for Reminders, not Notes ([Reminders gist](https://gist.github.com/0xdevalias/ccc2b083ff58b52aa701462f2cfb3cc8)).
   - *Ask an agent for:* "Read-only: list `Z_PRIMARYKEY` names and check that the `Z_ENT` values for note-like and folder-like entities select exactly the rows our null-column rules select. If they agree, use `Z_ENT` in every query, especially the write paths, so a future entity with a `ZTITLE1` column cannot be mistaken for a note."

8. **BM25 (ranked retrieval)**: a standard relevance score built from term frequency, inverse document frequency and document length.
   - *Names:* "a clean Notes search tool". Today the order is `ORDER BY note.ZMODIFICATIONDATE1 DESC`, and the 20-hit default cuts off by date, not relevance.
   - *Example:* Tantivy lists "BM25 scoring (the same as Lucene)" and "Incremental indexing" ([Tantivy](https://github.com/quickwit-oss/tantivy)). FTS5 ships a `bm25()` function with per-column weights.
   - *Ask an agent for:* "Add `--sort relevance` using BM25, with the title weighted above the body. Make it the default for word queries, and keep date order for `--regex`."

9. **Saved plan vs. speculative plan (TOCTOU)**: a speculative plan only describes changes. A saved plan is the exact thing you later apply.
   - *Names:* "previews a folder rename … `--apply` writes". The dry run and `--apply` are separate runs, and apply re-plans from scratch, so the approved preview and the executed change can differ. That is a time-of-check to time-of-use gap: "The product checks the state of a resource before using that resource", and the resource can change in between ([CWE-367](https://cwe.mitre.org/data/definitions/367.html)).
   - *Example:* Terraform's `plan -out` writes a file "which you can later execute by passing the file to `terraform apply`"; without it you get "a speculative plan" ([terraform plan](https://developer.hashicorp.com/terraform/cli/commands/plan)).
   - *Ask an agent for:* "`ng note mv … --plan-out moves.json` and `ng apply moves.json`. The apply refuses any row whose `Z_OPT`, folder or title moved since the plan. This also gives the organizer skill a batch file it can review."

10. **Retrieval evaluation benchmark**: a fixed set of queries with known right answers, used to score search methods against each other.
    - *Names:* "Tantivy, semantic search … are deferred". The research doc says semantic search must first beat "exact/BM25 search on real queries", but nothing in the repo can measure that.
    - *Example:* BEIR benchmarks 10 retrieval systems over 18 datasets and finds "BM25 is a robust baseline" ([BEIR, arXiv 2104.08663](https://arxiv.org/abs/2104.08663)).
    - *Ask an agent for:* "Build a private 30–50 query set from my own searches, each with the note IDs I expected. Report recall@10 and MRR for substring, BM25 and any future embedding backend. Store only IDs, never note text."

11. **Unicode normalization and diacritic folding**: rewriting equivalent strings to one form, so precomposed and decomposed text match. "Two equivalent strings will have precisely the same normalized form" ([UAX #15](https://unicode.org/reports/tr15/)).
    - *Names:* the "case-insensitive" matching in `contains_case_insensitive`. It handles lowercase expansion but not NFC versus NFD, and not `café` versus `cafe`.
    - *Example:* FTS5's `unicode61` tokenizer removes diacritics by default, so "A", "a", "À" and "à" are equivalent ([SQLite FTS5](https://www.sqlite.org/fts5.html)).
    - *Ask an agent for:* "NFC-normalize both the query and the body at index time. Add an opt-in `--fold-diacritics`, and document that it does not combine with indexed trigram LIKE."

12. **Snippet generation with highlighting**: a result preview cut around where the query terms match, with the matches marked.
    - *Names:* the snippet lines in human output. `best_snippet` returns the first whole body line that contains the query, with no window and no highlight.
    - *Example:* Tantivy's `SnippetGenerator` builds a snippet from the sections containing the search terms, "stitched together with '…'", with a 150-character default ([tantivy::snippet](https://docs.rs/tantivy/latest/tantivy/snippet/index.html)).
    - *Ask an agent for:* "Return a ~150-character window around the best match, with match offsets in `--json`, so agents can quote exactly the right text."

## Neighboring fields

**Digital forensics (mobile and desktop artifact parsing).** This field has parsed `NoteStore.sqlite` for years.
- *Carries over:* detect the store version before reading, decode protobuf by schema, test against a corpus per OS version, and work on a copy. The reference parser's rule is that the input "will be copied to the output directory and the copy, not the original, will be opened" ([apple_cloud_notes_parser](https://github.com/threeplanetssoftware/apple_cloud_notes_parser)).
- *Where it breaks:* forensics wants deleted and historical data, provenance and completeness, and never writes. `ng` wants current state, millisecond queries, and it does write.
- *Terms that come back:* schema drift, wire format vs. `.proto` schema, single-table inheritance.

**Code search (Google Code Search, ripgrep).** The same shape: regex over a corpus, made fast with an index.
- *Carries over:* the trigram index, regex-to-trigram candidate filtering, literal prefilters, and `rg`'s flag and exit-code conventions, which `ng` already copies.
- *Where it breaks:* code lives in files with mtimes, so freshness is cheap. Notes live as rows inside another app's database, with no per-note change feed. Queries are prose rather than identifiers, so ranking and diacritics matter more.
- *Terms that come back:* trigram index, inverted index, change data capture.

**Sync clients for replicated documents (CloudKit, CRDTs).** Anything that writes Apple Notes data has to coexist with the sync engine.
- *Carries over:* a third-party iCloud Notes client reports that the body is Apple's `topotext` CRDT. It also reports that naive writes cause failures: a note "silently set `Deleted=1`", and records "get trashed within minutes" after racing "Mac's notesync housekeeping" ([Notes-Of-Fruit](https://github.com/ericmigi/Notes-Of-Fruit)). The lesson for `ng`: treat Apple's bookkeeping (`Z_OPT`, modification dates, sync state) as part of the contract, not decoration.
- *Where it breaks:* that client writes bodies through CloudKit. `ng` changes only a folder pointer in the local store. The evidence is about the CloudKit side, and nothing confirms the local `ZDATA` is the same CRDT form.
- *Terms that come back:* optimistic concurrency control, saved plan / TOCTOU.

## What you didn't mention but should care about

- **The cache defeats the permission boundary.** Notes' database sits behind Full Disk Access. `ng index` copies every note's full plaintext into `~/Library/Application Support/notes-grep/notes.jsonl`, outside that protected container, so any process running as you can read it. Decide whether that is acceptable. If not, restrict the file mode, offer an in-memory mode, or encrypt the cache. This matters most because the launch plan centers on a "privacy-safe" story.
- **Whether iCloud carries a direct-DB move is unproven.** `--apply` edits the local store while Notes.app may be running and syncing. Nothing in the repo shows the move reaching other devices, surviving a Notes.app restart, or not being reverted. Prove it on a throwaway account before the organizer skill drains a real Inbox. Also take a backup copy of `NoteStore.sqlite` and its WAL files before any batch apply.
- **There is no undo.** A batch of moves leaves no reverse log. Writing `{note, from, to, Z_OPT}` for each apply makes a bad batch reversible.
- **Silent extraction failures.** A decode error becomes `body: None`, and the about 1.5% of notes without a body are unexplained. Report a reason per note: locked (password-protected), empty, decode error, or over the size limit.
- **What is not indexed:** attachments, table contents (the parser renders tables from embedded objects, not from the `note_text` string), checklist done state, link targets, and locked notes. Search results should say when a note's match coverage is partial.
- **ID portability.** `x-coredata://<store-uuid>/ICNote/p<Z_PK>` is local to this store file. It is not the same on another Mac or after a store rebuild. If agents persist IDs, check whether a sync-level identifier exists and is stable.
- **Concurrent access.** Reading and writing a live database owned by another process can hit `SQLITE_BUSY`, especially if the store is in WAL mode (not checked here). Write paths need a busy timeout and a clear "Notes is writing, retry" error.

## Rewritten description

**Today:** `notes-grep` (`ng`) is a local-first **full-text search** CLI over a **derived cache** of Apple Notes. It reads Apple's Core Data store (`NoteStore.sqlite`) read-only, with fixed column names. It pulls body text from the protobuf **wire format** by heuristic (longest readable string). It linear-scans a JSONL copy by substring or regex and returns hits in date order. The cache's freshness is checked by database path only. Two guarded write commands move folders and notes by direct `UPDATE`, with value-based re-checks and a dry run by default.

**Target:** `ng` detects the store version to survive **schema drift**. It decodes `note_text` and attribute runs against the reverse-engineered **`.proto` schema**. It keeps a sidecar **inverted index** (SQLite FTS5 with a **trigram tokenizer**), so `rg`-style literal and regex queries keep substring semantics at indexed speed. Short queries fall back to a scan. Results can be **BM25-ranked**, with **highlighted snippets**, over **NFC-normalized** text. A stored content fingerprint plus an ID-set diff (polling-style **change data capture**) tells `ng` when the index is stale. Search quality is measured against a private **retrieval evaluation set** before any semantic backend ships. Moves become **saved plans** applied with **optimistic concurrency control** on `Z_OPT`. If `Z_ENT` proves to separate notes from folders on this store, queries use it instead of null-column guesses. Each batch leaves an undo log, and iCloud propagation is proven before the organizer runs moves at scale. Attachments and OCR/table text stay deferred.
