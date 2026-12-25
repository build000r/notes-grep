#!/usr/bin/env python3
"""Synthetic Apple Notes databases for the tests, the benchmarks and the examples in the docs.

    python3 tests/fixture.py OUT.sqlite                    1,000 notes, 3 accounts
    python3 tests/fixture.py --notes 200 --seed 7 OUT.sqlite
    python3 tests/fixture.py --demo OUT.sqlite             the few readable notes the README shows

Every row is invented. Nothing here opens, copies or looks for a real Notes store, and the
same arguments always produce the same rows.

The file is shaped like a Core Data store: WAL journal, `auto_vacuum=INCREMENTAL`, 4 KiB pages,
one wide ZICCLOUDSYNCINGOBJECT table for accounts, folders and notes, and gzipped protobuf
bodies in ZICNOTEDATA. The auto-vacuum mode matters: some SQLite engines read such a file but
refuse to write it, and a plain `sqlite3.connect()` fixture would hide that.
"""
import argparse
import gzip
import os
import random
import sqlite3

APPLE_EPOCH = 978307200
UUID = "5EED0000-F1C7-4000-8000-00000000CAFE"

# A subset of the column names Notes uses, in declaration order. `ng` reads about a dozen;
# the rest keep rows realistically wide.
COLUMNS = """
Z_PK INTEGER PRIMARY KEY, Z_ENT INTEGER, Z_OPT INTEGER, ZCRYPTOITERATIONCOUNT INTEGER,
ZISPASSWORDPROTECTED INTEGER, ZMARKEDFORDELETION INTEGER, ZMINIMUMSUPPORTEDNOTESVERSION INTEGER,
ZNEEDSINITIALFETCHFROMCLOUD INTEGER, ZNEEDSTOBEFETCHEDFROMCLOUD INTEGER, ZCLOUDSTATE INTEGER,
ZACCOUNT INTEGER, ZACCOUNT1 INTEGER, ZTYPE INTEGER, ZSECTION INTEGER, ZLOCATION INTEGER,
ZMEDIA INTEGER, ZNOTE INTEGER, ZPARENTATTACHMENT INTEGER, ZVERSION INTEGER, ZACCOUNT2 INTEGER,
ZACCOUNT3 INTEGER, ZACCOUNTTYPE INTEGER, ZACCOUNTDATA INTEGER, ZATTACHMENTVIEWTYPE INTEGER,
ZHASCHECKLIST INTEGER, ZHASCHECKLISTINPROGRESS INTEGER, ZISPINNED INTEGER, ZPAPERSTYLETYPE INTEGER,
ZACCOUNT7 INTEGER, ZFOLDER INTEGER, ZNOTEDATA INTEGER, ZTITLESOURCEATTACHMENT INTEGER,
ZFOLDERTYPE INTEGER, ZIMPORTEDFROMLEGACY INTEGER, ZSORTORDER INTEGER, ZOWNER INTEGER,
ZACCOUNT8 INTEGER, ZPARENT INTEGER, ZCREATIONDATE TIMESTAMP, ZMODIFICATIONDATE TIMESTAMP,
ZCREATIONDATE1 TIMESTAMP, ZMODIFICATIONDATE1 TIMESTAMP, ZFOLDERMODIFICATIONDATE TIMESTAMP,
ZPARENTMODIFICATIONDATE TIMESTAMP, ZIDENTIFIER VARCHAR, ZPASSWORDHINT VARCHAR, ZSUMMARY VARCHAR,
ZTITLE VARCHAR, ZTYPEUTI VARCHAR, ZURLSTRING VARCHAR, ZTITLE1 VARCHAR, ZSNIPPET VARCHAR,
ZTITLE2 VARCHAR, ZNESTEDTITLEFORSORTING VARCHAR, ZNAME VARCHAR, ZUSERRECORDNAME VARCHAR,
ZACCOUNTIDENTIFIER VARCHAR, ZCRYPTOINITIALIZATIONVECTOR BLOB, ZCRYPTOTAG BLOB, ZMERGEABLEDATA BLOB
"""

