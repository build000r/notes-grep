#!/usr/bin/env bash
#
# Installs ng (notes-grep), which searches Apple Notes from the terminal.
#
#   curl -fsSL https://raw.githubusercontent.com/build000r/notes-grep/master/install.sh | bash
#
# Options go after "bash -s --":
#
#   curl -fsSL https://raw.githubusercontent.com/build000r/notes-grep/master/install.sh | bash -s -- --skill
#
# It needs macOS 15 or later on Apple silicon, and never uses sudo. Run it with --help for the options.

set -euo pipefail
umask 022

REPO=build000r/notes-grep
LAST_RUST_COMMIT=deff4af655039a4b8222cbdf053e99c30176f51e
# The sources compile with exactly this Blood release. The checksum is the one published with it.
BLOOD=0.0.22
BLOOD_SHA256=c25990eff1787df0a1be04a66173f5f46c32d0c9c90766ec3b28a70d6f17d5c4

usage() {
    cat <<'EOF'
Usage: install.sh [options]

Installs ng into ~/.local/bin: the release binary if there is one, and otherwise a build from source.

  --prefix DIR      install into DIR/bin (default: ~/.local)
  --version X.Y.Z   install this release (default: the latest)
  --from-source     build from source even if there is a release binary
  --source DIR      build the checkout in DIR
  --archive FILE    install a release archive that you already have, without the network
  --skill           also teach Claude Code and Codex to use ng, by adding a skill
  --add-to-path     add the install directory to PATH in your shell profile
  --force           replace an ng that is not notes-grep, a skill you changed, or the same version
  --quiet           print only warnings and errors
  --help            show this text

  INSTALL_DIR=DIR   put ng in DIR itself, without shell completions
EOF
}

version="" prefix="" source_dir="" archive=""
from_source=0 skill=0 add_to_path=0 force=0 quiet=0 downloaded=0
bin_dir="" share_dir="" work="" blood="" payload="" installed="" made=""
green="" yellow="" red="" dim="" plain=""

say() { if [ "$quiet" -eq 0 ]; then printf '%s\n' "$*"; fi; }
info() { say "${dim}->${plain} $*"; }
ok() { say "${green}ok${plain} $*"; }
warn() { printf '%s\n' "${yellow}warning:${plain} $*" >&2; }
die() {
    printf '%s\n' "${red}error:${plain} $*" >&2
    exit 1
}

box() {
    [ "$quiet" -eq 0 ] || return 0
    local line rule="" i=0 width=0
    for line in "$@"; do if [ ${#line} -gt "$width" ]; then width=${#line}; fi; done
    while [ $i -lt $((width + 2)) ]; do rule="$rule═" i=$((i + 1)); done
    printf '╔%s╗\n' "$rule"
    for line in "$@"; do printf '║ %-*s ║\n' "$width" "$line"; done
    printf '╚%s╝\n' "$rule"
}

# Remembers a file for the uninstall note.
remember() { made="$made
  $1"; }

# Runs a slow command, and shows what it printed only if it fails.
step() {
    local title="$1"
    shift
    info "$title"
    "$@" >"$work/step.log" 2>&1 && return 0
    cat "$work/step.log" >&2
    die "this step failed: $title. Nothing was installed."
}

cleanup() {
    if [ -n "$work" ]; then
        chmod -R u+w "$work" 2>/dev/null || true
        rm -rf "$work"
    fi
}

parse_args() {
    local option
    while [ $# -gt 0 ]; do
        option="$1"
        shift
        case "$option" in
            --*=*)
                set -- "${option#*=}" "$@"
                option="${option%%=*}"
                ;;
        esac
        case "$option" in
            --prefix | --version | --source | --archive)
                if [ $# -eq 0 ] || [ -z "$1" ]; then die "$option needs a value. See --help."; fi
                case "$option" in
                    --prefix) prefix="$1" ;;
                    --version) version="${1#v}" ;;
                    --source) source_dir="$1" ;;
                    --archive) archive="$1" ;;
                esac
                shift
                ;;
            --from-source) from_source=1 ;;
            --skill) skill=1 ;;
            --add-to-path) add_to_path=1 ;;
            --force) force=1 ;;
            --quiet) quiet=1 ;;
            --help | -h)
                usage
                exit 0
                ;;
            *) die "unknown option: $option. See --help." ;;
        esac
    done
    case "$version" in *[!0-9.]*) die "--version takes a number such as 0.2.0" ;; esac
}

