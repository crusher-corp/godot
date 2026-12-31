#!/usr/bin/env python3
"""Times the builds of a working day with fast_build.py: python misc/scripts/benchmark_builds.py [SCons options]

Changes some files for it, and puts them back at the end. "--from-nothing" also times a build that takes
nothing from ccache or other stores. Prints the real time, the processor time and the number of steps.
"""

import os
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.chdir(Path(__file__).resolve().parents[2])

NEW_FILE = Path("scene/gui/benchmark_builds_new.cpp")
COMMENT = "\n// Changed by benchmark_builds.py, {}.\n"
# A constant in the shader, as a comment would not be in the result.
SHADER_LINE = "#VERSION_DEFINES\n\nconst float benchmark_{} = 1.0;"


def build(label, options, environment={}):
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.monotonic()
    command = [sys.executable, "misc/scripts/fast_build.py", *options]
    result = subprocess.run(command, env={**os.environ, **environment}, capture_output=True, text=True)
    seconds = time.monotonic() - start
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    if result.returncode:
        sys.exit(f"{label}: the build failed\n{result.stdout[-2000:]}{result.stderr[-2000:]}")
    processor = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
    steps = len(re.findall(r"^\[\d+/", result.stdout, flags=re.MULTILINE))
    print(f"{label:<22}{seconds:8.1f} s{processor:9.1f} s of processor{steps:7} steps", flush=True)


def main():
    options = [option for option in sys.argv[1:] if option != "--from-nothing"]
    # Files that get a line, twice as the first change to a file also splits its bundle.
    cases = [
        ("one file, first time", "scene/gui/button.cpp"),
        ("one file", "scene/gui/button.cpp"),
        ("shader, first time", "servers/rendering/renderer_rd/shaders/canvas.glsl"),
        ("shader", "servers/rendering/renderer_rd/shaders/canvas.glsl"),
        ("header of the GUI", "scene/gui/control.h"),
        ("header of everything", "core/object/object.h"),
    ]
    originals = {name: Path(name).read_bytes() for _, name in cases}
    build("up to date before", options)
    build("nothing changed", options)
    try:
        for label, name in cases:
            text = Path(name).read_text()
            if name.endswith(".glsl"):
                text = text.replace("#VERSION_DEFINES", SHADER_LINE.format(time.time_ns()))
            else:
                text += COMMENT.format(time.time_ns())
            Path(name).write_text(text)
            build(label, options)
        NEW_FILE.write_text(f"int benchmark_builds_{time.time_ns()}() {{\n\treturn 1;\n}}\n")
        build("new file", options)
    finally:
        NEW_FILE.unlink(missing_ok=True)
        for name, content in originals.items():
            Path(name).write_bytes(content)
    build("all undone", options)

    if "--from-nothing" in sys.argv:
        with tempfile.TemporaryDirectory(dir="bin") as store:
            # Objects of an own name are not there yet.
            own = [*options, f"extra_suffix=benchmark{os.getpid()}"]
            build("from nothing", own, {"CCACHE_RECACHE": "1", "COMPILED_CODE_DIR": str(Path(store).resolve())})
        for path in Path("bin").rglob(f"*.benchmark{os.getpid()}*"):
            if path.is_file():
                path.unlink()
    if shutil.which("uptime"):
        subprocess.run(["uptime"])


if __name__ == "__main__":
    main()
