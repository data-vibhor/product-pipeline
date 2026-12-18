"""Definitions a diff relies on, for the reviewer.

A reviewer that sees only the diff guesses about code outside it: a function's arguments, a
field's default. This module finds the names the changed Python files import from the repo
itself and returns their signatures: def lines with the docstring, and class headers with
their fields and method signatures. Bodies are left out to keep the request small, since
Groq's free tier refuses a request over 8K tokens.
"""

import ast
from pathlib import Path

CONTEXT_CHARS = 8000


def _signature(source: str, node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    lines = source.splitlines()
    first = node.body[0]
    end = first.lineno - 1
    text = "\n".join(lines[node.lineno - 1 - len(node.decorator_list): end])
    doc = ast.get_docstring(node)
    if doc and isinstance(first, ast.Expr):
        text += f'\n    """{doc.strip().splitlines()[0]}"""'
    return text + "\n    ..."


def _class_outline(source: str, node: ast.ClassDef) -> str:
    lines = source.splitlines()
    out = lines[node.lineno - 1 - len(node.decorator_list): node.body[0].lineno - 1]
    for item in node.body:
        if isinstance(item, ast.AnnAssign | ast.Assign):
            out.append("    " + (ast.get_source_segment(source, item) or "").strip())
        elif isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
            out += ["    " + line for line in _signature(source, item).splitlines()]
    return "\n".join(out)


def _find(tree: ast.Module, name: str) -> ast.AST | None:
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and node.name == name:
            return node
    return None


def _imported_from(tree: ast.Module, name: str) -> str | None:
    for node in tree.body:
        if (
            isinstance(node, ast.ImportFrom) and not node.level and node.module
            and any((a.asname or a.name) == name for a in node.names)
        ):
            return node.module
    return None


def _annotation_names(node: ast.AST) -> list[str]:
    """Names used in a function's annotations, for example the Settings in -> Settings."""
    if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        return []
    notes = [a.annotation for a in node.args.args + node.args.kwonlyargs if a.annotation]
    notes += [node.returns] if node.returns else []
    return [n.id for note in notes for n in ast.walk(note) if isinstance(n, ast.Name)]


def _module_path(root: Path, module: str) -> Path | None:
    base = root.joinpath(*module.split("."))
    for path in (base.with_suffix(".py"), base / "__init__.py"):
        if path.is_file():
            return path
    return None


def _conftest_outline(source: str) -> str:
    """Module-level settings (such as os.environ lines) and fixture signatures of a conftest."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ""
    out = []
    for node in tree.body:
        if isinstance(node, ast.Assign | ast.AnnAssign):
            out.append((ast.get_source_segment(source, node) or "").strip()[:200])
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.decorator_list:
            out.append(_signature(source, node))
    return "\n".join(out)


def _conftests(root: Path, files: dict[str, str]) -> list[str]:
    """conftest.py files that apply to changed test files: their folder and the folders above."""
    found: list[str] = []
    for name in files:
        parts = Path(name).parts
        if "tests" not in parts and not Path(name).name.startswith("test_"):
            continue
        folder = Path(name).parent
        while True:
            rel = (folder / "conftest.py").as_posix().removeprefix("./")
            if rel not in found and (rel in files or (root / rel).is_file()):
                found.append(rel)
            if folder == Path(".") or folder == Path(""):
                break
            folder = folder.parent
    return found


def used_definitions(root: Path, files: dict[str, str], limit: int = CONTEXT_CHARS) -> str:
    """Outlines of what the changed files import from the repo, capped at `limit` characters.

    Follows a name re-exported through another module, and the classes named in a
    function's annotations, one step each.
    """
    def source_of(rel: str) -> str:
        return files.get(rel) or (root / rel).read_text()  # a changed file: its new version

    wanted: list[tuple[str, str, int]] = []  # (module, name, depth)
    for name, text in files.items():
        if not name.endswith(".py"):
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and not node.level and node.module:
                wanted += [(node.module, a.name, 0) for a in node.names]

    seen: set[tuple[str, str]] = set()
    blocks: list[str] = []
    size = 0
    # pytest loads conftest.py without an import, so a reviewer of a test change would not
    # otherwise see the environment and fixtures the test runs with.
    for rel in _conftests(root, files):
        outline = _conftest_outline(source_of(rel))
        block = f"# {rel} (loaded by pytest for these tests)\n{outline}\n" if outline else ""
        if block and size + len(block) <= limit:
            blocks.append(block)
            size += len(block)
    while wanted:
        module, name, depth = wanted.pop(0)
        path = _module_path(root, module)
        if path is None:
            continue
        rel = path.relative_to(root).as_posix()
        if (rel, name) in seen:
            continue
        seen.add((rel, name))
        source = source_of(rel)
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        node = _find(tree, name)
        if node is None:
            origin = _imported_from(tree, name)
            if origin and depth < 2:
                wanted.append((origin, name, depth + 1))
            continue
        if isinstance(node, ast.ClassDef):
            outline = _class_outline(source, node)
        else:
            outline = _signature(source, node)
            if depth < 2:
                for ann in _annotation_names(node):
                    origin = module if _find(tree, ann) else _imported_from(tree, ann)
                    if origin:
                        wanted.append((origin, ann, depth + 1))
        block = f"# {rel}\n{outline}\n"
        if size + len(block) > limit:
            break
        blocks.append(block)
        size += len(block)
    return "".join(blocks)
