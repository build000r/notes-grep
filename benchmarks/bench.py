#!/usr/bin/env python3
"""Measures the Blood ng against the Rust version it replaced.

    rust=$(benchmarks/build-rust-baseline.sh | tail -1)
    blood build ng.main -o /tmp/ng
    python3 benchmarks/bench.py runtime --rust "$rust" --blood /tmp/ng     # about a minute
    python3 benchmarks/bench.py builds                                     # about 20 minutes

The two versions take turns, so whatever else the machine is doing slows both alike. Each table gives the median
wall time, with the fastest run in parentheses, and the median CPU time, which a busy machine changes less.
`--json FILE` also saves every single measurement, each with the load average at that moment.

`runtime` runs both programs on the same synthetic store from tests/fixture.py. `builds` compiles committed code
in a temporary directory: HEAD, and the last Rust commit. "Nothing cached" means no compiled code of any kind, with
the dependencies already downloaded. Blood also keeps compiled objects in ~/.cache/blood, which outlive the build
directory, so it gets a temporary home folder. Cargo keeps nothing like that. Every edit makes a version that
neither compiler has seen.
"""
import argparse
import json
import os
import pathlib
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

REPO = pathlib.Path(__file__).resolve().parent.parent
RUST_COMMIT = "deff4af655039a4b8222cbdf053e99c30176f51e"

RUNTIME = {
    "index": ["index"],
    "search invoice": ["search", "invoice"],
    "search --regex 'invoice [0-9]+'": ["search", "--regex", "invoice [0-9]+"],
    "search --count garden": ["search", "--count", "garden"],
    "search --json invoice": ["search", "--json", "invoice"],
    "search garden, never indexed": ["--cache-dir", "never-indexed", "search", "garden"],
    "folder list": ["folder", "list"],
    "folder mv, dry run": ["folder", "mv", "Work/Clients/Acme", "iCloud/Archive/Acme"],
    "note mv, dry run": ["note", "mv", "1000", "iCloud/Archive"],
    "--version": ["--version"],
}

# The same line in both: the weight of a space when the decoder picks which text is the note. Each edit adds 1 to it.
EDITED = {"rust": ("src/body.rs", r"(?<=\* )5\d\d(?=;)"), "blood": ("src/body.blood", r"\b5\d\d\b")}


def measure(command, cwd, env=None, log=os.devnull):
    """Wall seconds, CPU seconds and peak memory of `command` and everything it started."""
    with open(log, "wb") as out:
        started = time.perf_counter()
        child = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=out)
        _, status, usage = os.wait4(child.pid, 0)
        wall = time.perf_counter() - started
    child.returncode = os.waitstatus_to_exitcode(status)
    if child.returncode != 0:
        tail = pathlib.Path(log).read_text(errors="replace")[-2000:] if log != os.devnull else ""
        sys.exit(f"{' '.join(map(str, command))} ended with {child.returncode}\n{tail}")
    peak = usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)
    return {"wall": wall, "cpu": usage.ru_utime + usage.ru_stime, "peak": peak, "load": os.getloadavg()[0]}


class Results:
    def __init__(self):
        self.runs = {}

    def add(self, step, tool, result):
        self.runs.setdefault(step, {}).setdefault(tool, []).append(result)

    def table(self, scale, unit):
        def cell(tool, step):
            runs = self.runs[step].get(tool)
            if not runs:
                return "same | same"
            wall = [r["wall"] * scale for r in runs]
            return f"{statistics.median(wall):.1f} ({min(wall):.1f}) | {statistics.median(r['cpu'] * scale for r in runs):.1f}"

        print(f"| | Rust, {unit} | Rust CPU | Blood, {unit} | Blood CPU |\n|---|---:|---:|---:|---:|")
        for step in self.runs:
            print(f"| {step} | {cell('rust', step)} | {cell('blood', step)} |")

    def memory_table(self):
        def cell(runs):
            return f"{max(run['peak'] for run in runs) / 1e6:,.1f}" if runs else "same"

        print("\n| | Rust, peak MB | Blood, peak MB |\n|---|---:|---:|")
        for step, runs in self.runs.items():
            print(f"| {step} | {cell(runs.get('rust'))} | {cell(runs['blood'])} |")

    def load(self):
        loads = [run["load"] for step in self.runs.values() for runs in step.values() for run in runs]
        return f"load average {min(loads):.0f} to {max(loads):.0f}, median {statistics.median(loads):.0f}"


def runtime(args, results):
    tools = {"rust": args.rust, "blood": args.blood}
    with tempfile.TemporaryDirectory(prefix="ng-bench-") as tmp:
        store = pathlib.Path(tmp, "store.sqlite")
        subprocess.run([sys.executable, REPO / "tests/fixture.py", "--notes", str(args.notes), store], check=True, stdout=subprocess.DEVNULL)
        env = {}
        for tool in tools:
            home = pathlib.Path(tmp, tool)
            home.mkdir()
            shutil.copy(store, home / "store.sqlite")
            env[tool] = {"HOME": str(home), "NG_NOTES_DB": str(home / "store.sqlite"), "PATH": "/usr/bin:/bin"}
            tools[tool] = str(pathlib.Path(tools[tool]).resolve())
            measure([tools[tool], "index"], home, env[tool])
        for turn in range(args.runs):
            for step, words in RUNTIME.items():
                for tool in sorted(tools, reverse=turn % 2 == 0):
                    results.add(step, tool, measure([tools[tool], *words], pathlib.Path(tmp, tool), env[tool]))
    results.table(1000, "ms")
    results.memory_table()
    print(f"\n{args.notes} notes, {args.runs} runs each")


def disk_mb(path):
    return int(subprocess.run(["du", "-sk", path], check=True, capture_output=True, text=True).stdout.split()[0]) / 1024


