#!/usr/bin/env python3
"""Builds the engine for daily work: rebuilds only what changed, without waiting for SCons.

    misc/scripts/fast_build.py [SCons options]     for example: target=template_debug

SCons describes the build once in a ninja file, and ninja does the building. The description is made
again when the options, a build script or the list of source files changes. These things on top of it
make the difference:

- describe_faster.py takes repeated work out of the description, which comes out the same.
- Files made by SCons (shaders, documentation, translations) are made in one run of SCons, and only when
  one of their sources changed. The ninja file of SCons asks for them one at a time. When nothing but
  shaders changed, they are made without SCons.
- Every compile goes through ccache if there is one, so a new worktree, another branch or an undone
  change costs seconds. CCACHE_DIR is shared by all worktrees next to each other.
- Files with the same flags are compiled in bundles, which read the headers they share once. This is
  what "scu_build=yes" does for a part of the files. A bundle with an edited file is built as single
  files from then on, so that a change to one file compiles one file. The same goes for the bundles
  that use an edited header or shader, if they are few.
- With clang, the headers that most files use are compiled once and then loaded ("PRECOMPILED_HEADERS").
  Files are bundled by which of these they read, so that a change to one of them reaches few others.
- With clang, compile_changed_code.py stops halfway when a changed header did not change the code of a
  file.
- The editor is built without optimizations in the files that run once or wait for the user ("COLD").
- There is no link time optimization, which takes minutes for every build and brings nothing to
  imports and exports. For a build to give away, "lto=thin" keeps the finished parts for the next one.

Other platforms and targets work the same, for example Windows with the MINGW_PREFIX variable set:

    misc/scripts/fast_build.py platform=windows target=template_release

Needs clang, mold and ninja (with its Python module "ninja_syntax"). JOBS sets the number of compiles
that run at the same time.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zlib
from collections import defaultdict
from pathlib import Path

OPTIONS = {
    "platform": "linuxbsd",
    "target": "editor",
    # What "production=yes" sets, without its slow compression of documentation and translations.
    "debug_symbols": "no",
    "progress": "no",
    "lto": "none",
    "use_llvm": "yes",
    "extra_suffix": "fast",
}
# Finished parts of the engine, for builds with "lto=thin". Shared by all worktrees next to each other.
LINK_CACHE = Path("../.thinlto")
LINK_CACHE_POLICY = "prune_after=720h:cache_size_bytes=5g"
# Files by the code in them, see compile_changed_code.py. Shared too.
COMPILED_CODE = Path("../.compiled_code")
# The size of the files in a bundle, more takes too long for a single one at the end of a build.
BUNDLE_BYTES = int(os.environ.get("BUNDLE_BYTES", 250_000))
BUNDLE_FILES = int(os.environ.get("BUNDLE_FILES", 24))
# Files with names that are also in another file of their bundle.
ALONE = {
    "core/variant/variant_utility.cpp",
    "editor/docks/file_system_dock.cpp",
    "editor/inspector/editor_resource_preview.cpp",
    "modules/openxr/register_types.cpp",
    "modules/openxr/extensions/openxr_fb_foveation_extension.cpp",
    "modules/openxr/extensions/openxr_fb_update_swapchain_extension.cpp",
    # Clash with the names of X11 (Font, Glyph, Window).
    "modules/openxr/openxr_api.cpp",
    "platform/linuxbsd/tts_linux.cpp",
    # Have other values for the same macros (BUS_OBJECT_NAME).
    "platform/linuxbsd/freedesktop_portal_desktop.cpp",
    "platform/linuxbsd/freedesktop_screensaver.cpp",
    # Has the code of the test library, which is left out when another file includes the library first.
    "tests/test_macros.cpp",
    # Uses a macro of Windows (FAILED) that the engine takes away.
    "platform/windows/winrt_utils.cpp",
    "servers/movie_writer/movie_writer.cpp",
    # Use parts that are left out of the build, the linker drops these files as nothing uses them.
    "thirdparty/harfbuzz/src/hb-subset.cc",
    "thirdparty/harfbuzz/src/hb-vector-paint.cc",
    "thirdparty/icu4c/common/ubiditransform.cpp",
    # Clash with other files of their library.
    "thirdparty/embree/common/lexers/tokenstream.cpp",
    "thirdparty/embree/kernels/bvh/bvh_builder_sah.cpp",
    "thirdparty/embree/kernels/bvh/bvh_builder_sah_mb.cpp",
    "thirdparty/embree/kernels/bvh/bvh_builder_sah_spatial.cpp",
    "thirdparty/embree/kernels/bvh/bvh_builder_twolevel.cpp",
    "thirdparty/embree/kernels/common/rtcore.cpp",
    "thirdparty/glslang/SPIRV/SpvBuilder.cpp",
    "thirdparty/icu4c/common/utrie2.cpp",
    "thirdparty/icu4c/common/utrie2_builder.cpp",
    "thirdparty/thorvg/src/renderer/tvgLoaderMgr.cpp",
}
# Libraries that take less time in bundles, and have few names that are in more than one file.
BUNDLED_LIBRARIES = {
    "astcenc",
    "embree",
    "glslang",
    "graphite",
    "harfbuzz",
    "icu4c",
    "jolt_physics",
    "manifold",
    "meshoptimizer",
    "msdfgen",
    "openxr",
    "thorvg",
}
# Edited files that keep their bundle split, the oldest one is forgotten first.
MAX_LOOSE_FILES = 32
# With more bundles than this behind a header it is faster to build them as they are.
MAX_BUNDLES_OF_HEADER = 8
MIN_PRECOMPILED_USERS = 12
# Windows and tools of the editor wait for the user, they work as well without optimizations. Imports and
# exports do not.
COLD = re.compile(r"editor/(?!import/|export/|file_system/)|modules/.*/editor/|scene/debugger/")
# Headers that most files of a part of the engine read, compiled once for all of them. A file belongs to the
# first part whose first header it reads, also through other headers, or else to the last part. Only files of
# the same part share a bundle. The list has more headers that nearly all files of the part read. Each part has
# the headers of the parts after it too, and a change in one of them builds the whole part again.
PRECOMPILED_HEADERS = [
    (
        "editor/editor_node.h",
        ["scene/3d/node_3d.h", "scene/gui/box_container.h", "scene/resources/theme.h"],
    ),
    ("scene/gui/control.h", []),
    ("scene/main/node.h", ["scene/resources/texture.h"]),
    (
        "core/config/engine.h",
        [
            "core/config/project_settings.h",
            "core/io/file_access.h",
            "core/io/image.h",
            "core/object/callable_mp.h",
            "core/object/class_db.h",
            "core/object/script_language.h",
            "core/object/worker_thread_pool.h",
            "core/os/os.h",
        ],
    ),
]
# The words in a build step that can be there for a single file: defines, paths to headers, and other inputs.
OWN_WORDS = re.compile(r'"-[DI](?:[^"\\]|\\.)*"|(?<=\s)thirdparty/\S+\.h(?=\s)')
MADE_BY_SCONS = {"TEMPLATE", "GENERATED_CMD"}
# The daemon that makes one file at a time, and the ninja file making itself again.
DROPPED = {"SCONS_DAEMON", "EXIT_SCONS_DAEMON", "REGENERATE", "CMD"}
# A compiler to use instead of the one of the system, if it is there. The builds from the LLVM project are
# trained on real code, and an allocator made for speed (mimalloc) saves some more.
LLVM = Path(__file__).resolve().parents[3] / ".llvm"
ALLOCATOR = LLVM / "lib/libmimalloc.so.3"
BUNDLE_SOURCES = Path("bin/ninja/sources")
# What each file includes, to not read them all for every build.
INCLUDES = Path("bin/ninja/includes.json")
INCLUDE = re.compile(r'^[ \t]*#[ \t]*include[ \t]*"([^"]+)"', re.MULTILINE)
JOBS = os.environ.get("JOBS") or str((os.cpu_count() or 4) * 3 // 4)
VERSION_HASH = Path("core/version_hash.gen.cpp")


def run(*command):
    return subprocess.run(command, stdout=subprocess.PIPE, text=True, check=True).stdout


def write_if_changed(path, text):
    if not path.exists() or path.read_text() != text:
        path.write_text(text)


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def stamp(path):
    try:
        info = os.stat(path)
    except OSError:
        return None
    return [info.st_mtime_ns, info.st_size]


def git_files(*arguments):
    return {name for name in run("git", *arguments, "-z").split("\0") if name}


def all_options(arguments):
    """The options for SCons: the ones in `arguments` with the defaults for all others."""
    options = OPTIONS | dict(argument.split("=", 1) for argument in arguments)
    if options["platform"] == "linuxbsd":
        options = {"use_static_cpp": "yes", "linker": "mold" if options["lto"] == "none" else "lld"} | options
        if (LLVM / "bin/clang++").exists() and options["use_llvm"] == "yes":
            options = {"CC": LLVM / "bin/clang", "CXX": LLVM / "bin/clang++"} | options
    elif options["platform"] == "windows":
        options = {"use_mingw": "yes"} | options
    if options["lto"] == "thin":
        LINK_CACHE.mkdir(exist_ok=True)
        cache = f"-Wl,--thinlto-cache-dir={LINK_CACHE.resolve()},--thinlto-cache-policy={LINK_CACHE_POLICY}"
        options["linkflags"] = f"{options.get('linkflags', '')} {cache}".strip()
    return [f"{name}={value}" for name, value in options.items()]


def described_by_scons(options, files):
    """
    Everything SCons decides on, other than the contents of source files: the options with the build
    scripts, and the names of all files.
    """
    names = sorted(name for name in files if not name.startswith("misc/") and os.path.exists(name))
    scripts = [name for name in names if name.endswith((".py", ".gdbuild", "SCsub", "SConstruct"))]
    if os.path.exists("custom.py"):
        scripts.append("custom.py")
    rules = hashlib.sha256("\n".join(options + scripts).encode())
    for script in scripts:
        rules.update(hashlib.sha256(Path(script).read_bytes()).digest())
    return {"rules": rules.hexdigest(), "names": hashlib.sha256("\n".join(names).encode()).hexdigest()}


def scons(directory, name, arguments):
    log = directory / f"{name}.log"
    start = time.monotonic()
    with log.open("w") as output:
        done = subprocess.run(["scons", *arguments], stdout=output, stderr=subprocess.STDOUT)
    if done.returncode != 0:
        sys.exit(log.read_text())
    print(f"  {time.monotonic() - start:.1f} s", flush=True)


def split_steps(text):
    """Yields (rule, outputs, inputs, text) for each part of a ninja file, rule is "" if it builds nothing."""
    for part in re.split(r"^(?=\w)", text, flags=re.MULTILINE):
        if not part.startswith("build "):
            yield "", [], [], part
            continue
        # Up to the first line that does not go on in the next one.
        head = re.match(r"(?:.*\$\n)*.*", part).group()
        outputs, inputs = head.replace("$\n", " ").removeprefix("build ").split(": ", 1)
        rule, *inputs = inputs.split()
        if rule.startswith(("CC", "CXX")):
            # SCons builds these again after a change in a library. The compiler lists the headers they
            # include, so all it does is make them wait for the whole library.
            start = head.index(": ")
            part = part[:start] + re.sub(r" \S+\.o(?=\s)", " ", head[start:]) + part[len(head) :]
            inputs = [name for name in inputs if not name.endswith(".o")]
        yield (
            rule,
            [name for name in outputs.split() if name != "|"],
            [name for name in inputs if name not in ("|", "||")],
            part,
        )


def make_shader_files(names):
    """Makes the files itself if all of them come from shaders, SCons needs 2 s to start. Returns if it did."""
    if not all(re.search(r"\.glsl\.gen\.(h|cpp)$", name) for name in names):
        return False
    sys.path.insert(0, os.getcwd())
    from gles3_builders import build_gles3_header  # noqa: PLC0415
    from glsl_builders import build_raw_header, build_rd_header  # noqa: PLC0415

    for name in names:
        if name.endswith(".h"):
            if name.removesuffix(".h") + ".cpp" not in names:
                build = build_raw_header
            elif name.startswith("drivers/gles3/"):
                build = build_gles3_header
            else:
                build = build_rd_header
            build(name, name.removesuffix(".gen.h"))
    return True


def make_generated_files(directory, options, wanted, everything):
    """
    `wanted` lists [outputs, inputs]. Makes the ones with a source that is not as it was the last time,
    and returns the names of those with other contents than before.
    """
    record = directory / "generated.json"
    seen = {} if everything else read_json(record, {})
    made = {name for outputs, _ in wanted for name in outputs}
    stamps = {name: stamp(name) for _, inputs in wanted for name in inputs}

    def used():
        return {outputs[0]: [[name, stamps[name]] for name in inputs] for outputs, inputs in wanted}

    now = used()
    old = [
        name
        for outputs, _ in wanted
        if seen.get(outputs[0]) != now[outputs[0]] or not all(map(os.path.exists, outputs))
        for name in outputs
    ]
    if old:
        record.unlink(missing_ok=True)
        print(f"Making {len(old)} generated files", flush=True)
        before = {name: (Path(name).read_bytes(), os.stat(name)) for name in old if os.path.exists(name)}
        if everything or not make_shader_files(old):
            scons(directory, "generated", [*options, f"-j{os.cpu_count()}", *old])
        # Most edits change one of the files made from it, users of the others need not be built again.
        same = {name for name, (contents, _) in before.items() if Path(name).read_bytes() == contents}
        for name in same:
            os.utime(name, ns=(before[name][1].st_atime_ns, before[name][1].st_mtime_ns))
        old = [name for name in old if name not in same]
        # A few are made from others. The rest keeps the time from before, not to miss an edit made meanwhile.
        stamps.update((name, stamp(name)) for name in made & stamps.keys())
        record.write_text(json.dumps(used()))
    return old


def update_version_hash():
    """Every commit changes this file, which is no reason to describe the whole build again."""
    commit, time = run("git", "log", "-1", "--pretty=format:%H %ct", "--no-show-signature").split()
    text = VERSION_HASH.read_text()
    text = re.sub(r'(GODOT_VERSION_HASH = ")\w*', rf"\g<1>{commit}", text)
    text = re.sub(r"(GODOT_VERSION_TIMESTAMP = )\d+", rf"\g<1>{time}", text)
    write_if_changed(VERSION_HASH, text)


def split_files(files, sizes):
    """
    Splits at the file near the middle with the lowest checksum, until every part is small enough.
    Unlike parts of equal length, nearly all of them stay as they are when a file is added or removed.
    """
    if len(files) <= 1 or (len(files) <= BUNDLE_FILES and sum(sizes[name] for name in files) <= BUNDLE_BYTES):
        return [files]
    margin = max(len(files) // 3, 1)
    middle = min(range(margin, len(files) - margin + 1), key=lambda i: zlib.crc32(files[i].encode()))
    return split_files(files[:middle], sizes) + split_files(files[middle:], sizes)


def without_optimizations(steps):
    """
    Returns the steps with cold files compiled at -O0, and the names of their objects. The linker keeps the
    first one of equal functions, so these objects go last: the rest of the engine must not get the slow ones.
    """
    changed = []
    cold = set()
    for rule, outputs, inputs, text in steps:
        if rule.startswith("CXX") and COLD.match(inputs[0]) and '"-O2"' in text:
            text = text.replace('"-O2"', '"-O0"')
            cold.add(outputs[0])
        changed.append((rule, outputs, inputs, text))
    return changed, cold


def find_parts(sources):
    """Returns the part of PRECOMPILED_HEADERS that each file belongs to, by its number."""
    last = read_json(INCLUDES, {})
    includes = {}
    users = defaultdict(list)
    waiting = list(sources)
    while waiting:
        name = waiting.pop()
        if name in includes:
            continue
        info = stamp(name)
        if info and last.get(name, [None])[0] == info:
            includes[name] = last[name]
        else:
            includes[name] = [info, INCLUDE.findall(Path(name).read_text(errors="replace")) if info else []]
        for found in includes[name][1]:
            # Next to the file, or from the main directory. A name that is not there has no users to look for.
            for header in {found, os.path.normpath(os.path.join(os.path.dirname(name), found))}:
                users[header].append(name)
                waiting.append(header)
    if includes != last:
        INCLUDES.write_text(json.dumps(includes))

    def readers(header):
        found = set()
        waiting = [header]
        while waiting:
            new = [name for name in users[waiting.pop()] if name not in found]
            found.update(new)
            waiting += new
        return found

    last_part = len(PRECOMPILED_HEADERS) - 1
    parts = dict.fromkeys(sources, last_part)
    for part in reversed(range(last_part)):
        header = PRECOMPILED_HEADERS[part][0]
        # Includes for the editor are also seen in the other builds, which do not have its headers.
        if header.replace(".h", ".cpp") in parts:
            parts.update(dict.fromkeys(readers(header).intersection(sources), part))
    return parts


def make_bundles(directory, steps, parts):
    """Returns the files of each bundle by the name of its object, and the build step of each file."""
    users = {
        name: outputs[0] for rule, outputs, inputs, _ in steps if rule.startswith(("AR", "LINK")) for name in inputs
    }
    alike = defaultdict(list)
    compiled = {}
    for rule, outputs, inputs, text in steps:
        if not rule.startswith("CXX") or ".gen." in inputs[0] or inputs[0] in ALONE:
            continue
        source, output = inputs[0], outputs[0]
        library = re.search(r"thirdparty/([^/]+)", source)
        if library and library[1] not in BUNDLED_LIBRARIES:
            continue
        compiled[source] = (output, text)
        flags = "".join(text.replace(output, "").replace(source, "").split("$\n"))
        # Only the engine's own files get the precompiled headers, so a bundle never has both kinds.
        alike[users.get(output), bool(library), parts.get(source), re.sub(" +", " ", flags)].append(source)

    sizes = {name: os.path.getsize(name) for name in compiled}
    bundles = {}
    for files in alike.values():
        for part in split_files(sorted(files), sizes):
            if len(part) > 1:
                name = part[0].rsplit(".", 1)[0].replace("/", "_")
                bundles[f"{directory}/bundles/{name}.o"] = part
    return bundles, compiled


def bundles_using(ninja_file, bundles, headers):
    """The bundles that included one of the headers the last time they were built."""
    found = []
    output = ""
    # Files left from an older choice of bundles may have the name of a new one.
    text = ninja_file.read_text()
    bundles = [output for output in bundles if f"{output}:" in text]
    if not bundles:
        return []
    for line in run("ninja", "-f", str(ninja_file), "-t", "deps", *bundles).splitlines():
        if not line.startswith(" "):
            output = line.split(":", 1)[0]
        elif line.strip() in headers and output not in found[-1:]:
            found.append(output)
    return found


def split_edited_bundles(directory, ninja_file, bundles, edited):
    """Returns the bundles without the ones to build as single files."""
    record = directory / "loose.json"
    last = read_json(record, {"files": [], "time": 0})
    now = time.time_ns()
    changed = {name: info[0] for name in edited if (info := stamp(name)) and info[0] > last["time"]}
    loose = [name for name in last["files"] if name not in changed]
    whole = {output: files for output, files in bundles.items() if not any(name in loose for name in files)}
    built = {output: info[0] for output in whole if (info := stamp(output))}
    for output, built_at in built.items():
        loose += [name for name in whole[output] if changed.get(name, 0) > built_at]

    headers = {name for name in changed if not name.endswith((".cpp", ".c"))}
    if headers and built and ninja_file.exists():
        found = bundles_using(ninja_file, built, headers)
        if len(found) <= MAX_BUNDLES_OF_HEADER:
            loose += [bundles[output][0] for output in found]

    loose = loose[-MAX_LOOSE_FILES:]
    record.write_text(json.dumps({"files": loose, "time": now}))
    return {output: files for output, files in bundles.items() if not any(name in loose for name in files)}


def use_precompiled_headers(texts, bundles, parts):
    """
    Returns the build steps with the common headers read from compiled files. Every way to optimize needs its
    own. The defines of single modules do not matter, as none of the headers looks at them.
    """
    users = defaultdict(list)
    for i, text in enumerate(texts):
        found = re.match(r"build (?:\$\n\s*)?(\S+): (?:\$\n\s*)?CXX(?:_RSP)? (?:\$\n\s*)?(\S+\.cpp)", text)
        if not found or "clang++" not in text or ".gen." in found[2]:
            continue
        source = bundles.get(found[1], [found[2]])[0]
        if source not in parts:
            continue
        flags = " ".join(re.findall(r'"(-(?:O|g|flto|std=)[^"]*)"', text))
        users[parts[source], flags].append((i, found[1], found[2]))

    texts = list(texts)
    # The define turns off a check that a file does not include too much. Bundles turn it off too. The rest
    # makes the paths in the compiled headers relative to this directory, so that all worktrees make the same.
    options = '"-DSCU_BUILD_ENABLED=" "-Xclang" "-isysroot" "-Xclang" "."'
    # Too few files to be worth it use the headers of the next, more general part.
    for part in range(len(PRECOMPILED_HEADERS) - 1):
        for flags in [flags for other, flags in users if other == part]:
            if len(users[part, flags]) < MIN_PRECOMPILED_USERS:
                users[part + 1, flags] += users.pop((part, flags))
    for (part, _), group in users.items():
        if len(group) < MIN_PRECOMPILED_USERS:
            continue
        lists = [[needed, *others] for needed, others in reversed(PRECOMPILED_HEADERS[part:])]
        names = list(dict.fromkeys(name for names in lists for name in names))
        content = "".join(f'#include "{name}"\n' for name in names)
        header = f"{BUNDLE_SOURCES}/precompiled_{zlib.crc32(content.encode()):08x}.h"
        write_if_changed(Path(header), content)
        first, output, source = group[0]
        # Defines, paths and inputs that only some of the files have would change the name with the order of the
        # files, and everything would be built again after an edit that splits a bundle.
        shared = set.intersection(*(set(OWN_WORDS.findall(texts[i])) for i, _, _ in group))
        step = OWN_WORDS.sub(lambda found: found[0] if found[0] in shared else "", texts[first])
        header_options = f'{options} "-x" "c++-header" "-fpch-instantiate-templates" "-Xclang" "-fno-pch-timestamp"'
        step = step.replace('"-c"', f'{header_options} "-Xclang" "-relocatable-pch"', 1).replace(source, header)
        # The name depends on all that goes in, for ccache to know the file in another build or worktree.
        words = " ".join(step.replace(output, "").replace("$\n", " ").split())
        compiled = f"{BUNDLE_SOURCES}/precompiled_{zlib.crc32(words.encode()):08x}.pch"
        texts.append(step.replace(output, compiled))
        for i, _, _ in group:
            text = texts[i].replace(" ||", f" {compiled} ||", 1)
            texts[i] = text.replace("  rspc = ", f'  rspc = {options} "-include-pch" "{compiled}" ', 1)
    return texts


def make_ninja_file(directory, steps, bundles, compiled, cold, parts, launcher):
    # What takes the place of the object of each file in a bundle: the first one becomes the bundle.
    replaced = {}
    bundled = set()
    bundle_steps = []
    for output, files in bundles.items():
        content = "".join(["#define SCU_BUILD_ENABLED\n", *(f'#include "{name}"\n' for name in files)])
        # The name depends on nothing but the content, for ccache to find the bundle with other options.
        source = f"{BUNDLE_SOURCES}/{Path(output).stem}_{zlib.crc32(content.encode()):08x}.cpp"
        write_if_changed(Path(source), content)
        bundled.update(files)
        replaced.update((compiled[name][0], "") for name in files)
        first, text = compiled[files[0]]
        replaced[first] = output
        bundle_steps.append(text.replace(first, output).replace(files[0], source))
    last = [name for name in (replaced.get(name, name) for name in sorted(cold)) if name]
    replaced.update(dict.fromkeys(cold, ""))

    out = []
    for rule, _, inputs, text in steps:
        if rule in MADE_BY_SCONS or rule in DROPPED or ".ninja/scons_daemon_dirty" in text or "ninja_scons" in text:
            continue
        if rule.startswith("CXX") and inputs[0] in bundled:
            continue
        if rule.startswith(("AR", "LINK")):
            text = re.sub(
                r'("?)(bin/obj/[^\s"]+\.o)\1(?!\w)',
                lambda found: found[1] + new + found[1] if (new := replaced.get(found[2], found[2])) else "",
                text,
            )
            # SCons writes two flags as one, and adds the "s" of the first one to the second.
            text = text.replace('"rc --thins"', '"rcs" "--thin"')
            if last and rule.startswith("LINK"):
                text = text.replace(" |", "".join(f" $\n    {name}" for name in last) + " |", 1)
                text = re.sub(r"(  rspc = (?:.*\$\n)*.*)", lambda found: " ".join([found[1], *last]), text)
        elif text.startswith("default"):
            text = " ".join(name for name in text.split() if name != "$" and not name.startswith("bin/obj/")) + "\n"
        elif text.startswith("builddir"):
            # Ninja forgets the headers of files that are not in the build it runs.
            text = f"builddir = {directory}\n"
        elif text.startswith(("rule CC", "rule CXX")):
            text = re.sub(r"command = \$env(?=\$C)", f"command = {launcher}", text)
        out.append(text)
    # SCons repeats PATH in every step, and another one would build everything again.
    return re.sub(
        r"^  env = (?:.*\$\n)*.*\n",
        "",
        "".join(use_precompiled_headers(out + bundle_steps, bundles, parts)),
        flags=re.MULTILINE,
    )


def main():
    os.chdir(Path(__file__).resolve().parents[2])
    options = all_options(sys.argv[1:])
    directory = Path("bin/ninja") / hashlib.sha256("\n".join(options).encode()).hexdigest()[:12]
    shim = directory / "python/ninja"
    shim.mkdir(parents=True, exist_ok=True)

    # SCons looks for the ninja package of PyPI, a few lines make the one of the system do. It only loads
    # this to describe a build, so it is also the place to make that faster.
    scripts = Path("misc/scripts").resolve()
    write_if_changed(
        shim / "__init__.py",
        f'import sys\n\nBIN_DIR = "{Path(shutil.which("ninja") or "").parent}"\n'
        f'sys.path.append("{scripts}")\nimport describe_faster\n',
    )
    write_if_changed(shim / "ninja_syntax.py", "from ninja_syntax import *\n")
    environment_path = [str(shim.parent.resolve()), os.environ.get("PYTHONPATH", "")]
    os.environ["PYTHONPATH"] = ":".join(filter(None, environment_path))

    described = directory / "scons.ninja"
    state_file = directory / "state"
    # Different options make different files with the same names, for example the list of modules.
    last_file = Path("bin/ninja/last")
    untracked = git_files("ls-files", "--others", "--exclude-standard")
    state = described_by_scons(options, git_files("ls-files") | untracked)
    same_directory = last_file.exists() and last_file.read_text() == directory.name
    old_state = read_json(state_file, {}) if same_directory and described.exists() else {}
    everything = old_state.get("rules") != state["rules"]
    if old_state != state:
        state_file.unlink(missing_ok=True)
        last_file.unlink(missing_ok=True)
        print("Describing the build with SCons", flush=True)
        scons(directory, "scons", [*options, "ninja=yes", "ninja_auto_run=no", f"ninja_file={described}"])

    steps = list(split_steps(described.read_text()))
    wanted = [
        [outputs, [name for name in inputs if not name.startswith((".ninja/", "_ninja"))]]
        for rule, outputs, inputs, _ in steps
        if rule in MADE_BY_SCONS
    ]
    generated = make_generated_files(directory, options, wanted, everything)
    update_version_hash()
    if old_state != state:
        state_file.write_text(json.dumps(state))
        last_file.write_text(directory.name)

    ccache = shutil.which("ccache")
    if ccache:
        os.environ.setdefault("CCACHE_DIR", str(Path("../.ccache").resolve()))
        os.environ.setdefault("CCACHE_MAXSIZE", "20G")
        # Results are shared between worktrees, and the list of headers from the compiler is enough to
        # find them again, without running the preprocessor first.
        os.environ["CCACHE_BASEDIR"] = os.getcwd()
        os.environ["CCACHE_NOHASHDIR"] = "1"
        os.environ["CCACHE_DEPEND"] = "1"
        os.environ["CCACHE_SLOPPINESS"] = "pch_defines,time_macros"
        os.environ["CCACHE_PREFIX"] = str(Path("misc/scripts/compile_changed_code.py").resolve())
        os.environ.setdefault("COMPILED_CODE_DIR", str(COMPILED_CODE.resolve()))
    ninja_file = directory / "build.ninja"
    BUNDLE_SOURCES.mkdir(exist_ok=True)
    cold = set()
    if "target=editor" in options and "lto=none" in options:
        steps, cold = without_optimizations(steps)
    sources = [inputs[0] for rule, _, inputs, _ in steps if rule.startswith("CXX")]
    parts = find_parts([name for name in sources if name.endswith(".cpp") and not name.startswith("thirdparty/")])
    bundles, compiled = make_bundles(directory, steps, parts)
    edited = git_files("diff", "--name-only", "HEAD") | untracked | set(generated)
    whole = split_edited_bundles(directory, ninja_file, bundles, edited)
    launcher = f"{ccache} " if ccache else ""
    write_if_changed(ninja_file, make_ninja_file(directory, steps, whole, compiled, cold, parts, launcher))

    if ALLOCATOR.exists():
        os.environ["LD_PRELOAD"] = " ".join(filter(None, [str(ALLOCATOR), os.environ.get("LD_PRELOAD")]))

    sys.stdout.flush()
    os.execvp("ninja", ["ninja", "-f", str(ninja_file), "-j", JOBS])


if __name__ == "__main__":
    main()
