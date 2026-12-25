#!/usr/bin/env python3
"""Runs the Blood `ng` and the original Rust `ng` side by side and compares what they do.

    benchmarks/build-rust-baseline.sh          # once: builds the Rust version from its tag
    python3 tests/parity.py --rust PATH --blood PATH

Every case runs both programs with the same arguments on identical copies of the same synthetic
store, then compares standard output byte for byte, the exit code, and the error text. Moves with
`--apply` are compared row by row in the database afterwards.

Where the two differ on purpose, the case says why and states what the Blood version must do, so
a known difference cannot hide a new one. No real Notes store is ever opened: each run gets its
own HOME, `--db` and `--cache-dir` inside a temporary directory.

Two programs can agree and both be wrong, so decoded note text is also checked against
`stored_text` below, which shares no code with either.
"""
import argparse
import concurrent.futures
import contextlib
import gzip
import hashlib
import itertools
import json
import pathlib
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

import fixture
from fixture import add_account, add_folder, add_note, body_blob, connect, field, insert

ESC = "\x1b"


# --- Stores ---------------------------------------------------------------------------------------


def edge(path):
    """Rows that are legal in SQLite but awkward: hostile text, broken blobs, missing links, tied dates."""
    con = connect(path)
    con.executescript(fixture.SCHEMA)
    insert(con, "Z_METADATA", Z_VERSION=1, Z_UUID="FIRST-UUID")
    insert(con, "Z_METADATA", Z_VERSION=2, Z_UUID="SECOND-UUID")
    add_account(con, 1, "iCloud", "_a")
    add_account(con, 2, "Work Mail", "_b")
    add_account(con, 3, None, "_nameless")
    add_account(con, 4, " \u2003 ", "_blank")
    folders = [
        (10, "Finance", None, 1), (11, "Receipts", 10, 1), (12, "2026", 11, 1), (13, "Personal", None, 1),
        (14, "finance", 13, 1), (15, "Empty", None, 1), (20, "Finance", None, 2), (21, "Receipts", 20, 2),
        (22, "Straße", None, 2), (30, "Nameless", None, 3), (31, "Blank", None, 4), (32, "No account", None, None),
        (33, "Orphan", 9999, 1), (34, "Dangling account", None, 777), (35, f"Red{ESC}[31m\r\nAlert\u2028x", None, 1),
        (36, "Slash/Inside", None, 1), (37, "a%b_c", None, 1), (38, "  padded  ", None, 1), (39, "Trash", None, 1),
        (40, "In trash", 39, 1), (41, "ΟΔΟΣ", None, 1), (42, "Été", None, 1), (43, "Work Mail", None, 1),
    ]
    for pk, title, parent, account in folders:
        add_folder(con, pk, title, parent, account, deleted=1 if pk == 39 else 0)
    for pk, title, parent, kind in [(44, "Recently Deleted", None, 1), (45, "Old project", 44, 0), (46, "Unpaid", None, 3)]:
        add_folder(con, pk, title, parent, 1, kind=kind)

    now = 780_000_000
    big = "\n".join(f"line {i} of a long note about tides and timetables" for i in range(20_000))
    nested = field(9, b"nested candidate text")
    for _ in range(12):
        nested = field(4, nested)
    bodies = {
        "Plain body": body_blob("first line\nsecond line has Needle in it\nlast"),
        "Short body": body_blob("Hi"),
        "Three letters": body_blob("abc"),
        "Trailing space": body_blob("  padded line   \n\n  needle with padding \t \n"),
        "Unicode body": body_blob("Café in Zürich\u2028ΟΔΟΣ ends in sigma\u0085İstanbul 東京 😀"),
        "Windows breaks": body_blob("one\r\nneedle two\r\nthree"),
        "Long body": body_blob(big),
        "Styled": body_blob("Heading\nA styled needle", runs=[(7, 1), (17, 3)]),
        "Escape body": body_blob(f"{ESC}]0;title\x07 needle {ESC}[2J"),
        "Control soup": gzip.compress(field(2, bytes(range(1, 9)) * 4 + b"ab")),
        "Not gzip": b"this is not a gzip stream",
        "Empty blob": b"",
        "Truncated gzip": body_blob("needle cut short " * 20)[:-20],
        "Bad checksum": body_blob("needle bad sum")[:-8] + b"\0" * 8,
        "Empty message": gzip.compress(b""),
        "Truncated field": gzip.compress(b"\x12\x7fshort"),
        "Group wire type": gzip.compress(field(1, 5) + b"\x0b" + field(2, b"after a group")),
        "Fixed fields": gzip.compress(b"\x09" + b"\0" * 8 + b"\x15" + b"\0" * 4 + field(2, b"needle after fixed fields")),
        "Zero key": gzip.compress(field(2, b"before zero key") + b"\0" + field(2, b"needle after zero key")),
        "Invalid UTF-8": gzip.compress(field(2, b"\xff\xfe\xfd needle") + field(3, b"valid text here")),
        "Deep nesting": gzip.compress(nested),
        "Many candidates": gzip.compress(b"".join(field(2, f"candidate {i}".encode()) for i in range(400))),
        "Equal scores": gzip.compress(field(2, b"aaaa bbbb") + field(3, b"cccc dddd")),
        "Long varint": gzip.compress(b"\x10" + b"\xff" * 9 + b"\x01" + field(2, b"needle after varint")),
        "Overlong varint": gzip.compress(b"\x10" + b"\xff" * 11 + field(2, b"needle after bad varint")),
        "Mostly symbols": gzip.compress(field(2, "—…•".encode()) + field(3, b"...")),
    }
    pk = 100
    for title, blob in bodies.items():
        add_note(con, pk, title, None if pk % 3 else "stored snippet", 10 + pk % 4, now - pk * 1000.25, blob)
        pk += 1

    texts = [
        ("Needle in title", "nothing here", 10), ("lower needle", "NEEDLE upper snippet", 11), ("", "empty title", 10),
        ("No snippet", None, 12), ("Empty snippet", "", 12), ("100% sure_thing", "under_score 50%", 37),
        ("back\\slash", "C:\\Notes", 37), (f"Red{ESC}[31m title", f"snip{ESC}]52;c;AAAA\x07pet", 35),
        ("tab\tand\nbreak", "a\u0085b\u2028c\u2029d", 13), ("x" * 71, "y" * 95, 13), ("x" * 72, "y" * 96, 13),
        ("x" * 73, "y" * 97, 13), ("é" * 73, "ü" * 97, 42), ("Straßenfest", "groß", 22), ("CAFÉ", "crème BRÛLÉE", 42),
        ("ΟΔΟΣ", "ΛΟΓΟΣ", 41), ("İstanbul", "ISPARTA", 41), ("東京タワー", "カフェ", 41), ("emoji 😀 title", "👩‍👩‍👧‍👦 family", 41),
        ("  leading and trailing  ", "\u00a0nbsp\u3000ideographic", 38), ("no folder", "needle", None),
        ("missing folder", "needle", 5555), ("deleted folder", "needle", 39), ("under deleted folder", "needle", 40),
        ("other account", "needle", 20), ("unknown account", "needle", 32), ("nameless account", "needle", 30),
        ("blank account", "needle", 31), ("dangling account", "needle", 34), ("slash folder", "needle", 36),
        ("quote \" and \\ and /", "json \b\f\n\r\t\x01\x7f", 13), ("12345", "67890", 13),
    ]
    for i, (title, snippet, folder) in enumerate(texts):
        add_note(con, 200 + i, title, snippet, folder, now + i, body_blob(f"body of {title or 'untitled'}"))

    dates = [None, 0, -1, -978307200, 0.4, 0.5, 0.9995, 1.9999, 86399.999, 780_000_000, 780_000_000, 780_000_000,
             253_000_000_000, 1e18, -1e18, 700_000_000.123456]
    for i, modified in enumerate(dates):
        add_note(con, 300 + i, f"dated {i}", "tie", 15, modified)
    add_note(con, 400, "deleted needle", "gone", 10, now, body_blob("needle"), deleted=1)
    con.commit()
    con.close()