def builds(args, results):
    with tempfile.TemporaryDirectory(prefix="ng-builds-") as tmp:
        root = {tool: pathlib.Path(tmp, tool) for tool in ("rust", "blood")}
        for tool, commit in (("rust", RUST_COMMIT), ("blood", "HEAD")):
            root[tool].mkdir()
            source = subprocess.run(["git", "-C", REPO, "archive", commit], check=True, capture_output=True).stdout
            subprocess.run(["tar", "-x", "-C", root[tool]], check=True, input=source)
        home = pathlib.Path(tmp, "home")
        home.mkdir()
        blood = os.path.realpath(shutil.which("blood"))
        env = {"rust": {**os.environ}, "blood": {**os.environ, "HOME": str(home), "BLOOD_TOOLCHAIN": "local", "BLOOD_TOOLCHAIN_AUTO": "0"}}
        env["blood"].pop("XDG_CACHE_HOME", None)
        built = {"rust": root["rust"] / "target", "blood": root["blood"] / ".blood"}
        log = pathlib.Path(tmp, "log")
        subprocess.run(["cargo", "fetch", "--locked"], cwd=root["rust"], check=True, capture_output=True)
        subprocess.run([blood, "pkg", "fetch"], cwd=root["blood"], env=env["blood"], check=True, capture_output=True)

        def delete_build_directory(tool):
            shutil.rmtree(built[tool], ignore_errors=True)

        def delete_everything(tool):
            delete_build_directory(tool)
            if tool == "blood":
                shutil.rmtree(home / ".cache/blood/objs")

        def edit(tool):
            name, number = EDITED[tool]
            path = root[tool] / name
            text, count = re.subn(number, lambda old: str(int(old[0]) + 1), path.read_text())
            assert count == 1, f"{name} has {count} numbers like {number}"
            path.write_text(text)

        def step(name, commands, prepare=lambda tool: None, rounds=args.edits):
            for turn in range(rounds):
                for tool in sorted(commands, reverse=turn % 2 == 0):
                    prepare(tool)
                    results.add(name, tool, measure(commands[tool], root[tool], env[tool], log))
                    ran.setdefault(name, {})[tool] = tests_run(log.read_text(errors="replace"))
                    disk.setdefault(name, {})[tool] = disk_mb(built[tool])

        ran, disk = {}, {}
        release = {"rust": ["cargo", "build", "--release", "--locked"], "blood": [blood, "build", "ng.main", "-o", "ng"]}
        check = {"rust": ["cargo", "check", "--locked"], "blood": [blood, "check"]}
        test = {"rust": ["cargo", "test", "--locked"], "blood": [blood, "test"]}
        (home / ".cache/blood/objs").mkdir(parents=True, exist_ok=True)
        step("release build, nothing cached", release, delete_everything, args.cleans)
        binary = {"rust": root["rust"] / "target/release/ng", "blood": root["blood"] / "ng"}
        size = {tool: path.stat().st_size for tool, path in binary.items()}
        step("release build, build directory deleted", {"blood": release["blood"]}, delete_build_directory, args.cleans)
        step("all tests, nothing cached", test, delete_everything, args.cleans)
        for tool in check:
            measure(check[tool], root[tool], env[tool], log)
        step("check after a one-line edit", check, edit)
        step("all tests after a one-line edit", test, edit)
        step("all tests again, no edit", test)
        objects = disk_mb(home / ".cache/blood/objs")

    results.table(1, "s")
    print("\n| | Rust | Blood |\n|---|---:|---:|")
    print(f"| release binary, bytes | {size['rust']:,} | {size['blood']:,} |")
    first, last = "release build, nothing cached", "all tests again, no edit"
    print(f"| build directory after a release build, MB | {disk[first]['rust']:.0f} | {disk[first]['blood']:.0f} |")
    print(f"| build directory after the tests and {2 * args.edits} edits, MB | {disk[last]['rust']:.0f} | {disk[last]['blood']:.0f} |")
    print(f"| objects in ~/.cache/blood by then, MB | none | {objects:.0f} |")
    for name, tests in ran.items():
        if "tests" in name:
            print(f"| tests run, {name} | {tests['rust']} | {tests['blood']} |")
    results.memory_table()
    print(f"\n{args.cleans} runs of each of the first three steps, {args.edits} of the others")


def tests_run(output):
    """How many tests ran, and how many were skipped because nothing they reach had changed."""
    if blood := re.search(r"^ok .*executed=(\d+)(?:.* cached=(\d+))?", output, re.MULTILINE):
        return blood[1] + (f", {blood[2]} skipped" if blood[2] else "")
    return sum(map(int, re.findall(r"^test result: ok\. (\d+) passed", output, re.MULTILINE)))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(required=True)
    run = commands.add_parser("runtime", help="time both programs on the same store")
    run.add_argument("--rust", required=True, help="the Rust ng")
    run.add_argument("--blood", required=True, help="the Blood ng")
    run.add_argument("--notes", type=int, default=1000)
    run.add_argument("--runs", type=int, default=40)
    run.set_defaults(measure=runtime)
    build = commands.add_parser("builds", help="time clean builds, checks and test runs")
    build.add_argument("--cleans", type=int, default=3)
    build.add_argument("--edits", type=int, default=5)
    build.set_defaults(measure=builds)
    for command in (run, build):
        command.add_argument("--json", help="also save every measurement here")
    args = parser.parse_args()

    results = Results()
    args.measure(args, results)
    print(f"{platform.platform()}, {os.cpu_count()} cores, {results.load()}")
    if args.json:
        pathlib.Path(args.json).write_text(json.dumps(results.runs, indent=1))


if __name__ == "__main__":
    main()
