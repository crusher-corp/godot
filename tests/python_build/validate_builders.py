#!/usr/bin/env python3

if __name__ != "__main__":
    raise ImportError(f"{__name__} should not be used as a module.")

import os
import sys
from collections.abc import Callable
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../"))

from gles3_builders import build_gles3_header
from glsl_builders import build_raw_header, build_rd_header

FUNC_PATH_KWARGS: list[tuple[Callable[..., None], str, dict[str, Any]]] = [
    (
        build_gles3_header,
        "tests/python_build/fixtures/gles3/vertex_fragment.out",
        {"shader": "tests/python_build/fixtures/gles3/vertex_fragment.glsl"},
    ),
    (
        build_raw_header,
        "tests/python_build/fixtures/glsl/compute.out",
        {"shader": "tests/python_build/fixtures/glsl/compute.glsl"},
    ),
    (
        build_raw_header,
        "tests/python_build/fixtures/glsl/vertex_fragment.out",
        {"shader": "tests/python_build/fixtures/glsl/vertex_fragment.glsl"},
    ),
    (
        build_rd_header,
        "tests/python_build/fixtures/rd_glsl/compute.out",
        {"shader": "tests/python_build/fixtures/rd_glsl/compute.glsl"},
    ),
    (
        build_rd_header,
        "tests/python_build/fixtures/rd_glsl/vertex_fragment.out",
        {"shader": "tests/python_build/fixtures/rd_glsl/vertex_fragment.glsl"},
    ),
]


def main() -> int:
    ret = 0

    def read(path: str) -> bytes | None:
        if not os.path.exists(path):
            return None
        with open(path, "rb") as file:
            return file.read()

    for func, path, kwargs in FUNC_PATH_KWARGS:
        # Some builders write the code of the shader to a file of its own.
        paths = [path, path.replace(".out", ".code.out")]
        old = [read(path) for path in paths]
        func(path, **kwargs)
        if old != [read(path) for path in paths]:
            ret += 1

    return ret


sys.exit(main())
