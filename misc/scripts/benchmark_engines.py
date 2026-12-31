#!/usr/bin/env python3
"""Compares how fast engine builds run: python misc/scripts/benchmark_engines.py EDITOR [EDITOR...]

Shows milliseconds, the best of ROUNDS (3) for each, and the others in percent of the first one. The builds
take turns, so that other work on the computer slows all of them.
"""

import os
import re
import resource
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

SCRIPT = """
extends SceneTree

func measure(title: String, work: Callable) -> void:
	var best := INF
	for i in 5:
		var start := Time.get_ticks_usec()
		work.call()
		best = minf(best, Time.get_ticks_usec() - start)
	print("BENCHMARK %s %.1f" % [title, best / 1000.0])

func loop() -> void:
	var sum := 0
	for i in 3000000:
		sum += i % 7

func dictionary() -> void:
	var numbers := {}
	for i in 300000:
		numbers[i] = i
	for i in 300000:
		numbers[str(i)] = numbers[i]

func string() -> void:
	var text := ""
	for i in 100000:
		text += str(i)
	text.split("9")
	text.replace("12", "x")
	text.md5_text()

func array() -> void:
	var numbers := []
	for i in 300000:
		numbers.append(randf())
	numbers.sort()
	numbers.map(func(x: float) -> float: return x * 2)

func nodes() -> void:
	var root := Node.new()
	for i in 40000:
		var node := Node3D.new()
		node.name = "n%d" % i
		root.add_child(node)
	root.free()

func json() -> void:
	var entries := []
	for i in 60000:
		entries.append({"a": i, "b": [1, 2, 3], "c": "text"})
	JSON.parse_string(JSON.stringify(entries))

func mesh() -> void:
	for i in 40:
		var sphere := SphereMesh.new()
		sphere.radial_segments = 256
		sphere.rings = 128
		sphere.get_mesh_arrays()

func vector() -> void:
	var direction := Vector3.ONE
	for i in 1000000:
		direction = direction.rotated(Vector3.UP, 0.1).normalized()

func var_text() -> void:
	var points := []
	for i in 60000:
		points.append(Vector3(i, 1, 2))
	str_to_var(var_to_str(points))

func _init() -> void:
	for work: Callable in [loop, dictionary, string, array, nodes, json, mesh, vector, var_text]:
		measure(work.get_method(), work)
	quit()
"""


def processor_time(command):
    before = resource.getrusage(resource.RUSAGE_CHILDREN).ru_utime
    subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    return 1000 * (resource.getrusage(resource.RUSAGE_CHILDREN).ru_utime - before)


def main():
    builds = [str(Path(name).resolve()) for name in sys.argv[1:]]
    if not builds:
        sys.exit(__doc__)
    found = defaultdict(lambda: [float("inf")] * len(builds))
    with tempfile.TemporaryDirectory() as project:
        Path(project, "project.godot").write_text("config_version=5\n")
        Path(project, "benchmark.gd").write_text(SCRIPT)
        documentation = Path(project, "documentation")
        documentation.mkdir()
        for _ in range(int(os.environ.get("ROUNDS", 3))):
            for i, build in enumerate(builds):
                command = [build, "--headless", "--path", project]
                output = subprocess.run([*command, "-s", "benchmark.gd"], capture_output=True, text=True, check=True)
                results = {name: float(time) for name, time in re.findall(r"BENCHMARK (\S+) (\S+)", output.stdout)}
                results["editor start"] = processor_time([*command, "--editor", "--quit"])
                results["doctool"] = processor_time([build, "--headless", "--doctool", str(documentation)])
                for name, time in results.items():
                    found[name][i] = min(time, found[name][i])
    for name, times in found.items():
        print(
            f"{name:<14}",
            *(f"{time:8.0f}" for time in times),
            *(f"{100 * time / times[0]:5.0f}%" for time in times[1:]),
        )


if __name__ == "__main__":
    main()