absolute() {
    # A ~ after an equals sign reaches us unexpanded.
    # shellcheck disable=SC2088
    case "$1" in
        /*) printf '%s\n' "$1" ;;
        "~" | "~/"*) printf '%s\n' "$HOME${1#?}" ;;
        *) printf '%s\n' "$PWD/$1" ;;
    esac
}

preflight() {
    local macos rust="cargo install --locked --git https://github.com/$REPO --rev $LAST_RUST_COMMIT"
    [ -n "${HOME:-}" ] || die "HOME is not set"
    [ "$(uname -s)" = Darwin ] || die "ng searches Apple Notes, so it needs a Mac."
    # A shell that runs under Rosetta reports x86_64 on Apple silicon.
    if [ "$(uname -m)" != arm64 ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null || true)" != 1 ]; then
        die "this version of ng needs Apple silicon. The older Rust version runs on Intel Macs: $rust"
    fi
    macos="$(sw_vers -productVersion)"
    if [ "${macos%%.*}" -lt 15 ]; then
        die "this version of ng needs macOS 15 or later, and this Mac has $macos. The older Rust version runs here: $rust"
    fi

    if [ -n "$prefix" ] || [ -z "${INSTALL_DIR:-}" ]; then
        prefix="$(absolute "${prefix:-$HOME/.local}")"
        bin_dir="$prefix/bin"
        share_dir="$prefix/share"
    else
        bin_dir="$(absolute "$INSTALL_DIR")"
    fi
    mkdir -p "$bin_dir" 2>/dev/null || die "cannot create $bin_dir. Choose another place with --prefix DIR."
    [ -w "$bin_dir" ] || die "cannot write to $bin_dir. Choose another place with --prefix DIR."

    if [ -d "$bin_dir/ng" ]; then die "$bin_dir/ng is a directory"; fi
    if [ -e "$bin_dir/ng" ] || [ -L "$bin_dir/ng" ]; then
        installed="$("$bin_dir/ng" --version 2>/dev/null </dev/null | head -n 1 || true)"
        case "$installed" in
            "ng "[0-9]*) installed="${installed#ng }" ;;
            *)
                installed=""
                if [ "$force" -eq 0 ]; then
                    die "$bin_dir/ng is a different program (Angular's command line tool has the same name). Install elsewhere with --prefix DIR, or replace it with --force."
                fi
                ;;
        esac
    fi
}

need_space() {
    local free_kb
    free_kb="$(df -Pk "$work" | awk 'NR == 2 { print $4 }')"
    if [ "${free_kb:-0}" -lt $(($1 * 1024)) ]; then die "this needs $1 MB of free space for temporary files in $work"; fi
}

fetch() { curl --proto '=https' --tlsv1.2 --fail --silent --show-error --location --retry 3 --connect-timeout 20 --output "$2" "$1"; }

check_sha256() {
    local actual
    actual="$(shasum -a 256 "$1" | cut -d ' ' -f 1)"
    if [ "$actual" != "$2" ]; then
        die "the checksum of ${1##*/} is wrong, so nothing was installed. Expected $2, got $actual."
    fi
}

latest_release() {
    local url
    url="$(curl --proto '=https' --tlsv1.2 --fail --silent --show-error --location --head --retry 3 --connect-timeout 20 \
        --output /dev/null --write-out '%{url_effective}' "https://github.com/$REPO/releases/latest")" || return 1
    # Without any release, GitHub redirects to the plain list of releases.
    case "$url" in */releases/tag/v*) printf '%s\n' "${url##*/tag/v}" ;; esac
}

unpack_release() {
    mkdir "$work/release"
    tar -xzf "$1" -C "$work/release" --strip-components 1 || die "cannot unpack $1"
    [ -f "$work/release/ng" ] || die "there is no ng in $1"
    payload="$work/release"
}