def cycles(path):
    """Folder parents that loop, as sync conflicts can leave them."""
    con = connect(path)
    con.executescript(fixture.SCHEMA)
    insert(con, "Z_METADATA", Z_VERSION=1, Z_UUID="CYCLE-UUID")
    add_account(con, 1, "iCloud", "_a")
    for pk, title, parent in [(10, "A", 11), (11, "B", 10), (12, "Self", 12), (13, "Child of A", 10), (14, "Free", None)]:
        add_folder(con, pk, title, parent, 1)
        add_note(con, 100 + pk, f"note in {title}", None, pk, 780_000_000 - pk)
    con.commit()
    con.close()


def without(path, *columns, table="ZICCLOUDSYNCINGOBJECT"):
    """The contract store with columns missing, as older Notes versions have."""
    fixture.contract(path).close()
    con = sqlite3.connect(path)
    for column in columns:
        con.execute(f"DROP INDEX IF EXISTS {table}_{column}_INDEX")
        con.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    con.commit()
    con.close()


def drop_table(path, table):
    fixture.contract(path).close()
    con = sqlite3.connect(path)
    con.execute(f"DROP TABLE {table}")
    con.commit()
    con.close()


def journal(path, mode, **options):
    con = fixture.contract(path, journal=mode, **options)
    con.commit()
    con.close()


STORES = {
    "bench": lambda p: fixture.bench(p, 1000, 1),
    "contract": lambda p: fixture.contract(p).close(),
    "edge": edge,
    "cycles": cycles,
    "legacy": lambda p: without(p, "ZPARENT", "ZACCOUNT8", "ZPARENTMODIFICATIONDATE"),
    "no-opt": lambda p: without(p, "Z_OPT"),
    "no-dates": lambda p: without(p, "ZPARENTMODIFICATIONDATE", "ZFOLDERMODIFICATIONDATE", "ZFOLDERTYPE"),
    "no-names": lambda p: without(p, "ZUSERRECORDNAME"),
    "no-metadata": lambda p: drop_table(p, "Z_METADATA"),
    "no-bodies": lambda p: drop_table(p, "ZICNOTEDATA"),
    "delete-journal": lambda p: journal(p, "delete"),
    "truncate-8k": lambda p: journal(p, "truncate", page_size=8192, auto_vacuum=1),
    "no-vacuum": lambda p: journal(p, "wal", auto_vacuum=0),
    "zero": lambda p: open(p, "wb").close(),
    "garbage": lambda p: pathlib.Path(p).write_bytes(random.Random(5).randbytes(8192)),
    "other": lambda p: sqlite3.connect(p).executescript("CREATE TABLE t(a); INSERT INTO t VALUES (1);").close(),
}


# The stores that `ng index` can index in both versions.
CACHED = ("bench", "contract", "edge", "legacy", "no-opt", "no-dates", "no-names", "delete-journal", "truncate-8k", "no-vacuum")

# Unicode White_Space, which is not quite what `str.strip()` removes.
WHITE_SPACE = "\t\n\v\f\r \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"


def stored_text(blob):
    """The text in a body: field 2 of the note, which is field 3 of the document, which is field 2 of the whole.
    None if there is no such field."""
    message = gzip.decompress(blob)
    for wanted in (2, 3, 2):
        at = 0
        while True:
            try:
                key, at = read_varint(message, at)
                size, at = read_varint(message, at)
            except IndexError:
                return None
            if key & 7 == 2:
                if key >> 3 == wanted:
                    message = message[at:at + size]
                    break
                at += size
    for line_break in "\x85\u2028\u2029":
        message = message.replace(line_break.encode(), b"\n")
    lines = [line.rstrip(WHITE_SPACE) for line in message.decode().split("\n")]
    return "\n".join(lines).strip(WHITE_SPACE)


def read_varint(message, at):
    value = shift = 0
    while True:
        value |= (message[at] & 0x7F) << shift
        shift += 7
        at += 1
        if message[at - 1] < 0x80:
            return value, at


# --- Cases ----------------------------------------------------------------------------------------


class Case:
    """One command line. Where the two versions differ on purpose, `why` is the reason, and either `blood` states
    the outcome or `like` is the command line that has the same outcome in the Rust version."""

    def __init__(self, store, *args, cache=False, env=None, stderr="same", why=None, blood=None, like=None):
        self.store, self.args, self.cache, self.env = store, args, cache, env or {}
        self.stderr, self.why, self.blood, self.like = stderr, why, blood, like
        self.cache_writer = None

    def has(self, *flags):
        return any(flag in self.args for flag in flags)

    def __str__(self):
        cached = f" [cache written by {self.cache_writer}]" if self.cache else ""
        env = "".join(f"{k}={v} " for k, v in self.env.items())
        return f"{self.store}{cached}: {env}ng {' '.join(map(repr, self.args))}"


