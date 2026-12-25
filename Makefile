.PHONY: check test build parity install-test install bench clean

# Type-check and lint. The advice that lint prints is about the packages, not about ng.
check:
	blood pkg fetch
	blood check
	blood lint
	shellcheck install.sh scripts/*.sh benchmarks/*.sh

test: check
	blood test

build:
	blood pkg fetch
	blood build ng.main -o dist/ng

# Run some 2,400 command lines through this version and the Rust version it replaced. Needs cargo.
parity: build
	python3 tests/parity.py --rust "$$(benchmarks/build-rust-baseline.sh | tail -1)" --blood dist/ng

install-test:
	scripts/package.sh
	python3 tests/install_test.py dist/ng-*-macos-arm64.tar.gz

install:
	./install.sh --source .

bench: build
	python3 benchmarks/bench.py runtime --rust "$$(benchmarks/build-rust-baseline.sh | tail -1)" --blood dist/ng
	python3 benchmarks/bench.py builds

clean:
	rm -rf .blood dist