# Returns 1 if the release has no binary for this Mac.
download_release() {
    local name="ng-$version-macos-arm64.tar.gz" base="https://github.com/$REPO/releases/download/v$version" status=0 expected
    info "Downloading ng $version"
    fetch "$base/$name" "$work/$name" 2>"$work/step.log" || status=$?
    # curl exits with 22 when the server answers that there is no such file.
    if [ "$status" -eq 22 ]; then return 1; fi
    if [ "$status" -ne 0 ]; then
        cat "$work/step.log" >&2
        die "cannot download $base/$name"
    fi
    fetch "$base/SHA256SUMS" "$work/SHA256SUMS" || die "release $version has no checksums, so nothing was installed"
    expected="$(awk -v name="$name" '$2 == name { print $1 }' "$work/SHA256SUMS")"
    [ -n "$expected" ] || die "release $version has no checksum for $name, so nothing was installed"
    check_sha256 "$work/$name" "$expected"
    unpack_release "$work/$name"
}

find_blood() {
    local clang name="blood-$BLOOD-macos-arm64.tar.gz"
    xcode-select -p >/dev/null 2>&1 ||
        die "building ng needs Apple's command line tools. Run xcode-select --install, then run this again."
    # A clang that fails, as it does until the Xcode license is accepted, counts as none.
    clang="$(clang --version 2>/dev/null | sed -nE 's/.*clang version ([0-9]+).*/\1/p' | head -n 1 || true)"
    [ "${clang:-0}" -ge 16 ] ||
        die "building ng needs Clang 16 or later, and this Mac has ${clang:-none that runs}. Check what clang --version says, or update the command line tools in System Settings > General > Software Update."
    blood="$HOME/.blood/toolchains/v$BLOOD/blood"
    if [ -x "$blood" ]; then return 0; fi
    need_space 1024
    step "Downloading the Blood $BLOOD compiler (128 MB, deleted afterwards)" \
        fetch "https://github.com/anomalyco/blood/releases/download/v$BLOOD/$name" "$work/$name"
    check_sha256 "$work/$name" "$BLOOD_SHA256"
    mkdir "$work/blood"
    tar -xzf "$work/$name" -C "$work/blood"
    blood="$work/blood/blood"
}

# A subshell, so that the change of folder ends with the build.
build_in() (
    # Use this compiler, and do not let it switch to another one.
    vars=(BLOOD_TOOLCHAIN=local BLOOD_TOOLCHAIN_AUTO=0 "TMPDIR=$work")
    if [ "$downloaded" -eq 1 ]; then
        # The compiler keeps 200 MB of caches in the home folder, so give it another one. Git still needs the
        # real settings: they can name a proxy.
        mkdir "$work/home"
        vars+=("HOME=$work/home" "XDG_CACHE_HOME=$work/home/.cache" "GIT_CONFIG_GLOBAL=${GIT_CONFIG_GLOBAL:-$HOME/.gitconfig}")
    fi
    cd "$1" && env "${vars[@]}" "$blood" pkg fetch && env "${vars[@]}" "$blood" build ng.main -o "$work/ng"
)

build_source() {
    local ref=refs/heads/master
    if [ -z "$source_dir" ]; then
        if [ -n "$version" ]; then ref="refs/tags/v$version"; fi
        step "Downloading the source of ng" fetch "https://github.com/$REPO/archive/$ref.tar.gz" "$work/source.tar.gz"
        source_dir="$work/source"
        mkdir "$source_dir"
        tar -xzf "$work/source.tar.gz" -C "$source_dir" --strip-components 1
        downloaded=1
    fi
    [ -f "$source_dir/package.blood" ] ||
        die "there is no Blood source in ${version:+version $version, }$source_dir. Versions before 0.2.0 were written in Rust."
    find_blood
    step "Building ng (one to three minutes)" build_in "$source_dir"
    payload="$source_dir"
}