SCHEMA = f"""
CREATE TABLE Z_METADATA (Z_VERSION INTEGER PRIMARY KEY, Z_UUID VARCHAR(255), Z_PLIST BLOB);
CREATE TABLE Z_PRIMARYKEY (Z_ENT INTEGER PRIMARY KEY, Z_NAME VARCHAR, Z_SUPER INTEGER, Z_MAX INTEGER);
CREATE TABLE ZICCLOUDSYNCINGOBJECT ({COLUMNS});
CREATE TABLE ZICNOTEDATA (Z_PK INTEGER PRIMARY KEY, Z_ENT INTEGER, Z_OPT INTEGER, ZNOTE INTEGER,
    ZCRYPTOINITIALIZATIONVECTOR BLOB, ZCRYPTOTAG BLOB, ZDATA BLOB);
CREATE INDEX ZICCLOUDSYNCINGOBJECT_Z_ENT_INDEX ON ZICCLOUDSYNCINGOBJECT (Z_ENT);
CREATE INDEX ZICCLOUDSYNCINGOBJECT_ZACCOUNT8_INDEX ON ZICCLOUDSYNCINGOBJECT (ZACCOUNT8);
CREATE INDEX ZICCLOUDSYNCINGOBJECT_ZFOLDER_INDEX ON ZICCLOUDSYNCINGOBJECT (ZFOLDER);
CREATE INDEX ZICCLOUDSYNCINGOBJECT_ZNOTEDATA_INDEX ON ZICCLOUDSYNCINGOBJECT (ZNOTEDATA);
CREATE INDEX ZICCLOUDSYNCINGOBJECT_ZPARENT_INDEX ON ZICCLOUDSYNCINGOBJECT (ZPARENT);
CREATE INDEX ZICNOTEDATA_ZNOTE_INDEX ON ZICNOTEDATA (ZNOTE);
"""

ENT_ACCOUNT, ENT_FOLDER, ENT_NOTE, ENT_NOTEDATA = 14, 15, 12, 19

ACCOUNTS = {
    "iCloud": """Notes|Work|Work/Clients|Work/Clients/Acme|Work/Clients/Acme/Invoices|Work/Clients/Globex
        |Work/Meetings|Work/Hiring|Personal|Personal/Travel|Personal/Travel/2025|Personal/Travel/2026
        |Personal/Health|Personal/Recipes|Personal/Recipes/Baking|Finance|Finance/Receipts|Finance/Taxes
        |Finance/Taxes/2025|Reading|Reading/Papers|Archive|Archive/2024""",
    "On My Mac": "Notes|Scratch|Scratch/Ideas|Archive",
    "Example Mail": "Notes|Newsletters",
}

TITLES = [
    "Sprint retro {n}", "Client call: {who}", "Packing list for {city}", "Refund request #{n}",
    "Invoice {n} follow-up", "{dish} (serves {m})", "Reading notes: {topic}", "Weekly plan, week {m}",
    "Ideas for {topic}", "Interview loop: candidate {n}", "Garden log {m}", "{city} itinerary",
    "Postmortem: {topic}", "Gift ideas", "Budget {n}", "Café list, {city}", "Questions for {who}",
    "Workshop outline: {topic}", "Book club: chapter {m}", "Bug triage {n}",
]
WHO = ["Acme", "Globex", "Initech", "Umbrella Bakery", "Northwind", "Contoso"]
CITY = ["Lisbon", "Kyoto", "Oaxaca", "Tromsø", "Montréal", "Hobart", "İzmir", "São Paulo"]
DISH = ["Miso soup", "Focaccia", "Lentil dal", "Crème brûlée", "Tomato galette", "Jollof rice"]
TOPIC = ["cache invalidation", "soil health", "onboarding", "sourdough", "typography", "tide tables",
         "incident review", "color theory", "backup strategy", "trail maintenance"]
WORDS = """the a to of and in for with on from we they it this next last each more less after before
agenda budget calendar deadline draft estimate feedback goal handoff idea journal keyboard ledger
meeting notebook outline paragraph question receipt schedule ticket update vendor window yield
review confirm send check compare measure repeat simplify archive collect plant water bake
coffee garlic basil lemon flour butter tomato onion pepper rice
north harbor bridge station museum garden river trail summit market
latency throughput rollback snapshot index query parser encoder buffer kernel""".split()
EXTRAS = ["résumé reviewed", "naïve estimate", "☕ first", "東京 station lockers", "Größe prüfen",
          "price: 40 €", "½ cup", "contact@example.com", "https://example.com/plan", "— see above"]

