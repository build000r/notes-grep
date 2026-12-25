#!/usr/bin/env python3
"""Runs install.sh against made-up homes, networks and Macs.

    scripts/package.sh
    python3 tests/install_test.py dist/ng-*-macos-arm64.tar.gz           # a few seconds
    python3 tests/install_test.py --full dist/ng-*-macos-arm64.tar.gz    # also downloads Blood and builds HEAD with it

Every run gets an empty home, a synthetic Notes store and a stand-in for curl, so nothing here touches the real home,
the real notes or, without --full, the network. It uses the bash that macOS ships, because `curl ... | bash` does.
"""
import argparse
import concurrent.futures
import hashlib
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import traceback

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO / "install.sh"
SKILL = "skills/apple-notes-organizer"
RELEASES = "https://github.com/build000r/notes-grep/releases"

# Serves the files in $SERVED under the last part of their address, and $SERVED/latest as the latest release.
CURL = """#!/bin/bash
out= url= head=
while [ $# -gt 0 ]; do
    case "$1" in
        --output) out=$2; shift ;;
        --head) head=1 ;;
        --write-out | --retry | --connect-timeout | --proto) shift ;;
        https://*) url=$1 ;;
    esac
    shift
done
echo "$url" >>"$SERVED/log"
[ ! -f "$SERVED/slow" ] || exec sleep 30  # one process, like curl: a child could miss the signal
[ -f "$SERVED/latest" ] || { echo "curl: (6) Could not resolve host" >&2; exit 6; }
if [ -n "$head" ]; then cat "$SERVED/latest"; exit 0; fi
[ -f "$SERVED/${url##*/}" ] || { echo "curl: (22) The requested URL returned error: 404" >&2; exit 22; }
cp "$SERVED/${url##*/}" "$out"
"""

# Stands in for the compiler: "builds" by copying a finished ng.
BLOOD = """#!/bin/bash
if [ "$*" = "pkg fetch" ]; then
    [ ! -f "$SERVED/no-packages" ] || { echo "pkg: made up"; exit 1; }
    echo "$HOME" >"$SERVED/build-home"
    exit 0
fi
[ "$1 $2 $3" = "build ng.main -o" ] && [ -f package.blood ] && [ -f src/main.blood ] || exit 9
[ ! -f "$SERVED/broken" ] || { echo "error: made up"; exit 1; }
cp "$SERVED/ng" "$4"
"""


class Mac:
    """A made-up Mac. `release` and `source` say what GitHub has."""

    def __init__(self, root, archive, fixture, release=True, blood=True):
        self.root, self.archive = root, archive
        self.home, self.tmp, self.served, self.tools = (root / name for name in ("home", "tmp", "served", "tools"))
        for path in (self.home, self.tmp, self.served, self.tools):
            path.mkdir(parents=True)
        self.version = re.search(r"ng-([\d.]+)-", archive.name)[1]
        self.env = {
            "HOME": str(self.home), "TMPDIR": str(self.tmp), "SERVED": str(self.served), "SHELL": "/bin/zsh",
            "PATH": f"{self.tools}:/usr/bin:/bin:/usr/sbin:/sbin", "NG_NOTES_DB": str(fixture),
        }
        self.stub("curl", CURL)
        self.serve_release() if release else (self.served / "latest").write_text(RELEASES)
        with tarfile.open(archive) as tar:
            (self.served / "ng").write_bytes(tar.extractfile(archive.name[: -len(".tar.gz")] + "/ng").read())
        (self.served / "ng").chmod(0o755)
        for ref in ("master", f"v{self.version}"):
            subprocess.run(["git", "-C", REPO, "archive", "--prefix=source/", "-o", self.served / f"{ref}.tar.gz", "HEAD"], check=True)
        if blood:
            compiler = self.home / ".blood/toolchains/v0.0.22/blood"
            compiler.parent.mkdir(parents=True)
            compiler.write_text(BLOOD)
            compiler.chmod(0o755)

    def serve_release(self):
        shutil.copy(self.archive, self.served)
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        (self.served / "SHA256SUMS").write_text(f"{digest}  {self.archive.name}\n")
        (self.served / "latest").write_text(f"{RELEASES}/tag/v{self.version}")

    def stub(self, name, text):
        (self.tools / name).write_text(text)
        (self.tools / name).chmod(0o755)

    def install(self, *options, ok=True, piped=None, **env):
        command = ["/bin/bash", "-s", "--", *options] if piped is not None else ["/bin/bash", str(SCRIPT), *options]
        done = subprocess.run(command, input=piped or "", env={**self.env, **env}, cwd=self.root, capture_output=True, text=True, timeout=600)
        self.out, self.err = done.stdout, done.stderr
        assert (done.returncode == 0) == ok, f"exit {done.returncode}\n{self.out}{self.err}"
        assert not list(self.tmp.iterdir()), f"left behind: {list(self.tmp.iterdir())}"
        return self

    def says(self, *words):
        for word in words:
            assert word in self.out + self.err, f"no {word!r} in:\n{self.out}{self.err}"
        return self

    def has(self, program, version=None):
        done = subprocess.run([program, "--version"], capture_output=True, text=True, env=self.env)
        assert done.stdout == f"ng {version or self.version}\n", done
        assert [p.name for p in program.parent.iterdir() if p.name.startswith(".ng")] == [], "half an install"
        return self