def search_cases():
    flags = [
        [], ["--json"], ["--count"], ["--id-only"], ["--quiet"], ["--no-snippet"], ["-v"], ["-v", "--count"],
        ["--limit", "3"], ["--limit", "0"], ["-n", "99999", "--count"], ["--sort", "date"], ["-s", "title", "-n", "7"],
        ["--after", "2025-06-01"], ["--before", "2025-06-01", "--json"], ["-cq"], ["-lq"], ["--json", "--count"],
        ["--after", "2025-01-01 12:00:00", "--before", "2025-12-31 23:59:59", "-s", "title"],
    ]
    for store in ("bench", "contract", "edge"):
        for cached in (False, True):
            for query in ("needle", "garden", "invoice", "", "zzz-no-such-text"):
                for extra in flags:
                    yield Case(store, "search", query, *extra, cache=cached)

    queries = [
        "NEEDLE", "nEeDlE in", "café", "CAFÉ", "crème brûlée", "İstanbul", "istanbul", "東京", "カフェ", "😀", "👩‍👩‍👧‍👦", "straße", "GROSS",
        "%", "_", "\\", "100%", "under_score", "a%b_c", "\t", " ", "  ", "\n", "\"", "'", "'; DROP TABLE t; --", "x" * 72,
        "alpha phrase", "title", "candidate 3", "candidate 399", "after a group", "after fixed", "after zero", "after varint",
        "after bad varint", "nested candidate", "timetables", "οδος", "ΟΔΟΣ", "line 19999", "stored snippet", "untitled", "\u0085", "\u2028",
        "\x1b", "[31m", "12345", "dated", "padded", "Hi", "abc", "\u00a0nbsp", "tab\tand", "and\nbreak",
    ]
    for query in queries:
        for cached in (False, True):
            yield Case("edge", "search", query, "--json", cache=cached)
            yield Case("edge", "search", "--", query, cache=cached)

    regexes = [
        "needle", "need(le|ed)", "^needle", "needle$", r"\bneedle\b", r"\d{3,}", "[0-9]+%", "a.c", "^$", ".", "", r"\s{2,}", r"\w+\s\w+",
        r"caf\w", "é+", r"\p{Greek}+", r"\p{Han}", "[[:alpha:]]+", "[^a-z ]{3}", "(?i)NEEDLE", "(?-i)NEEDLE", "(?m)^second", "(?s)first.*last",
        "invoice [0-9]+", "(garden|harbou?r)", "x{72}", "^x{71}$", "stra(ß|ss)e", r"\\", r"\x{1F600}", "(?P<word>needle)", "a|b|c", "(?x) need le",
        "[a-c&&b-d]", r"\D+", r"[\w--\d]+", "needle|", "(a*)*", "(?U)n.*e", r"\Aneedle", r"line 1999\d\b",
    ]
    for pattern in regexes:
        for store in ("edge", "bench"):
            for cached in (False, True):
                yield Case(store, "search", "--regex", "--json", "--", pattern, cache=cached)
        yield Case("edge", "search", "-ev", "--count", "--", pattern, cache=True)
    for bad in ["(", "[a", "*", "a{2,1}", "\\", r"(a)\1", "(?=a)", "(?<=a)b", "(?z)", r"\p{Nope}", "a**{", "[z-a]", "(?P<n>a)(?P<n>b)"]:
        yield Case("contract", "search", "--regex", "--", bad, stderr="nonempty")

    folders = [
        "Finance", "Finance/Receipts", "Finance/Receipts/2026", "Receipts/2026", "2026", "iCloud", "iCloud/Finance", "iCloud/Finance/Receipts", "Work Mail",
        "Work Mail/Finance", "finance", "Personal/finance", "Receipts", "Fin", "Finance/", "/Finance", "", "Slash/Inside", "Slash", "a%b_c",
        "  padded  ", "padded", "Trash", "In trash", "account:3", "account:4", "account:777", "unknown-account", "account:3/Nameless",
        "Orphan", "Straße", "ΟΔΟΣ", "Empty", "nowhere",
    ]
    for folder in folders:
        for cached in (False, True):
            yield Case("edge", "search", "", "--folder", folder, "--json", "-n", "500", cache=cached)
            yield Case("edge", "search", "needle", "-f", folder, "--id-only", cache=cached)
    for folder in ("iCloud", "iCloud/Work", "Work", "Work/Clients", "Clients", "iCloud/Work/Clients/Acme", "On My Mac", "Archive"):
        for cached in (False, True):
            yield Case("bench", "search", "the", "--folder", folder, "--count", cache=cached)
            yield Case("bench", "search", "the", "--folder", folder, "--sort", "title", "--json", cache=cached)

    for date in ["2025-02-30", "2025-13-01", "2025-00-10", "2025-1-1", "yesterday", "", "2025-01-01T00:00:00", "2025-01-01 24:00:00",
                 "2025-01-01 00:60:00", "2025-01-01 00:00", "2024-02-29", "2023-02-29", "1900-02-29", "2000-02-29", " 2025-01-01 ", "２０２５-01-01"]:
        yield Case("edge", "search", "", "--after", date, "--count")
        yield Case("edge", "search", "", "--before", date, "--count", cache=True)
    for store in ("legacy", "no-opt", "no-dates", "no-names", "delete-journal", "truncate-8k", "no-vacuum"):
        for query in ("stripe", "alpha phrase", ""):
            yield Case(store, "search", query, "--json")
            yield Case(store, "search", query, "--json", "--folder", "Finance", cache=True)


def store_cases():
    for store in STORES:
        exact = "same" if store not in ("garbage", "no-metadata", "no-bodies") else "nonempty"
        for args in (["doctor"], ["stats"], ["folder", "list"], []):
            for json_flag in ([], ["--json"]):
                if store == "cycles" and args == ["folder", "list"]:
                    continue
                yield Case(store, *args, *json_flag, stderr=exact)
        # `compare_caches` covers indexing "edge", where the Blood version finds one more body.
        for args in (["index"], ["index", "--json"]) if store != "edge" else ():
            yield Case(store, *args, stderr=exact)
    for store in CACHED:
        yield Case(store, "doctor", cache=True)
        yield Case(store, "doctor", "--json", cache=True)
    yield Case("missing", "doctor")
    yield Case("missing", "search", "x")
    yield Case("missing", "--json")
    yield Case("missing", "folder", "mv", "a", "b", "--apply")
    yield Case("no-metadata", "search", "stripe", stderr="nonempty")