# The demo store's folders, and its notes from newest to oldest: the folder, then the lines of the note.
DEMO_FOLDERS = "Notes|Work|Work/Clients|Work/Clients/Acme|Personal|Personal/Travel|Personal/Recipes|Finance|Finance/Receipts|Archive"
DEMO_NOTES = [
    ("Work/Clients/Acme", "Acme kickoff|Goals for the first month|Invoices go to billing@acme.example, net 30|Next call on Thursday"),
    ("Finance/Receipts", "Kettle refund|Stopped heating after three weeks|Order 4417, refund promised by Friday"),
    ("Personal/Travel", "Flight to Lisbon|TP 1363, seat 14A|Hotel: ask for a late checkout|Invoice for the hotel is due on arrival"),
    ("Work/Clients/Acme", "Invoice 2041|1,200 EUR, sent on 3 March|Paid on 28 March"),
    ("Personal/Recipes", "Focaccia|500 g flour, 400 ml water, 10 g salt|Rest overnight in the fridge"),
    ("Notes", "Garden|Move the tomatoes to the sunny side|Order more basil"),
    ("Finance/Receipts", "Train tickets|Invoice 7730 for the March trips"),
    ("Archive", "Old Wi-Fi setup|Router is in the hall cupboard"),
]


def varint(n):
    out = bytearray()
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)
    return bytes(out)


def field(number, payload):
    """One protobuf field: an int becomes a varint, bytes become a length-delimited value."""
    if isinstance(payload, int):
        return varint(number << 3) + varint(payload)
    return varint(number << 3 | 2) + varint(len(payload)) + payload


def body_blob(text, runs=()):
    """A gzipped note body: Store{2: Document{2: version, 3: Note{2: text, 5: runs}}}."""
    note = field(2, text.encode())
    for length, style in runs:
        note += field(5, field(1, length) + field(2, field(1, style)))
    return gzip.compress(field(2, field(2, 0) + field(3, note)), 6, mtime=0)


def connect(path, journal="wal", auto_vacuum=2, page_size=4096):
    con = sqlite3.connect(path)
    con.execute(f"PRAGMA page_size={page_size}")
    con.execute(f"PRAGMA auto_vacuum={auto_vacuum}")
    con.execute(f"PRAGMA journal_mode={journal}")
    return con


