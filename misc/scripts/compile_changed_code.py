#!/usr/bin/env -S python3 -I -S
"""
Compiles a C++ file with Clang, and skips the slow second half when the code did not change.

fast_build.py puts this in front of the compiler. Most files that include a changed header do not use what
changed in it. The first third of the work turns a file into plain LLVM code, which holds only what the file
uses. When that code was compiled before with the same options, the result is taken from
COMPILED_CODE_DIR. A result depends on nothing else, so all worktrees can share them.

Starts for every file, so it imports little and runs without the site packages.
"""

import hashlib
import os
import sys

MAX_CACHE_SIZE = 5 << 30


def run(command):
    process = os.posix_spawn(command[0], command, os.environ)
    status = os.waitstatus_to_exitcode(os.waitpid(process, 0)[1])
    if status:
        sys.exit(status if status > 0 else 1)


def write_whole(path, data):
    """No other process ever sees a part of the file."""
    unfinished = f"{path}.{os.getpid()}"
    with open(unfinished, "wb") as file:
        file.write(data)
    os.replace(unfinished, path)


def drop_oldest(cache):
    """Goes down to three quarters of the largest size, so that it does not have to happen often."""
    files = []
    for directory in os.scandir(cache):
        for file in os.scandir(directory):
            try:
                files.append((file.stat().st_mtime, file.stat().st_size, file.path))
            except FileNotFoundError:
                continue
    size = sum(entry[1] for entry in files)
    if size <= MAX_CACHE_SIZE:
        return
    for _, file_size, path in sorted(files):
        if size <= MAX_CACHE_SIZE * 3 // 4:
            break
        try:
            os.unlink(path)
        except FileNotFoundError:
            continue
        size -= file_size


def main():
    command = sys.argv[1:]
    compiler = command[0]
    cache = os.environ.get("COMPILED_CODE_DIR", "")
    # Without optimizations the second half is short. With LTO there is none, and "-mllvm" and split debug
    # symbols would need more than the options below.
    optimized = any(option.startswith("-O") and option != "-O0" for option in command)
    special = any(option.startswith(("-flto", "-gsplit", "-mllvm", "@")) for option in command)
    if not cache or special or not optimized or "-c" not in command or "-include-pch" not in command:
        os.execv(compiler, command)

    output = command[command.index("-o") + 1]
    code = f"{output}.bc"
    first = [code if option == output else option for option in command]
    if "-MT" not in command and "-MQ" not in command:
        first += ["-MT", output]
    try:
        run([*first, "-emit-llvm", "-Xclang", "-disable-llvm-passes"])

        options = [option for option in command if option.startswith(("-O", "-f", "-g", "-m", "--target"))]
        with open(code, "rb") as file:
            digest = hashlib.blake2b(file.read(), digest_size=20)
        found = os.stat(compiler)
        digest.update("\0".join([*options, compiler, str(found.st_size), str(found.st_mtime_ns)]).encode())
        name = digest.hexdigest()
        directory = f"{cache}/{name[:2]}"
        stored = f"{directory}/{name[2:]}"
        try:
            with open(stored, "rb") as file:
                data = file.read()
            os.utime(stored)
            write_whole(output, data)
            return
        except FileNotFoundError:
            pass

        run([compiler, "-c", "-x", "ir", code, "-o", output, "-w", *options])
        os.makedirs(directory, exist_ok=True)
        with open(output, "rb") as file:
            write_whole(stored, file.read())
        if os.urandom(1)[0] == 0:
            drop_oldest(cache)
    finally:
        try:
            os.unlink(code)
        except FileNotFoundError:
            pass


main()
