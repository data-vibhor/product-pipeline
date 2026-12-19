from pipeline import change
from pipeline import changeaudit as ca


def tree(root, files):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


PYPROJECT = '[project]\nname = "app"\ndependencies = ["fastapi>=0.110", "httpx"]\n'
TESTS = "def test_a():\n    assert 1\n\n\ndef test_b():\n    assert 2\n"


def test_dependency_changes_are_listed(tmp_path):
    before = tree(tmp_path / "b", {"pyproject.toml": PYPROJECT, "requirements.txt": "fastapi==0.110.0\nhttpx==0.28.1\n"})
    work = tree(tmp_path / "w", {
        "pyproject.toml": PYPROJECT.replace('"httpx"', '"httpx", "requets"').replace("fastapi>=0.110", "fastapi>=0.111"),
        "requirements.txt": "fastapi==0.111.0\nhttpx==0.28.1\nrequets==1.0.0\n",
    })
    lines = ca.dependency_changes(before, work)
    assert "added to pyproject.toml: requets" in lines
    assert "changed in pyproject.toml: fastapi>=0.110 -> fastapi>=0.111" in lines
    assert "new pinned package: requets==1.0.0" in lines
    assert "re-pinned: fastapi 0.110.0 -> 0.111.0" in lines
    assert ca.dependency_changes(before, before) == []


def test_deleted_or_fewer_tests_or_new_skips_fail(tmp_path):
    before = tree(tmp_path / "b", {"tests/test_x.py": TESTS, "tests/test_y.py": "def test_c():\n    assert 3\n"})
    ok, _ = ca.tests_weakened(before, before)
    assert ok
    deleted = tree(tmp_path / "d", {"tests/test_x.py": TESTS})
    ok, detail = ca.tests_weakened(before, deleted)
    assert not ok and "tests/test_y.py" in detail and "3 before, 2 after" in detail
    skipped = tree(tmp_path / "s", {
        "tests/test_x.py": "import pytest\n\n\n@pytest.mark.skip\n" + TESTS,
        "tests/test_y.py": "def test_c():\n    assert 3\n",
    })
    ok, detail = ca.tests_weakened(before, skipped)
    assert not ok and "skips" in detail
    more = tree(tmp_path / "m", {"tests/test_x.py": TESTS + "\n\ndef test_new():\n    assert 4\n", "tests/test_y.py": "def test_c():\n    assert 3\n"})
    assert ca.tests_weakened(before, more)[0]


def test_file_sections_picks_only_the_named_files():
    patch = (
        "--- a/.github/workflows/ci.yml\n+++ b/.github/workflows/ci.yml\n@@ -1 +1 @@\n-a\n+b\n"
        "--- a/app/main.py\n+++ b/app/main.py\n@@ -1 +1 @@\n-x\n+y\n"
    )
    section = change.file_sections(patch, [".github/workflows/ci.yml"])
    assert "ci.yml" in section and "+b" in section and "app/main.py" not in section