def insert(con, table, **row):
    names = ", ".join(row)
    con.execute(f"INSERT INTO {table} ({names}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))


def add_account(con, pk, name, record):
    insert(con, "ZICCLOUDSYNCINGOBJECT", Z_PK=pk, Z_ENT=ENT_ACCOUNT, Z_OPT=1, ZNAME=name,
           ZUSERRECORDNAME=record, ZMARKEDFORDELETION=0)


def add_folder(con, pk, title, parent, account, deleted=0, kind=0):
    """`kind` is 0 for an ordinary folder, 1 for Recently Deleted and 3 for a Smart Folder."""
    insert(con, "ZICCLOUDSYNCINGOBJECT", Z_PK=pk, Z_ENT=ENT_FOLDER, Z_OPT=1, ZTITLE2=title,
           ZPARENT=parent, ZACCOUNT8=account, ZMARKEDFORDELETION=deleted, ZFOLDERTYPE=kind)


def add_note(con, pk, title, snippet, folder, modified, blob=None, deleted=0):
    data_pk = None
    if blob is not None:
        data_pk = pk + 100_000
        insert(con, "ZICNOTEDATA", Z_PK=data_pk, Z_ENT=ENT_NOTEDATA, Z_OPT=1, ZNOTE=pk, ZDATA=blob)
    insert(con, "ZICCLOUDSYNCINGOBJECT", Z_PK=pk, Z_ENT=ENT_NOTE, Z_OPT=1, ZTITLE1=title, ZSNIPPET=snippet,
           ZFOLDER=folder, ZNOTEDATA=data_pk, ZCREATIONDATE1=modified, ZMODIFICATIONDATE1=modified,
           ZMARKEDFORDELETION=deleted)


def sentence(rng):
    words = [rng.choice(WORDS) for _ in range(rng.randint(4, 14))]
    if rng.random() < 0.08:
        words.insert(rng.randrange(len(words)), rng.choice(EXTRAS))
    if rng.random() < 0.02:
        words.append(f"invoice {rng.randint(1000, 9999)}")
    return " ".join(words).capitalize() + rng.choice([".", ".", ".", "?", ""])


def bench(path, notes=1000, seed=1):
    """The benchmark store: `notes` live notes, 29 folders up to four deep, 3 accounts."""
    rng = random.Random(seed)
    con = connect(path)
    con.executescript(SCHEMA)
    insert(con, "Z_METADATA", Z_VERSION=1, Z_UUID=UUID)
    folders, pk = [], 1
    for name, spec in ACCOUNTS.items():
        account, ids = pk, {}
        add_account(con, pk, name, f"_synthetic_{pk}")
        for full in (part.strip() for part in spec.split("|")):
            pk += 1
            parent, _, title = full.rpartition("/")
            add_folder(con, pk, title, ids.get(parent), account)
            ids[full] = pk
            folders.append(pk)
        pk += 1
    trash = pk
    add_folder(con, trash, "Recently Deleted", None, 1, deleted=1)

    for n in range(notes + notes // 40):
        deleted = int(n >= notes)
        title = rng.choice(TITLES).format(n=rng.randint(1, 999), m=rng.randint(1, 52), who=rng.choice(WHO),
                                          city=rng.choice(CITY), dish=rng.choice(DISH), topic=rng.choice(TOPIC))
        lines = [title]
        # Mostly short notes with a long tail, like a real collection.
        for _ in range(min(400, int(rng.lognormvariate(2.6, 0.9)) + 1)):
            lines.append(rng.choice(["- ", "", "", "• "]) + " ".join(sentence(rng) for _ in range(rng.randint(1, 4))))
        text = "\n".join(lines)
        runs = [(len(line) + 1, rng.randint(0, 5)) for line in lines]
        blob = body_blob(text, runs)
        if n % 97 == 13:
            blob = None  # never synced
        elif n % 89 == 7:
            blob = rng.randbytes(180)  # locked note: ciphertext, not gzip
        modified = 700_000_000 + rng.random() * 120_000_000
        add_note(con, 1000 + n, title, lines[1][:120], trash if deleted else rng.choice(folders), modified, blob, deleted)
    con.commit()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.close()


def demo(path):
    """A handful of readable notes, for the examples in the docs."""
    con = connect(path)
    con.executescript(SCHEMA)
    insert(con, "Z_METADATA", Z_VERSION=1, Z_UUID=UUID)
    add_account(con, 1, "iCloud", "_synthetic_1")
    add_account(con, 2, "On My Mac", "_synthetic_2")
    ids = {}
    for pk, full in enumerate(DEMO_FOLDERS.split("|"), 3):
        parent, _, title = full.rpartition("/")
        add_folder(con, pk, title, ids.get(parent), 1)
        ids[full] = pk
    add_folder(con, 20, "Notes", None, 2)
    for n, (folder, text) in enumerate(DEMO_NOTES):
        lines = text.split("|")
        add_note(con, 101 + n, lines[0], lines[1], ids[folder], 800_000_000 - 90_000 * n, body_blob("\n".join(lines)))
    con.commit()
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    con.close()


def contract(path, **options):
    """Two notes and four folders: the store the Rust integration tests were written against."""
    con = connect(path, **options)
    con.executescript(SCHEMA)
    insert(con, "Z_METADATA", Z_VERSION=1, Z_UUID="FIXTURE-UUID")
    add_account(con, 12, "iCloud", "_fixture")
    add_folder(con, 10, "Finance", None, 12)
    add_folder(con, 11, "Personal", None, 12)
    add_folder(con, 20, "Receipts", 10, 12)
    add_folder(con, 21, "Trips", 20, 12)
    add_note(con, 1, "Stripe refund", "Refund receipt follow-up", 10, 800_000_000,
             body_blob("cache-only alpha phrase lives in the body"))
    add_note(con, 2, "Garden list", "Tomatoes and irrigation", 11, 700_000_000,
             body_blob("cache-only beta phrase lives in the body"))
    con.commit()
    return con


def main():
    parser = argparse.ArgumentParser(description="Write a synthetic Apple Notes database.")
    parser.add_argument("out")
    parser.add_argument("--notes", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--demo", action="store_true", help="a few readable notes instead")
    args = parser.parse_args()
    if os.path.exists(args.out):
        parser.error(f"{args.out} already exists")
    if args.demo:
        demo(args.out)
        print(f"wrote {args.out}: {len(DEMO_NOTES)} notes")
    else:
        bench(args.out, args.notes, args.seed)
        print(f"wrote {args.out}: {args.notes} notes, seed {args.seed}, {os.path.getsize(args.out)} bytes")


if __name__ == "__main__":
    main()
