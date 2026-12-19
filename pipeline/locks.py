"""Pinned requirements files are generated, so the pipeline regenerates them itself.

The builder may not run commands or use the network, so it cannot run `uv pip compile`.
It states what it wants instead: a new or changed pin line in a requirements file, or a
new dependency in pyproject.toml. After each build round the pipeline reruns the command
written in the file's own header ("Regenerate with: uv pip compile ..."), upgrading only
the packages the builder pinned to a new version. The tool's output then replaces the
builder's edit, so a pinned file in a patch is always tool output.

Only a header command of the form `uv pip compile ...` with plain arguments is run, as an
argument list without a shell, and only when its -o names that same file.
"""

import re
import shlex
from collections.abc import Callable
from pathlib import Path

HEADER_RE = re.compile(r"Regenerate with:\s*(uv pip compile\s[^\n]+)")
SAFE_ARG_RE = re.compile(r"^[A-Za-z0-9_.=/:,+\-\[\]]+$")
PIN_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.\-]*)(?:\[[^\]]*\])?==([^\s;#]+)", re.MULTILINE)
REGEN_TIMEOUT = 300

Runner = Callable[[list[str], Path, int], tuple[int, str]]


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.lower())


def pins(text: str) -> dict[str, str]:
    return {_norm(m.group(1)): m.group(2) for m in PIN_RE.finditer(text)}


def regen_command(text: str, target: str) -> list[str] | None:
    """The header's uv pip compile command as an argument list, or None if it is not safe."""
    first = text.splitlines()[0] if text else ""
    match = HEADER_RE.search(first)
    if not match:
        return None
    try:
        args = shlex.split(match.group(1))
    except ValueError:
        return None
    if args[:3] != ["uv", "pip", "compile"] or not all(SAFE_ARG_RE.match(a) for a in args):
        return None
    if not header_args_safe(args[3:]):
        return None
    if "-o" not in args or args.index("-o") + 1 >= len(args) or args[args.index("-o") + 1] != target:
        return None
    return args


# The header comes from the repo, and the command runs with network. Only these options
# may appear: anything that names an index, a find-links folder or a path outside the
# repo root would redirect where packages come from (attacker review 3, 20 Dec 2026).
FLAG_ONLY = {"--universal", "--no-header", "--all-extras", "--generate-hashes", "--no-annotate",
             "--strip-extras", "--no-strip-extras", "--no-emit-index-url", "--quiet", "-q"}
FLAG_VALUE = {
    "--python-version": re.compile(r"^3\.\d{1,2}$"),
    "--extra": re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"),
    "--group": re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"),
    "--python-platform": re.compile(r"^[a-z0-9_-]+$"),
    "-o": re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.txt$"),
    "--output-file": re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.txt$"),
}
INPUT_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.(?:toml|in|txt)$")


def header_args_safe(args: list[str]) -> bool:
    i = 0
    while i < len(args):
        arg = args[i]
        name, eq, value = arg.partition("=")
        if arg in FLAG_ONLY:
            i += 1
        elif name in FLAG_VALUE:
            if not eq:
                if i + 1 >= len(args):
                    return False
                value = args[i + 1]
                i += 1
            if not FLAG_VALUE[name].match(value):
                return False
            i += 1
        elif not arg.startswith("-") and INPUT_FILE_RE.match(arg):
            i += 1
        else:
            return False
    return True


def pinned_files(work: Path) -> list[str]:
    """Requirements files in the repo root that carry a safe regenerate header."""
    found = []
    for path in sorted(work.glob("requirements*.txt")):
        if regen_command(path.read_text(errors="ignore"), path.name):
            found.append(path.name)
    return found


def regenerate(before: Path, work: Path, run: Runner) -> tuple[bool, str, list[str]]:
    """Regenerate pinned files when the builder touched them or pyproject.toml.

    Returns (ok, detail, files regenerated). ok is False only when the tool failed.
    """
    pyproject_changed = _read(before / "pyproject.toml") != _read(work / "pyproject.toml")
    done, notes = [], []
    for name in pinned_files(before):
        old, new = _read(before / name), _read(work / name)
        if old == new and not pyproject_changed:
            continue
        command = regen_command(old, name)
        if command is None:
            continue
        old_pins, wanted = pins(old), pins(new)
        upgrades = sorted(n for n, v in wanted.items() if old_pins.get(n) != v)
        args = [*command, *[a for n in upgrades for a in ("--upgrade-package", f"{n}=={wanted[n]}")]]
        code, out = run(args, work, REGEN_TIMEOUT)
        if code != 0:
            (work / name).write_text(new)
            return False, f"{name}: uv pip compile failed:\n{out[-1500:]}", done
        generated = _read(work / name)
        header = old.splitlines()[0]
        if not generated.startswith(header):
            generated = header + "\n" + generated
            (work / name).write_text(generated)
        got = pins(generated)
        missed = [f"{n}=={v}" for n, v in wanted.items() if n in upgrades and got.get(n) != v]
        moved = sorted(n for n in got if n not in upgrades and old_pins.get(n) not in (None, got[n]))
        line = f"{name}: regenerated"
        if upgrades:
            line += f", upgraded {', '.join(f'{n}=={wanted[n]}' for n in upgrades)}"
        if moved:
            line += f"; also moved, as the tool required: {', '.join(f'{n} {old_pins[n]}->{got[n]}' for n in moved)}"
        if missed:
            return False, line + f"; the tool did not reach {', '.join(missed)}", done
        done.append(name)
        notes.append(line)
    return True, "\n".join(notes), done


def _read(path: Path) -> str:
    return path.read_text(errors="ignore") if path.is_file() else ""