def test_release(mac):
    ng = mac.home / ".local/bin/ng"
    mac.install().has(ng).says("Installed ng", "(40 notes)", "is not on PATH")
    assert ng.stat().st_mode & 0o777 == 0o755
    completions = mac.home / ".local/share/zsh/site-functions/_ng"
    subprocess.run(["/bin/zsh", "-n", completions], check=True)
    (mac.served / "log").unlink()
    mac.install().says("already installed")
    assert mac.archive.name not in (mac.served / "log").read_text(), "downloaded again"
    mac.install("--force").says("Installed ng")


def test_upgrade(mac):
    old = mac.home / ".local/bin/ng"
    old.parent.mkdir(parents=True)
    old.write_text("#!/bin/sh\necho ng 0.1.0\n")
    old.chmod(0o755)
    mac.install().has(old).says("(it was 0.1.0)")


def test_wrong_checksum(mac):
    old = mac.home / ".local/bin/ng"
    old.parent.mkdir(parents=True)
    old.write_text("#!/bin/sh\necho ng 0.1.0\n")
    old.chmod(0o755)
    with open(mac.served / mac.archive.name, "ab") as archive:
        archive.write(b"x")
    mac.install(ok=False).has(old, "0.1.0").says("checksum", "nothing was installed")
    (mac.served / "SHA256SUMS").write_text(f"{'0' * 64}  something-else.tar.gz\n")
    mac.install(ok=False).has(old, "0.1.0").says("no checksum for")
    (mac.served / "SHA256SUMS").unlink()
    mac.install(ok=False).has(old, "0.1.0").says("has no checksums")


def test_source(mac):
    (mac.served / mac.archive.name).unlink()
    mac.install().has(mac.home / ".local/bin/ng").says("has no binary for this Mac", "Building ng")
    mac.install("--from-source", "--version", mac.version).says("Building ng")
    assert (mac.served / "build-home").read_text().startswith(str(mac.tmp)), "the build used the real home"
    (mac.served / "broken").touch()
    mac.install("--force", ok=False).says("error: made up", "Nothing was installed")
    (mac.served / "no-packages").touch()
    mac.install("--force", ok=False).says("pkg: made up", "Nothing was installed")
    assert "error: made up" not in mac.err, "built without its packages"


def test_no_release_yet(mac):
    (mac.served / "latest").write_text(RELEASES)
    mac.install().has(mac.home / ".local/bin/ng").says("There is no release binary yet", "Building ng")


def test_source_folder(mac):
    checkout = mac.root / "a checkout"
    subprocess.run(["/bin/bash", "-c", 'mkdir "$1" && tar -xzf "$2" -C "$1" --strip-components 1', "_", checkout, mac.served / "master.tar.gz"], check=True)
    (mac.served / "latest").unlink()
    mac.install("--source", "a checkout", "--prefix=~/apps").has(mac.home / "apps/bin/ng")
    assert (mac.served / "build-home").read_text().strip() == str(mac.home), "a developer's build should use the usual caches"
    mac.install("--source", mac.home, ok=False).says("there is no Blood source")


def test_archive_needs_no_network(mac):
    (mac.served / "latest").unlink()
    mac.install("--archive", mac.archive, "--prefix", "with space").has(mac.root / "with space/bin/ng")
    mac.install("--archive", mac.archive, "--prefix=~").has(mac.home / "bin/ng")
    assert not (mac.root / "~").exists()
    assert not (mac.served / "log").exists()
    mac.install(ok=False).says("cannot reach github.com")
    mac.install("--archive", SCRIPT, ok=False).says("cannot unpack")


def test_install_dir(mac):
    mac.install(INSTALL_DIR="bin here").has(mac.root / "bin here/ng")
    assert not (mac.home / ".local").exists()


def test_other_ng(mac):
    other = mac.home / ".local/bin/ng"
    other.parent.mkdir(parents=True)
    other.write_text("#!/bin/sh\necho Angular CLI: 21.0.0\n")
    other.chmod(0o755)
    mac.install(ok=False).says("is a different program", "--prefix", "--force")
    assert "Angular" in other.read_text()
    mac.install("--force").has(other)


