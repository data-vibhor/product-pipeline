from pipeline.context import used_definitions


def make_repo(tmp_path):
    pkg = tmp_path / "app"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "schemas.py").write_text(
        "class Status:\n    status: str\n    days: int | None = None\n\n    def label(self) -> str:\n        return self.status\n"
    )
    (pkg / "services.py").write_text(
        "from app.schemas import Status\n\n\ndef compute(x: int, today: str) -> Status:\n"
        '    """Work it out."""\n    secret = 1\n    return Status()\n'
    )
    return tmp_path


def test_outlines_imports_follows_reexports_and_annotations(tmp_path):
    root = make_repo(tmp_path)
    test = "from app.services import Status, compute\n\ndef test_x():\n    assert compute(1, 'd')\n"
    out = used_definitions(root, {"tests/test_x.py": test})
    assert "def compute(x: int, today: str) -> Status:" in out
    assert '"""Work it out."""' in out and "secret = 1" not in out  # body left out
    assert "class Status:" in out and "days: int | None = None" in out
    assert "def label(self) -> str:" in out and "return self.status" not in out
    assert out.count("class Status:") == 1


def test_changed_file_is_read_in_its_new_version(tmp_path):
    root = make_repo(tmp_path)
    new_services = "def compute(x: int, today: str, extra: bool = False) -> int:\n    return 1\n"
    test = "from app.services import compute\n"
    out = used_definitions(root, {"app/services.py": new_services, "tests/test_x.py": test})
    assert "extra: bool = False" in out


def test_cap_and_bad_input(tmp_path):
    root = make_repo(tmp_path)
    test = "from app.services import compute\nfrom app.missing import nothing\nfrom os import path\n"
    assert used_definitions(root, {"t.py": test}, limit=10) == ""
    assert used_definitions(root, {"t.py": "def broken(:\n"}) == ""
    assert used_definitions(root, {"notes.md": "from app.services import compute"}) == ""


def test_test_changes_get_the_conftest_setup(tmp_path):
    root = make_repo(tmp_path)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "conftest.py").write_text(
        'import os\nimport pytest\n\nos.environ["SECRET_KEY"] = "test-only"\n\n\n'
        '@pytest.fixture\ndef db_session():\n    """A fresh session."""\n    yield object()\n\n\n'
        "def helper():\n    return 1\n"
    )
    out = used_definitions(root, {"tests/test_new.py": "def test_x(db_session):\n    assert db_session\n"})
    assert "tests/conftest.py (loaded by pytest" in out
    assert 'os.environ["SECRET_KEY"] = "test-only"' in out
    assert "def db_session():" in out and "yield object()" not in out
    assert "def helper" not in out  # only fixtures, not plain helpers
    assert "conftest" not in used_definitions(root, {"app/x.py": "x = 1\n"})