def move_cases():
    """Dry runs and refusals. `apply_cases` covers the writes."""
    folder_moves = [
        ("Finance", "Money"), ("iCloud/Finance", "Money"), ("iCloud/Finance", "Personal/Money"), ("Finance", "Personal/Finance"),
        ("Personal", "Personal"), ("Personal", "PERSONAL"), ("iCloud/Finance/Receipts", "iCloud/Receipts"),
        ("iCloud/Finance", "iCloud/Finance/Receipts/Finance"), ("iCloud/Finance", "iCloud/Finance/Again"), ("Personal/finance", "Finance"),
        ("Personal/finance", "iCloud/finance"), ("Personal", "Work Mail/Personal"), ("No account", "Renamed"), ("No account", "iCloud/Moved"),
        ("Personal", "unknown-account/Personal"), ("Nameless", "account:3/Other"), ("Nameless", "account:3"), ("Personal", "account:1/x"),
        ("Personal", "account:x"), ("Blank", "account:4/Blank2"), ("Dangling account", "Renamed"), ("Personal", "./Renamed"),
        ("Personal/finance", "./Renamed"), ("Personal", "nowhere/x"), ("nowhere", "x"), ("", "x"), ("Personal", ""), ("Personal", "/"),
        (" / Personal // finance / ", "Personal/Budget"), ("Personal", " Spaced / Name "), ("Slash/Inside", "x"), ("  padded  ", "x"), ("Orphan", "Found"),
        ("In trash", "Rescued"), ("Trash", "x"), ("Straße", "Work Mail/Strasse"), ("ΟΔΟΣ", "οδος"), ("Été", "ÉTÉ"),
        ("Receipts", "x"), ("Personal", "Work Mail/Work"), ("Empty", "Finance"), ("Empty", "FINANCE"), ("iCloud", "x"),
    ]
    for source, target in folder_moves:
        yield Case("edge", "folder", "mv", "--", source, target)
        yield Case("edge", "--json", "folder", "mv", "--", source, target)
    note_moves = [
        ("100", "iCloud/Personal"), ("x-coredata://FIRST-UUID/ICNote/p100", "Personal"), ("x-coredata://SECOND-UUID/ICNote/p100", "Personal"),
        (" 100 ", "Personal"), ("0100", "Personal"), ("+100", "Personal"), ("-1", "Personal"), ("0", "Personal"), ("99999", "Personal"),
        ("99999999999999999999", "Personal"), ("", "Personal"), ("  ", "Personal"), ("abc", "Personal"), ("x-coredata://FIRST-UUID/ICNote/p", "Personal"),
        ("x-coredata://FIRST-UUID/ICNote/p1x", "Personal"), ("x-coredata://FIRST-UUID/ICFolder/p100", "Personal"), ("400", "Personal"),
        ("100", "Finance"), ("100", "iCloud/Finance"), ("100", "Work Mail/Finance"), ("100", "nowhere"), ("100", ""), ("100", "Trash"),
        ("100", "In trash"), ("100", "No account"), ("225", "Personal"), ("221", "Personal"), ("222", "Personal"), ("223", "Personal"),
        ("224", "Work Mail/Straße"), ("207", "Personal"), ("202", "Personal"), ("212", "Été"), ("１００", "Personal"),
    ]
    for note, folder in note_moves:
        yield Case("edge", "note", "mv", "--", note, folder)
        yield Case("edge", "--json", "note", "mv", "--", note, folder)
    yield Case("legacy", "folder", "mv", "Finance", "Money")
    yield Case("legacy", "note", "mv", "1", "Personal")
    yield Case("no-dates", "folder", "mv", "Finance", "Money")
    yield Case("cycles", "folder", "mv", "Free", "Open", "--json")


def command_line_cases():
    usage = dict(stderr="nonempty")
    for args in (["bogus"], ["--bogus"], ["search"], ["search", "a", "b"], ["search", "x", "--sort", "size"], ["search", "x", "--limit", "many"],
                 ["search", "x", "--limit", "-1"], ["search", "x", "--limit", "1.5"], ["search", "x", "--limit"], ["search", "x", "-n", "1", "-n", "2"],
                 ["search", "x", "--limit", "99999999999999999999999"], ["search", "-foo"], ["search", "x", "--folder"], ["search", "x", "--regex=yes"],
                 ["doctor", "extra"], ["doctor", "--count"], ["folder"], ["note"], ["folder", "bogus"], ["folder", "mv", "a"], ["note", "mv", "1"],
                 ["folder", "mv", "a", "b", "c"], ["open"], ["index", "--force"], ["search", "x", "--db"], ["Search", "x"], ["--db="], ["--db", ""],
                 ["folder", "mv", "Finance", "Money", "--apply", "--dry-run"], ["note", "mv", "1", "Personal", "--dry-run", "--apply"]):
        yield Case("contract", *args, **usage)
    yield Case("contract", env={"NG_NOTES_DB": ""}, **usage)
    for args in (["folders", "list"], ["folder", "move", "Finance", "Money"], ["folder", "rename", "Finance", "Money"], ["notes", "mv", "1", "Personal"],
                 ["note", "move", "1", "Personal"], ["folder", "--json", "list"], ["search", "--json", "stripe"], ["search", "stripe", "-n5"],
                 ["search", "stripe", "-n=5"], ["search", "", "-f=Finance"], ["search", "--", "-f=Finance"], ["search", "stripe", "--limit=5"], ["search", "stripe", "-sdate"], ["search", "stripe", "--sort=title"],
                 ["search", "stripe", "-lv"], ["search", "stripe", "-fFinance"], ["search", "--", "--json"], ["search", "--", "-x"], ["--json", "stats"],
                 ["search", "stripe", "--id-only", "--json"], ["search", "stripe", "--count", "--id-only"], ["search", "e", "--limit", "+1"], ["search", "e", "--limit", "007"]):
        yield Case("contract", *args)
    for args in (["open", "nonsense"], ["open", ""], ["open", "x-coredata://A/ICNote/p"], ["open", "https://example.com/ICNote/p1"], ["open", "12"]):
        yield Case("contract", *args)
    for command in ([], ["doctor"], ["stats"], ["index"], ["search"], ["folder"], ["folder", "list"], ["folder", "mv"], ["note"], ["note", "mv"], ["open"]):
        yield Case("contract", *command, "--help", why="help text was rewritten", blood=(0, None))
        yield Case("contract", "help", *command, why="help text was rewritten", blood=(0, None))
    yield Case("contract", "--version", why="new version number", blood=(0, b"ng 0.2.0\n"))
    yield Case("contract", "-V", why="new version number", blood=(0, b"ng 0.2.0\n"))
    yield Case("contract", "search", "stripe", "--count", "--json", "--json", why="a repeated switch is accepted", blood=(0, b"1\n"))


