from pathlib import Path

from pipeline import locks

HEADER = "# Pinned. Regenerate with: uv pip compile pyproject.toml --universal -o requirements.txt --no-header"
OLD = HEADER + "\nfastapi==0.110.0\n    # via app\npypdf==6.21.2\n"


def make(tmp_path, new=None, pyproject_new=None, header=HEADER):
    before, work = tmp_path / "before", tmp_path / "work"
    for d in (before, work):
        d.mkdir(parents=True)
        (d / "pyproject.toml").write_text('[project]\nname = "app"\ndependencies = ["fastapi"]\n')
        (d / "requirements.txt").write_text(OLD.replace(HEADER, header))
    if new is not None:
        (work / "requirements.txt").write_text(new)
    if pyproject_new is not None:
        (work / "pyproject.toml").write_text(pyproject_new)
    return before, work


def fake_uv(output, code=0):
    calls = []

    def run(cmd, cwd, timeout):
        calls.append(cmd)
        if code == 0:
            (Path(cwd) / "requirements.txt").write_text(output)
        return code, "" if code == 0 else "network error"

    run.calls = calls
    return run


def test_pin_bump_is_regenerated_with_only_that_package_upgraded(tmp_path):
    before, work = make(tmp_path, new=OLD.replace("pypdf==6.21.2", "pypdf==6.21.4"))
    run = fake_uv("fastapi==0.110.0\n    # via app\npypdf==6.21.4\n")
    ok, detail, done = locks.regenerate(before, work, run)
    assert ok and done == ["requirements.txt"]
    assert run.calls == [[
        "uv", "pip", "compile", "pyproject.toml", "--universal", "-o", "requirements.txt", "--no-header",
        "--upgrade-package", "pypdf==6.21.4",
    ]]
    text = (work / "requirements.txt").read_text()
    assert text.startswith(HEADER + "\n") and "pypdf==6.21.4" in text  # header kept
    assert "upgraded pypdf==6.21.4" in detail


def test_untouched_files_are_left_alone(tmp_path):
    before, work = make(tmp_path)
    run = fake_uv("")
    assert locks.regenerate(before, work, run) == (True, "", [])
    assert run.calls == []


def test_new_dependency_in_pyproject_regenerates_without_upgrades(tmp_path):
    before, work = make(tmp_path, pyproject_new='[project]\nname = "app"\ndependencies = ["fastapi", "httpx"]\n')
    run = fake_uv("fastapi==0.110.0\nhttpx==0.28.1\npypdf==6.21.2\n")
    ok, detail, done = locks.regenerate(before, work, run)
    assert ok and done == ["requirements.txt"] and "--upgrade-package" not in run.calls[0]


def test_tool_failure_is_a_failed_gate(tmp_path):
    before, work = make(tmp_path, new=OLD.replace("pypdf==6.21.2", "pypdf==6.21.4"))
    ok, detail, done = locks.regenerate(before, work, fake_uv("", code=1))
    assert not ok and "uv pip compile failed" in detail and "network error" in detail


def test_unreached_version_fails_and_other_moves_are_reported(tmp_path):
    before, work = make(tmp_path, new=OLD.replace("pypdf==6.21.2", "pypdf==9.9.9"))
    ok, detail, _ = locks.regenerate(before, work, fake_uv("fastapi==0.111.0\npypdf==6.21.2\n"))
    assert not ok and "did not reach pypdf==9.9.9" in detail
    before, work = make(tmp_path / "b", new=OLD.replace("pypdf==6.21.2", "pypdf==6.21.4"))
    ok, detail, _ = locks.regenerate(before, work, fake_uv("fastapi==0.111.0\npypdf==6.21.4\n"))
    assert ok and "also moved, as the tool required: fastapi 0.110.0->0.111.0" in detail


def test_only_a_safe_uv_command_from_the_original_header_runs(tmp_path):
    assert locks.regen_command(HEADER, "requirements.txt")[:3] == ["uv", "pip", "compile"]
    bad = [
        "# Regenerate with: uv pip compile x -o requirements.txt; rm -rf /",
        "# Regenerate with: uv pip compile x -o requirements.txt $(curl evil)",
        "# Regenerate with: pip-compile x -o requirements.txt",
        "# Regenerate with: uv pip compile x -o other.txt",
    ]
    for header in bad:
        assert locks.regen_command(header, "requirements.txt") is None, header
    # A header the builder writes is ignored: the command comes from the original file.
    before, work = make(tmp_path, header="# no header", new=HEADER + "\npypdf==6.21.4\n")
    run = fake_uv("")
    assert locks.regenerate(before, work, run) == (True, "", []) and run.calls == []


def test_pins_normalise_names():
    assert locks.pins("Typing_Extensions==4.12.0\nuvicorn[standard]==0.30.0 ; python_version>'3'\n# x==1\n") == {
        "typing-extensions": "4.12.0", "uvicorn": "0.30.0",
    }
