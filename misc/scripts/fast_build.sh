#!/usr/bin/env bash

# Builds the engine for daily work: rebuilds only what changed, without waiting for SCons.
#
#   misc/scripts/fast_build.sh [SCons options]     for example: target=template_debug
#
# SCons describes the build once in a ninja file, ninja does the building. The file is written again
# when the options, the commit, a build script or the list of source files changes. There is no link
# time optimization, which takes minutes for every build and brings nothing to imports and exports.
# Needs clang, mold and ninja (with its Python module "ninja_syntax").

set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."

options=(platform=linuxbsd target=editor production=yes scu_build=yes progress=no lto=none use_llvm=yes linker=mold extra_suffix=fast "$@")
jobs=${JOBS:-$(($(nproc) * 3 / 4))}

dir=bin/ninja/$(printf '%s\n' "${options[@]}" | sha256sum | cut -c1-12)
mkdir -p "$dir/python/ninja"

# SCons looks for the ninja package of PyPI, two lines make the one of the system do.
printf 'BIN_DIR = "%s"\n' "$(dirname "$(command -v ninja)")" > "$dir/python/ninja/__init__.py"
printf 'from ninja_syntax import *\n' > "$dir/python/ninja/ninja_syntax.py"
export PYTHONPATH="$PWD/$dir/python${PYTHONPATH:+:$PYTHONPATH}"

# Everything SCons decides on, other than the contents of source files.
state() {
	printf '%s\n' "${options[@]}"
	git rev-parse HEAD
	git ls-files --cached --others --exclude-standard | LC_ALL=C sort | while IFS= read -r file; do
		if [[ -e $file ]]; then printf '%s\n' "$file"; fi
	done
	find . -path ./bin -prune -o \( -name SConstruct -o -name SCsub -o -name '*.py' -o -name '*.gdbuild' \) -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum
}

now=$(state | sha256sum)
if [[ ! -f $dir/build.ninja || $now != "$(cat "$dir/state" 2> /dev/null)" ]]; then
	rm -f "$dir/state"
	if ! scons "${options[@]}" ninja=yes ninja_auto_run=no ninja_file="$dir/build.ninja" > "$dir/scons.log" 2>&1; then
		cat "$dir/scons.log"
		exit 1
	fi
	printf '%s\n' "$now" > "$dir/state"
fi

exec ninja -f "$dir/build.ninja" -j "$jobs"