def open_cases(root):
    """`ng open` with stand-ins for the macOS `open` command, so Notes.app never starts."""
    note = "x-coredata://FIXTURE-UUID/ICNote/p1"
    for name, script in (("works", 'echo "opened $# $*"'), ("fails", "echo no such note >&2; exit 1"), ("dies", "kill -9 $$")):
        folder = root / f"open-{name}"
        folder.mkdir()
        (folder / "open").write_text(f"#!/bin/sh\n{script}\n")
        (folder / "open").chmod(0o755)
        for args in (["open", note], ["open", note, "--json"], ["open", f"  {note} "]):
            yield Case("missing", *args, env={"PATH": f"{folder}:/usr/bin:/bin"})
    yield Case("missing", "open", note, env={"PATH": str(root / "nowhere")}, stderr="nonempty")


def different_on_purpose():
    yield Case("no-bodies", "search", "stripe", "--count", why="a title search no longer needs the body table", blood=(0, b"1\n"))
    why = "Recently Deleted and Smart Folders are left alone"
    for target in ("Recently Deleted", "Recently Deleted/Old project", "Unpaid"):
        yield Case("edge", "note", "mv", "100", target, "--json", why=why, blood=(1, b""))
        yield Case("edge", "folder", "mv", target, "Personal/x", why=why, blood=(1, b""))
        yield Case("edge", "folder", "mv", "Empty", f"{target}/x", why=why, blood=(1, b""))
    # The Rust version says "not found" here. Both print nothing on standard output and exit with 1.
    yield Case("bench", "folder", "mv", "Work/Clients/Acme", "Archive/Acme", stderr="nonempty",
               why="a target parent that several accounts have is called ambiguous")
    for cached in (False, True):
        yield Case("edge", "search", "οδοσ", "--count", cache=cached, why="both Greek sigmas match each other",
                   blood=(0, b"2\n" if cached else b"1\n"))

    # Spellings that only the Blood version knows. Each has to do what the longer one does.
    for args, like in [
        (["folder", "ls"], ["folder", "list"]), (["folders", "ls", "--json"], ["folders", "list", "--json"]),
        (["grep", "stripe"], ["search", "stripe"]), (["find", "stripe", "--json"], ["search", "stripe", "--json"]),
        (["search", "-i", "stripe"], ["search", "stripe"]), (["search", "stripe", "--ignore-case", "-c"], ["search", "stripe", "-c"]),
        (["folder", "mv", "Finance", "Money", "--dry-run"], ["folder", "mv", "Finance", "Money"]),
        (["note", "mv", "1", "Personal", "--dry-run", "--json"], ["note", "mv", "1", "Personal", "--json"]),
    ]:
        yield Case("contract", *args, like=like, why="an alias or option that is new")