get_ng() {
    local latest
    if [ -n "$archive" ]; then
        [ -f "$archive" ] || die "there is no file $archive"
        unpack_release "$archive"
    elif [ -n "$source_dir" ]; then
        source_dir="$(absolute "$source_dir")"
        build_source
    else
        if [ -z "$version" ]; then
            latest="$(latest_release)" || die "cannot reach github.com"
            version="$latest"
        fi
        if [ -n "$version" ] && [ "$installed" = "$version" ] && [ "$force" -eq 0 ] && [ "$from_source" -eq 0 ]; then
            ok "ng $version is already installed"
            return 0
        fi
        if [ -z "$version" ]; then
            info "There is no release binary yet, so this builds the newest source"
            build_source
        elif [ "$from_source" -eq 1 ]; then
            build_source
        elif ! download_release; then
            info "Release $version has no binary for this Mac, so this builds its source"
            build_source
        fi
    fi
    if [ -f "$payload/ng" ] && [ ! -f "$work/ng" ]; then mv "$payload/ng" "$work/ng"; fi
}

install_ng() {
    local new
    if [ ! -f "$work/ng" ]; then return 0; fi
    chmod 755 "$work/ng"
    new="$("$work/ng" --version 2>&1 </dev/null)" || die "the new ng does not run on this Mac: $new"
    "$work/ng" --help >/dev/null </dev/null || die "the new ng does not run on this Mac"
    # The rename is atomic. It also gives the program a new file: macOS can kill a signed program whose file
    # was overwritten in place.
    cp "$work/ng" "$bin_dir/.ng.$$"
    mv -f "$bin_dir/.ng.$$" "$bin_dir/ng"
    if [ -n "$installed" ] && [ "ng $installed" != "$new" ]; then
        ok "Installed $new in $bin_dir (it was $installed)"
    else
        ok "Installed $new in $bin_dir"
    fi
}

install_completions() {
    local file shell="${SHELL:-}"
    shell="${shell##*/}"
    [ -n "$share_dir" ] || return 0
    case "$shell" in
        bash) file="$share_dir/bash-completion/completions/ng" ;;
        fish) file="$share_dir/fish/vendor_completions.d/ng.fish" ;;
        zsh) file="$share_dir/zsh/site-functions/_ng" ;;
        *) return 0 ;;
    esac
    if { mkdir -p "${file%/*}" && "$bin_dir/ng" --completions "$shell" >"$file"; } 2>/dev/null; then
        remember "$file"
        ok "Added completions for $shell: $file"
    else
        warn "could not write completions for $shell to $file"
    fi
}

install_skill() {
    local agent home from="$payload/skills/apple-notes-organizer" to found=0
    if [ "$skill" -eq 0 ]; then return 0; fi
    if [ ! -d "$from" ]; then
        # An installed ng that is already the right version left nothing to copy from.
        mkdir "$work/skill"
        step "Downloading the skill" fetch "https://github.com/$REPO/archive/refs/tags/v$version.tar.gz" "$work/skill.tar.gz"
        tar -xzf "$work/skill.tar.gz" -C "$work/skill" --strip-components 1
        from="$work/skill/skills/apple-notes-organizer"
    fi
    for agent in "Claude Code" Codex; do
        case "$agent" in
            Codex) home="${CODEX_HOME:-$HOME/.codex}" ;;
            *) home="${CLAUDE_CONFIG_DIR:-$HOME/.claude}" ;;
        esac
        [ -d "$home" ] || continue
        found=1
        to="$home/skills/apple-notes-organizer"
        if [ -L "$to" ]; then
            warn "$agent: left $to alone, because it is a link to a copy that you manage"
        elif [ -e "$to" ] && diff -rq -x __pycache__ "$from" "$to" >/dev/null; then
            ok "$agent already has the skill"
        elif [ -e "$to" ] && [ "$force" -eq 0 ]; then
            warn "$agent: left $to alone, because it differs from this version. Replace it with --force."
        else
            mkdir -p "$home/skills"
            rm -rf "$to"
            cp -R "$from" "$to"
            rm -rf "$to/scripts/__pycache__"
            ok "Added the skill for $agent: $to"
        fi
        if [ ! -L "$to" ]; then remember "$to"; fi
    done
    if [ "$found" -eq 0 ]; then warn "found neither Claude Code nor Codex, so no skill was added"; fi
}

