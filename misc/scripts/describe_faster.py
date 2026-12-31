"""
Makes SCons describe a build for Ninja in less time. fast_build.py lets SCons import this.

SCons works out the command of every file from nothing, though all files of a library have the same one but
for the names. It also reads and writes what it knows of each file from the last build, which is of no use
here, as Ninja decides what to build.
"""

import atexit
import gc
import os
import sys
from typing import Any

import SCons.Action
import SCons.Node
import SCons.Node.FS
import SCons.SConsign
import SCons.Script.Main
import SCons.Taskmaster

commands: dict[tuple[int, int], tuple[Any, ...]] = {}
process_command = SCons.Action.CommandAction.process


def process(self, target, source, env, executor=None, overrides=None):
    # Files with options of their own are left alone.
    simple = executor and not overrides and not any(executor.overridelist) and len(target) == len(source) == 1
    if not simple:
        return process_command(self, target, source, env, executor, overrides)
    names = str(target[0]), str(source[0])
    # The environment is part of the value too, for its id to stay in use.
    known = commands.get((id(self), id(executor.env)))
    if known is None:
        result = process_command(self, target, source, env, executor, overrides)
        commands[id(self), id(executor.env)] = (
            [str(word) for word in result[0][0]],
            result[1:],
            names,
            self,
            executor.env,
        )
        return result
    words, rest, old_names, _, _ = known
    if names[0] in names[1] or old_names[0] in old_names[1] or old_names[1] in old_names[0]:
        return process_command(self, target, source, env, executor, overrides)
    return [[word.replace(old_names[0], names[0]).replace(old_names[1], names[1]) for word in words]], *rest


def leave():
    """Ends SCons without taking its million objects apart. A build that failed ends the usual way."""
    if SCons.Script.Main.exit_status:
        return
    atexit._run_exitfuncs()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


# The last thing that SCons calls before it ends.
SCons.Taskmaster.dump_stats = leave
SCons.Action.CommandAction.process = process
SCons.SConsign.write = lambda: None
SCons.Node.store_info_map[1] = lambda node: None
SCons.Node.FS.File.is_up_to_date = lambda self: False
# It all goes away in seconds, no need to look for what can go before.
gc.disable()