def fuzz_cases(count, seed):
    """Random queries, patterns and flags over all three searchable stores."""
    rng = random.Random(seed)
    words = fixture.WORDS + ["needle", "Needle", "body", "title", "café", "東京", "invoice", "%", "_", "dated", "x", " "]
    atoms = [r"\w+", r"\d", ".", "[aeiou]", "[^ ]", r"\s", "(a|e)", "n", "the", r"\b", "é", "[A-F]", "(?:in|on)"]
    for _ in range(count):
        args = ["search"]
        if rng.random() < 0.4:
            query = "".join(rng.choice(atoms) + rng.choice(["", "", "+", "*", "?", "{2}", "{1,3}"]) for _ in range(rng.randint(1, 4)))
            query = query.replace(r"\b+", r"\b").replace(r"\b*", r"\b").replace(r"\b?", r"\b").replace(r"\b{2}", r"\b").replace(r"\b{1,3}", r"\b")
            args.append("--regex")
        else:
            query = " ".join(rng.choice(words) for _ in range(rng.choice([1, 1, 1, 2])))
            start = rng.randrange(max(1, len(query) // 2))
            query = query[start:start + rng.randint(1, 12)]
        for flag, chance in [("--json", 0.5), ("--count", 0.15), ("--id-only", 0.15), ("--invert-match", 0.2), ("--no-snippet", 0.1)]:
            if rng.random() < chance:
                args.append(flag)
        if rng.random() < 0.4:
            args += ["--limit", str(rng.choice([1, 2, 5, 50, 10000]))]
        if rng.random() < 0.3:
            args += ["--sort", rng.choice(["date", "title"])]
        if rng.random() < 0.2:
            args += ["--after", f"20{rng.randint(20, 26)}-{rng.randint(1, 12):02}-{rng.randint(1, 28):02}"]
        if rng.random() < 0.2:
            args += ["--before", f"20{rng.randint(20, 26)}-{rng.randint(1, 12):02}-{rng.randint(1, 28):02}"]
        if rng.random() < 0.2:
            args += ["--folder", rng.choice(["iCloud", "Work", "iCloud/Work", "Finance", "Finance/Receipts", "Personal", "On My Mac"])]
        yield Case(rng.choice(["bench", "edge", "contract"]), *args, "--", query, cache=rng.random() < 0.6)


def apply_cases():
    """(name, store, arguments, what else is happening to the store)."""
    for store in ("contract", "delete-journal", "truncate-8k", "no-vacuum"):
        yield "rename", store, ["folder", "mv", "Finance", "Money", "--apply"], None
        yield "nest", store, ["folder", "mv", "Finance/Receipts", "Personal/Receipts 2026", "--apply", "--json"], None
        yield "move a note", store, ["note", "mv", "1", "Personal", "--apply", "--json"], None
    yield "open elsewhere", "contract", ["folder", "mv", "Finance", "Money", "--apply"], "open"
    yield "uncheckpointed log", "contract", ["note", "mv", "1", "iCloud/Finance/Receipts", "--apply"], "wal"
    yield "locked for a second", "contract", ["note", "mv", "2", "Finance", "--apply"], "locked for 1 s"
    yield "locked for good", "contract", ["folder", "mv", "Finance", "Money", "--apply"], "locked"
    yield "to top level", "contract", ["folder", "mv", "Finance/Receipts/Trips", "iCloud/Trips", "--apply"], None
    yield "change case", "contract", ["folder", "mv", "Finance", "FINANCE", "--apply"], None
    yield "accents and quotes", "contract", ["folder", "mv", "Finance", "Café 'n' \"Co\" 😀; --", "--apply"], None
    yield "no change", "contract", ["folder", "mv", "Finance", "Finance", "--apply"], None
    yield "note already there", "contract", ["note", "mv", "1", "Finance", "--apply", "--json"], None
    yield "cycle", "contract", ["folder", "mv", "Finance", "Finance/Receipts/Finance", "--apply"], None
    yield "duplicate", "contract", ["folder", "mv", "Finance", "personal", "--apply"], None
    yield "missing column", "no-opt", ["folder", "mv", "Finance", "Money", "--apply"], None
    yield "missing column, no change", "no-opt", ["folder", "mv", "Finance", "Finance", "--apply"], None
    yield "missing date column", "no-dates", ["note", "mv", "1", "Personal", "--apply"], None
    yield "hostile names", "edge", ["folder", "mv", f"Red{ESC}[31m\r\nAlert\nx", "Calm", "--apply"], None
    yield "null version", "edge", ["note", "mv", "100", "iCloud/Empty", "--apply"], "null-opt"
    yield "large store", "bench", ["folder", "mv", "iCloud/Work", "iCloud/Archive/Work", "--apply", "--json"], None


# --- Running --------------------------------------------------------------------------------------


class Tool:
    """One of the two programs, with its own copy of every store."""

    def __init__(self, name, binary, root):
        self.name, self.binary, self.root = name, str(pathlib.Path(binary).resolve()), root / name
        self.stores, self.home = self.root / "stores", self.root / "home"
        self.home.mkdir(parents=True)

    def run(self, args, db=None, cache=None, env=None):
        full = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "NG_NOTES_DB": str(db or self.root / "unset"), **(env or {})}
        lead = ["--cache-dir", str(cache)] if cache else []
        done = subprocess.run([self.binary, *lead, *args], env=full, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        return done.returncode, self.neutral(done.stdout), self.neutral(done.stderr)

    def neutral(self, output):
        """Output with this tool's own directory replaced, so paths compare equal."""
        return output.replace(str(self.root).encode(), b"<ROOT>")


def split_hints(err):
    """Standard error of the Blood version as (its `ng: hint:` lines, the rest). The Rust version has no hints."""
    lines = err.splitlines(keepends=True)
    return [[line for line in lines if line.startswith(b"ng: hint: ") == wanted] for wanted in (True, False)]


def without_cache_report(out):
    """`ng doctor` output without what the Blood version adds about the cache."""
    out = re.sub(rb'\ncache: .+\nnext: (ng index|ng search "query")\n$', b'\nnext: ng search "query"\n', out)
    return re.sub(rb',\n  "cached_notes": .+,\n  "indexed_at": .+\n}\n$', b"\n}\n", out)


def without_folder_tip(err):
    """An error text without the command that the Blood version adds to "folder path not found"."""
    return re.sub(rb"(folder path not found: '.*')\. See ng folder list\.\n$", rb"\1\n", err, flags=re.DOTALL)


def digest(folder, store):
    return hashlib.sha256((folder / f"{store}.sqlite").read_bytes()).hexdigest()


class Suite:
    def __init__(self, rust, blood, root):
        self.root = root
        self.rust, self.blood = Tool("rust", rust, root), Tool("blood", blood, root)
        self.failures, self.same, self.differs = [], 0, {}
        self.cached = {}
        self.lock = threading.Lock()

    def build_stores(self):
        source = self.root / "source"
        source.mkdir()
        for name, build in STORES.items():
            build(str(source / f"{name}.sqlite"))
        for tool in (self.rust, self.blood):
            shutil.copytree(source, tool.stores)
        self.source = source

    def build_caches(self):
        """Each version indexes each store. Then each gets a copy of both caches, so a cached search proves that
        both read a file the same way, whichever of them wrote it."""
        for name in CACHED:
            made = {}
            for tool in (self.rust, self.blood):
                cache = tool.root / "made" / name
                tool.run(["index"], tool.stores / f"{name}.sqlite", cache)
                made[tool.name] = {file: tool.neutral((cache / file).read_bytes()) for file in ("notes.jsonl", "manifest.json")}
            self.compare_caches(name, made["rust"], made["blood"])
            for writer, files in made.items():
                records = [json.loads(line) for line in files["notes.jsonl"].splitlines() if line]
                self.cached[writer, name] = {record["db_id"]: record for record in records}
            for reader, (writer, files) in itertools.product((self.rust, self.blood), made.items()):
                folder = reader.root / "caches" / writer / name
                folder.mkdir(parents=True)
                for file, content in files.items():
                    (folder / file).write_bytes(content.replace(b"<ROOT>", str(reader.root).encode()))

    def compare_caches(self, name, rust, blood):
        manifests = [json.loads(files["manifest.json"]) for files in (rust, blood)]
        for manifest in manifests:
            manifest.pop("indexed_at_unix")
        with contextlib.closing(sqlite3.connect(self.source / f"{name}.sqlite")) as con:
            blobs = dict(con.execute("SELECT note.Z_PK, ZDATA FROM ZICCLOUDSYNCINGOBJECT note JOIN ZICNOTEDATA data ON ZNOTEDATA = data.Z_PK"))
        lines = [files["notes.jsonl"].split(b"\n") for files in (rust, blood)]
        problems = [] if len(lines[0]) == len(lines[1]) else ["a different number of notes"]
        gained = 0
        for old, new in zip(*lines):
            if old == new:
                continue
            before, after = json.loads(old), json.loads(new)
            # Bodies may differ in one way: the Blood version has the text alone, without the bytes in front of it.
            text = stored_text(blobs[after["db_id"]])
            right = after["body"] == text if text else before["body"].endswith(after["body"]) and before["body"][0] == '"'
            if {**before, "body": 0} != {**after, "body": 0} or not right:
                problems.append(f"note {after['db_id']}: {before} and {after}")
            gained += before["body"] is None
            self.differ("short notes: text without the protobuf bytes around it")
        manifests[0]["body_notes"] += gained
        if manifests[0] != manifests[1]:
            problems.append(f"manifests {manifests}")
        self.record(f"{name}: files written by ng index", not problems, f"   {problems[:3]}")

    def record(self, label, ok, detail=""):
        with self.lock:
            if ok:
                self.same += 1
            else:
                self.failures.append(f"{label}\n{detail}")

    def differ(self, why):
        with self.lock:
            self.differs[why] = self.differs.get(why, 0) + 1

    def compare(self, case):
        results = []
        for tool in (self.rust, self.blood):
            cache = tool.root / "caches" / case.cache_writer / case.store if case.cache else tool.root / "no-cache" / str(id(case))
            args = case.like if case.like and tool is self.rust else case.args
            results.append(tool.run(args, tool.stores / f"{case.store}.sqlite", cache, case.env))
        (rust_code, rust_out, rust_err), (code, out, err) = results
        hints, err = map(b"".join, split_hints(err))
        why = case.why
        if case.has("doctor") and out != (out := without_cache_report(out)):
            why = "ng doctor also describes the cache"
        if err != (err := without_folder_tip(err)):
            why = "an unknown folder is answered with the command that lists them"
        if rust_out != out and code < 2 and case.has("--folder", "-f") and (code, out) == self.search_below(case):
            rust_code, rust_out, why = code, out, "--folder with the name of a nested folder covers its subfolders"
        if rust_out != out and case.has("--regex", "-e", "-ev") and self.differ_in_snippets(case, rust_out, out):
            out, why = rust_out, "--regex shows the body line that matched"
        if hints and (case.has("--quiet", "-q", "-cq", "-lq") or not case.has("search", "grep", "find")):
            self.record(str(case), False, f"   unexpected {hints!r}")
            return
        if case.blood:
            want_code, want_out = case.blood
            ok = code == want_code and (want_out is None or out == want_out) and (rust_code, rust_out) != (code, out)
            if ok:
                self.differ(case.why)
                return
        else:
            ok = (rust_code, rust_out) == (code, out)
            ok = ok and (rust_err == err if case.stderr == "same" else bool(rust_err) == bool(err))
            if ok and why:
                self.differ(why)
                return
        self.record(str(case), ok, f"   rust  {rust_code} {rust_out[-700:]!r} {rust_err[-400:]!r}\n   blood {code} {out[-700:]!r} {err[-400:]!r}")

    def search_below(self, case):
        """What a search with `--folder` should print: whatever the Rust version finds without it, less the notes
        that do not have the folder's names one after the other in their path."""
        folder, limit, rest = None, 20, []
        args = iter(case.args)
        for arg in args:
            if arg in ("--folder", "-f"):
                folder = next(args)
            elif arg in ("--limit", "-n"):
                limit = max(1, min(int(next(args)), 10_000))
            elif arg not in ("--json", "--id-only", "--count"):
                rest.append(arg)
        cache = self.rust.root / "caches" / case.cache_writer / case.store if case.cache else self.rust.root / "no-cache" / "below"
        everything = ["--json", *rest[:1], "--limit", "10000", *rest[1:]]
        hits = json.loads(self.rust.run(everything, self.rust.stores / f"{case.store}.sqlite", cache)[1])
        hits = [hit for hit in hits if f"/{folder}/" in f"/{hit.get('account_path', hit['folder'])}/"]
        if case.has("--count"):
            out = f"{len(hits)}\n"
        elif case.has("--id-only"):
            out = "".join(f"{hit['id']}\n" for hit in hits[:limit])
        else:
            out = json.dumps(hits[:limit], indent=2, ensure_ascii=False) + "\n"
        return (0 if hits else 1), out.encode()

    def differ_in_snippets(self, case, old, new):
        """Whether two results of a --regex search differ in snippets alone, and each new one is text of its note."""
        if not case.has("--json"):
            old, new = ([line for line in out.split(b"\n") if not line.startswith(b"  ")] for out in (old, new))
            return old == new
        old, new = json.loads(old), json.loads(new)
        if [{**hit, "snippet": 0} for hit in old] != [{**hit, "snippet": 0} for hit in new]:
            return False
        notes = self.cached[case.cache_writer, case.store]
        return all(hit["snippet"] in (note["snippet"], *map(str.strip, (note["body"] or "").split("\n")))
                   for hit in new for note in [notes[hit["db_id"]]])

    def compare_apply(self, name, store, args, meanwhile):
        outcomes = []
        for tool in (self.rust, self.blood):
            folder = pathlib.Path(tempfile.mkdtemp(dir=tool.root))
            db = folder / "store.sqlite"
            shutil.copyfile(self.source / f"{store}.sqlite", db)
            with busy(db, meanwhile):
                code, out, err = tool.run(args, db, folder / "cache")
            err = without_folder_tip(err)
            outcomes.append((code, out.replace(folder.name.encode(), b"X"), err.replace(folder.name.encode(), b"X"), *snapshot(db)))
        rust, blood = outcomes
        problems = [label for label, a, b in zip(("exit code", "output", "error", "rows", "modification dates", "integrity"), rust, blood) if a != b]
        self.record(f"apply, {name} ({store}): ng {' '.join(map(repr, args))}", not problems,
                    f"   differs in {problems}\n   rust  {rust[:3]} {rust[4:]}\n   blood {blood[:3]} {blood[4:]}")

    def check_reads_change_nothing(self):
        """No store changed during the run, and one reader on an idle store leaves no file beside it.

        Several readers at once can leave an empty `-shm` file, which SQLite removes the next time it opens the
        store. The Rust version left `-shm` and `-wal` after every read.
        """
        changed = [name for name in STORES if digest(self.source, name) != digest(self.blood.stores, name)]
        self.record("reading never changes a store", not changed, f"   changed {changed}")
        for args in (["doctor"], ["search", "stripe"], ["index"], ["folder", "list"], ["folder", "mv", "Finance", "Money"]):
            folder = pathlib.Path(tempfile.mkdtemp(dir=self.blood.root))
            shutil.copyfile(self.source / "contract.sqlite", folder / "store.sqlite")
            self.blood.run(args, folder / "store.sqlite", self.blood.root / "quiet-cache")
            left = sorted(p.name for p in folder.iterdir())
            self.record(f"ng {' '.join(args)} leaves nothing beside the store", left == ["store.sqlite"], f"   found {left}")

    def check_overlapping_runs(self, runs=60):
        """Agents index and search at the same time. In the Rust version, half of such index runs failed, and some
        searches read a cache that was only partly written."""
        db, cache = self.blood.stores / "bench.sqlite", self.blood.root / "shared-cache"
        self.blood.run(["index"], db, cache)

        def run(i):
            if i % 3:
                return self.blood.run(["index"], db, cache)[0] == 0
            return self.blood.run(["search", "", "--count"], db, cache) == (0, b"1000\n", b"")

        with concurrent.futures.ThreadPoolExecutor(12) as pool:
            good = sum(pool.map(run, range(runs)))
        self.record("overlapping index runs and searches", good == runs, f"   {runs - good} of {runs} went wrong")

    def check_reads_during_writes(self, rounds=150):
        """Notes keeps writing while `ng` reads. Every commit moves a note between two folders, so a torn read shows."""
        db = self.blood.root / "live.sqlite"
        shutil.copyfile(self.source / "contract.sqlite", db)
        stop, commits = threading.Event(), [0]

        def write():
            con = sqlite3.connect(db, timeout=30)
            while not stop.is_set():
                pk = 1000 + commits[0]
                add_note(con, pk, "live", None, 10, 800_000_001)
                con.execute("DELETE FROM ZICCLOUDSYNCINGOBJECT WHERE Z_PK = ?", (pk - 1 if commits[0] else -1,))
                con.commit()
                commits[0] += 1
                if commits[0] % 50 == 0:
                    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            con.close()

        writer = threading.Thread(target=write)
        writer.start()
        while commits[0] < 5:
            time.sleep(0.001)
        try:
            seen = [self.blood.run(["search", "live", "--count"], db, self.blood.root / "live-cache") for _ in range(rounds)]
        finally:
            stop.set()
            writer.join()
        bad = [s for s in seen if s[:2] != (0, b"1\n")]
        self.record(f"{rounds} reads during {commits[0]} commits", not bad, f"   {len(bad)} bad reads, first {bad[:1]}")
        return commits[0]


@contextlib.contextmanager
def busy(db, how):
    """Holds the store the way Notes might while `ng` writes to it."""
    if how is None:
        yield
        return
    con = sqlite3.connect(db, timeout=30, check_same_thread=False, isolation_level=None)
    release = None
    if how == "wal":
        con.execute("PRAGMA wal_autocheckpoint = 0")
        con.execute("UPDATE ZICCLOUDSYNCINGOBJECT SET ZSNIPPET = 'only in the log' WHERE Z_PK = 2")
    elif how == "null-opt":
        con.execute("UPDATE ZICCLOUDSYNCINGOBJECT SET Z_OPT = NULL")
    elif how.startswith("locked"):
        con.execute("BEGIN IMMEDIATE")
        if how == "locked for 1 s":
            release = threading.Timer(1, lambda: con.execute("ROLLBACK"))
            release.start()
    else:
        con.execute("SELECT COUNT(*) FROM ZICCLOUDSYNCINGOBJECT").fetchone()
    try:
        yield
    finally:
        if release:
            release.join()
        con.close()


DATE_COLUMNS = ("ZPARENTMODIFICATIONDATE", "ZFOLDERMODIFICATIONDATE")


def snapshot(db):
    """Every row, with fresh modification dates replaced by "now" once they are checked to be recent."""
    con = sqlite3.connect(db)
    names = [r[1] for r in con.execute("PRAGMA table_info(ZICCLOUDSYNCINGOBJECT)")]
    rows, dates = [], []
    for row in con.execute("SELECT * FROM ZICCLOUDSYNCINGOBJECT ORDER BY Z_PK"):
        row = dict(zip(names, row))
        for column in DATE_COLUMNS:
            stamp = row.get(column)
            if stamp is not None and abs(stamp + fixture.APPLE_EPOCH - time.time()) < 60:
                row[column] = "now"
                dates.append((row["Z_PK"], column))
        rows.append(row)
    rows += list(con.execute("SELECT * FROM ZICNOTEDATA ORDER BY Z_PK"))
    health = [con.execute(f"PRAGMA {p}").fetchone()[0] for p in ("integrity_check", "auto_vacuum", "journal_mode", "page_size")]
    con.close()
    return rows, dates, health


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rust", required=True, help="the original ng")
    parser.add_argument("--blood", required=True, help="the ng under test")
    parser.add_argument("--fuzz", type=int, default=600, help="random searches to add (default 600)")
    parser.add_argument("--seed", type=int, default=1, help="seed for the random searches")
    parser.add_argument("--jobs", type=int, default=8, help="cases to run at once (default 8)")
    args = parser.parse_args()

    started = time.time()
    with tempfile.TemporaryDirectory(prefix="ng-parity-") as folder:
        suite = Suite(args.rust, args.blood, pathlib.Path(folder).resolve())
        suite.build_stores()
        suite.build_caches()
        cases = [*search_cases(), *store_cases(), *move_cases(), *command_line_cases(), *open_cases(suite.root),
                 *different_on_purpose(), *fuzz_cases(args.fuzz, args.seed)]
        writers = itertools.cycle(("rust", "blood"))
        for case in cases:
            if case.cache:
                case.cache_writer = next(writers)
        applies = list(apply_cases())
        with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            work = [pool.submit(suite.compare_apply, *a) for a in applies] + [pool.submit(suite.compare, c) for c in cases]
            for done in work:
                done.result()
        suite.check_reads_change_nothing()
        suite.check_reads_during_writes()
        suite.check_overlapping_runs()

    for failure in suite.failures[:40]:
        print(f"FAIL {failure}")
    on_purpose = sum(suite.differs.values())
    total = suite.same + on_purpose + len(suite.failures)
    print(f"{total} comparisons in {time.time() - started:.0f} s: {suite.same} the same, {on_purpose} different on purpose, {len(suite.failures)} failed")
    for why, count in sorted(suite.differs.items()):
        print(f"  {count:3} {why}")
    return 1 if suite.failures else 0


if __name__ == "__main__":
    sys.exit(main())