def test_other_ng_in_path(mac):
    mine, base = f"{mac.home}/.local/bin", mac.env["PATH"]
    mac.stub("ng", "#!/bin/sh\necho Angular CLI: 21.0.0\n")
    mac.install(PATH=f"{base}:{mine}").says(f"{mac.tools}/ng is a different program", f"typing ng runs {mac.tools}/ng, which comes first")
    mac.install("--force", PATH=f"{mine}:{base}").says(f"{mac.tools}/ng is a different program")
    assert "comes first in PATH\n" not in mac.err
    mac.stub("ng", "#!/bin/sh\necho ng 0.1.0\n")
    mac.install("--force", PATH=f"{mine}:{base}").says(f"another copy of ng at {mac.tools}/ng")


def test_completions_that_cannot_be_written(mac):
    (mac.home / ".local").mkdir()
    (mac.home / ".local/share").touch()
    mac.install().has(mac.home / ".local/bin/ng").says("could not write completions for zsh", "(40 notes)")


def test_unsupported_macs(mac):
    mac.stub("uname", "#!/bin/sh\necho Linux\n")
    mac.install(ok=False).says("needs a Mac")
    mac.stub("uname", '#!/bin/sh\n[ "$1" = -s ] && echo Darwin || echo x86_64\n')
    mac.stub("sysctl", "#!/bin/sh\nexit 1\n")
    mac.install(ok=False).says("needs Apple silicon", "cargo install")
    mac.stub("sysctl", "#!/bin/sh\necho 1\n")
    mac.install().says("Installed ng")
    mac.stub("sw_vers", "#!/bin/sh\necho 14.7.1\n")
    mac.install(ok=False).says("needs macOS 15 or later, and this Mac has 14.7.1")


def test_no_command_line_tools(mac):
    mac.stub("xcode-select", "#!/bin/sh\nexit 2\n")
    mac.install("--from-source", ok=False).says("xcode-select --install")
    mac.stub("xcode-select", "#!/bin/sh\n")
    mac.stub("clang", "#!/bin/sh\necho Apple clang version 15.0.0\n")
    mac.install("--from-source", ok=False).says("Clang 16 or later, and this Mac has 15")
    mac.stub("clang", "#!/bin/sh\necho 'You have not agreed to the Xcode license.' >&2\nexit 69\n")
    mac.install("--from-source", ok=False).says("Clang 16 or later, and this Mac has none that runs")


def test_skill(mac):
    mac.install("--skill").says("found neither Claude Code nor Codex")
    for name in (".claude", ".codex"):
        (mac.home / name).mkdir()
    claude, codex = (mac.home / name / SKILL for name in (".claude", ".codex"))
    mac.install("--skill").says("Added the skill for Claude Code", "Added the skill for Codex")
    for copy in (claude, codex):
        assert (copy / "SKILL.md").read_bytes() == (REPO / SKILL / "SKILL.md").read_bytes()
        assert (copy / "scripts/audit_notes_cache.py").exists()
    mac.install("--skill").says("Claude Code already has the skill")
    (claude / "SKILL.md").write_text("mine")
    shutil.rmtree(codex)
    (mac.root / "mine").mkdir()
    codex.symlink_to(mac.root / "mine")
    mac.install("--skill", "--force").says("it is a link")
    assert codex.is_symlink() and not list((mac.root / "mine").iterdir())
    assert (claude / "SKILL.md").read_text() != "mine"
    (claude / "SKILL.md").write_text("mine")
    mac.install("--skill").says("because it differs")
    assert (claude / "SKILL.md").read_text() == "mine"


def test_no_skill_unless_asked(mac):
    (mac.home / ".claude").mkdir()
    mac.install()
    assert not list((mac.home / ".claude").iterdir())


