#!/usr/bin/env bash
# Builds the Rust version that this one replaced, to compare the two.
#
#   benchmarks/build-rust-baseline.sh [DIR]    DIR defaults to benchmarks/rust-baseline
#
# Unpacks the last Rust commit into DIR and builds it there. Nothing else changes, and the last line
# printed is the path of the binary.
set -euo pipefail

commit=deff4af655039a4b8222cbdf053e99c30176f51e
repo=$(cd "$(dirname "$0")/.." && pwd)
dir=${1:-$repo/benchmarks/rust-baseline}

command -v cargo > /dev/null || { echo "error: cargo not found; install Rust from https://rustup.rs" >&2; exit 1; }
git -C "$repo" cat-file -e "$commit" 2> /dev/null || git -C "$repo" fetch --quiet origin "$commit"

mkdir -p "$dir"
git -C "$repo" archive "$commit" | tar -x -C "$dir"
cargo build --release --locked --manifest-path "$dir/Cargo.toml" >&2
echo "$dir/target/release/ng"