check_path() {
    local first="" other line="export PATH=\"$bin_dir:\$PATH\"" profile="" name shell="${SHELL:-}"
    while IFS= read -r other; do
        if [ -z "$first" ]; then first="$other"; fi
        if [ -z "$other" ] || [ "$other" -ef "$bin_dir/ng" ]; then continue; fi
        case "$("$other" --version 2>/dev/null </dev/null | head -n 1 || true)" in
            "ng "[0-9]*) warn "there is another copy of ng at $other" ;;
            *) warn "$other is a different program with the same name (Angular's command line tool is also called ng). Typing ng runs whichever comes first in PATH." ;;
        esac
    done <<<"$(type -aP ng || true)"
    case ":$PATH:" in
        *":$bin_dir:"*)
            if [ "$first" != "$bin_dir/ng" ]; then warn "typing ng runs $first, which comes first in PATH"; fi
            return 0
            ;;
    esac
    case "${shell##*/}" in
        zsh) profile="${ZDOTDIR:-$HOME}/.zshrc" ;;
        bash)
            # A login shell reads only the first of these that exists.
            profile="$HOME/.bash_profile"
            for name in .profile .bash_login .bash_profile; do
                if [ -f "$HOME/$name" ]; then profile="$HOME/$name"; fi
            done
            ;;
        fish)
            profile="${XDG_CONFIG_HOME:-$HOME/.config}/fish/config.fish"
            line="fish_add_path \"$bin_dir\""
            ;;
    esac
    if [ "$add_to_path" -eq 1 ] && [ -n "$profile" ]; then
        if ! grep -qxF "$line" "$profile" 2>/dev/null; then
            mkdir -p "${profile%/*}"
            printf '\n# Added by the notes-grep installer\n%s\n' "$line" >>"$profile"
        fi
        ok "$bin_dir is on PATH in new terminals, through $profile"
    else
        warn "$bin_dir is not on PATH. Add this line to ${profile:-your shell profile}, or run this again with --add-to-path:"
        printf '  %s\n' "$line" >&2
    fi
}

# The only step that opens the Notes database. It counts notes and does not read their text.
check_notes() {
    local report notes status=0
    report="$("$bin_dir/ng" doctor --json 2>"$work/doctor.err" </dev/null)" || status=$?
    if [ "$status" -eq 0 ]; then
        notes="$(printf '%s\n' "$report" | sed -nE 's/^ *"notes": ([0-9]+),?$/\1/p')"
        ok "ng can read the Notes database ($notes notes)"
        box "Next:" \
            "  ng index                     copy the text of your notes into a private local cache" \
            "  ng search \"flight booking\"   find notes by any word in them" \
            "  ng --help                    see everything else"
        return 0
    fi
    warn "ng is installed, but it cannot read the Notes database yet:"
    sed 's/^/  /' "$work/doctor.err" >&2
    if [ "$status" -eq 2 ]; then
        box "Give your terminal access to Notes:" \
            "  1. Open System Settings > Privacy & Security > Full Disk Access." \
            "  2. Turn on the app that runs ng: your terminal, editor or agent app, not ng itself." \
            "  3. Quit that app, open it again, and run: ng doctor" \
            "If you have never opened Notes on this Mac, open it once first."
    fi
}

main() {
    if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
        green=$'\033[32m' yellow=$'\033[33m' red=$'\033[31m' dim=$'\033[2m' plain=$'\033[0m'
    fi
    parse_args "$@"
    say "${green}notes-grep installer${plain}"
    preflight
    trap cleanup EXIT
    work="$(mktemp -d "${TMPDIR:-/tmp}/ng-install.XXXXXX")"
    get_ng
    install_ng
    remember "$bin_dir/ng"
    install_completions
    install_skill
    check_path
    check_notes
    remember "$HOME/Library/Application Support/notes-grep (the cache, after ng index)"
    say "To uninstall ng, delete:$made"
}

# Everything is in functions, so a download that stops halfway runs nothing.
main "$@" </dev/null