def test_add_to_path(mac):
    line = f'export PATH="{mac.home}/.local/bin:$PATH"'
    (mac.home / ".profile").write_text("# mine")
    for shell, profile, wanted in (
        ("zsh", ".zshrc", line), ("bash", ".profile", line),
        ("fish", ".config/fish/config.fish", f'fish_add_path "{mac.home}/.local/bin"'),
    ):
        for _ in range(2):
            mac.install("--add-to-path", SHELL=f"/bin/{shell}")
        assert (mac.home / profile).read_text().count(wanted + "\n") == 1
    found = subprocess.run(["/bin/zsh", "-ic", "command -v ng"], env=mac.env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert found.stdout.strip() == str(mac.home / ".local/bin/ng"), found


def test_piped(mac):
    text = SCRIPT.read_text()
    mac.install("--prefix", "piped", piped=text).has(mac.root / "piped/bin/ng")
    for part in (0.3, 0.6, 0.9):
        # A cut can land inside a function, where bash reports the missing end, or between two.
        done = subprocess.run(["/bin/bash", "-s"], input=text[: int(len(text) * part)], env=mac.env, capture_output=True, text=True)
        assert not done.stdout and not (mac.home / ".local").exists(), done


def test_no_access(mac):
    store = mac.home / "Library/Group Containers/group.com.apple.notes"
    env = {**mac.env}
    del mac.env["NG_NOTES_DB"]
    mac.install().says("cannot read the Notes database yet", "Full Disk Access", "Notes database not found")
    store.mkdir(parents=True)
    shutil.copy(env["NG_NOTES_DB"], store / "NoteStore.sqlite")
    mac.install().says("(40 notes)")
    (store / "NoteStore.sqlite").chmod(0)
    mac.install().says("cannot read the Notes database yet", "Full Disk Access", "Permission denied")


def test_quiet(mac):
    mac.install("--quiet", PATH=f"{mac.home}/.local/bin:{mac.env['PATH']}")
    assert mac.out + mac.err == "", mac.out + mac.err


def test_options(mac):
    assert "--prefix DIR" in mac.install("--help").out
    mac.install("--prefx", "x", ok=False).says("unknown option: --prefx")
    mac.install("--prefix", ok=False).says("--prefix needs a value")
    mac.install("--version", "latest", ok=False).says("--version takes a number")
    mac.install("--version", "9.9.9", ok=False).says("this step failed: Downloading the source of ng")
    mac.install("--prefix", "/System", ok=False).says("/System/bin", "Choose another place")


def test_several_at_once(mac):
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        runs = [pool.submit(subprocess.run, ["/bin/bash", SCRIPT, "--force"], env=mac.env, capture_output=True) for _ in range(4)]
        assert [run.result().returncode for run in runs] == [0] * 4
    mac.has(mac.home / ".local/bin/ng")


def test_interrupted(mac):
    (mac.served / "slow").touch()
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        (mac.served / "log").unlink(missing_ok=True)
        run = subprocess.Popen(["/bin/bash", SCRIPT], env=mac.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        while not (mac.served / "log").exists():
            time.sleep(0.05)
        os.killpg(run.pid, number)
        run.communicate(timeout=20)
        assert run.returncode != 0 and not list(mac.tmp.iterdir()), (number, run.returncode, list(mac.tmp.iterdir()))
    assert not (mac.home / ".local/bin/ng").exists()


def test_same_toolchain(mac):
    pinned = re.search(r"^BLOOD=(.+)$", SCRIPT.read_text(), re.MULTILINE)[1]
    assert f'toolchain: "{pinned}"' in (REPO / "package.blood").read_text()


def full_build(mac):
    """The slow path on a new Mac: no compiler, no release. Only our own source comes from a stand-in."""
    mac.stub("curl", f"""#!/bin/bash
case "$*" in *build000r/notes-grep*) ;; *) exec /usr/bin/curl "$@" ;; esac
{CURL.split(chr(10), 1)[1]}""")
    started = time.time()
    mac.install().has(mac.home / ".local/bin/ng").says("Downloading the Blood", "Building ng", "(40 notes)")
    print(f"{mac.out}{mac.err}\nThe full build took {time.time() - started:.0f} s.")
    assert not (mac.home / ".blood").exists() and not (mac.home / ".cache").exists(), "the compiler stayed behind"


def reset_signals():
    """A shell starts background jobs with SIGINT ignored, and nohup ignores SIGHUP. Every program started from here would, too."""
    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(number) == signal.SIG_IGN:
            print(f"note: this process was started with {number.name} ignored")
            signal.signal(number, signal.SIG_DFL)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("archive", type=lambda path: pathlib.Path(path).resolve(), help="made by scripts/package.sh")
    parser.add_argument("--full", action="store_true", help="also download Blood and build with it")
    args = parser.parse_args()
    reset_signals()
    tests = {name[5:]: test for name, test in globals().items() if name.startswith("test_")}
    if args.full:
        tests["full build"] = full_build
    failed = 0
    with tempfile.TemporaryDirectory(prefix="ng-install-test-") as tmp, concurrent.futures.ThreadPoolExecutor(6) as pool:
        root = pathlib.Path(tmp).resolve()
        fixture = root / "store.sqlite"
        subprocess.run([sys.executable, REPO / "tests/fixture.py", "--notes", "40", fixture], check=True, stdout=subprocess.DEVNULL)

        def run(name):
            made = {"release": False, "blood": False} if name == "full build" else {}
            tests[name](Mac(root / name.replace(" ", "-"), args.archive, fixture, **made))

        runs = {name: pool.submit(run, name) for name in tests}
        for name, done in runs.items():
            try:
                done.result()
                print(f"ok    {name.replace('_', ' ')}")
            except Exception:
                failed += 1
                print(f"FAIL  {name.replace('_', ' ')}\n{traceback.format_exc()}")
    print(f"{len(tests) - failed} passed, {failed} failed")
    sys.exit(failed != 0)


if __name__ == "__main__":
    main()
