import json
from pathlib import Path

from pipeline import change, secscan


def patch_adding(file, *lines):
    body = "".join(f"+{line}\n" for line in lines)
    return f"--- a/{file}\n+++ b/{file}\n@@ -1,0 +1,{len(lines)} @@\n{body}"


FAKE = {
    "OpenAI key": 'OPENAI = "sk-' + "a1B2c3D4" * 5 + '"',
    "Groq key": 'key = "gsk_' + "Ab12Cd34" * 4 + '"',
    "Anthropic key": 'k = "sk-ant-' + "api03-" + "x" * 30 + '"',
    "AWS access key": "AWS_KEY = AKIA" + "ABCDEFGHIJKLMNOP",
    "GitHub token": "token = ghp_" + "a" * 36,
    "private key": "-----BEGIN RSA PRIVATE KEY-----",
    "database URL with a password": 'DB = "postgresql://app:Sup3rS3cret@db.neon.tech/neondb"',
    "hard-coded password or secret": 'SECRET_KEY = "f8a9c2e1b7d64a3f9e0c"',
}


def test_known_secret_formats_are_caught_without_printing_them():
    for kind, line in FAKE.items():
        found = secscan.secret_findings(patch_adding("app/config.py", line))
        assert found and kind in found[0], (kind, found)
        assert line.split("=")[-1].strip(' "') not in found[0]


def test_ordinary_lines_are_not_flagged():
    harmless = [
        'SECRET_KEY = os.environ["SECRET_KEY"]',
        'os.environ["SECRET_KEY"] = "test-secret-key-for-testing-min-32-chars"',
        'password = "changeme"',
        'api_key = "your-api-key-here"',
        'url = "postgresql://localhost/app"',
        'token = request.cookies.get("session_token")',
        "# gsk_ is the Groq key prefix",
    ]
    assert secscan.secret_findings(patch_adding("app/x.py", *harmless)) == []


def test_removed_lines_do_not_count():
    patch = "--- a/x.py\n+++ b/x.py\n@@ -1 +0,0 @@\n-key = \"gsk_" + "Ab12Cd34" * 4 + "\"\n"
    assert secscan.secret_findings(patch) == []


def write(root: Path, name: str, text: str):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_new_bandit_finding_fails_and_an_old_one_does_not(tmp_path):
    before, work = tmp_path / "before", tmp_path / "work"
    old = "import subprocess\n\n\ndef run(cmd):\n    return subprocess.call(cmd, shell=True)\n"
    write(before, "app/a.py", old)
    write(work, "app/a.py", old)  # same old finding: not new
    write(before, "app/b.py", "x = 1\n")
    write(work, "app/b.py", "import subprocess\n\n\ndef go(c):\n    return subprocess.Popen(c, shell=True)\n")
    found, err = secscan.bandit_findings(before, work, ["app/a.py", "app/b.py"], change.subprocess_runner)
    assert err == ""
    assert len(found) == 1 and found[0].startswith("app/b.py: B602")


def test_bandit_that_cannot_run_fails_closed(tmp_path):
    before, work = tmp_path / "before", tmp_path / "work"
    write(before, "a.py", "x = 1\n")
    write(work, "a.py", "x = 2\n")
    ok, detail = secscan.scan("", before, work, ["a.py"], lambda cmd, cwd, t: (127, "No module named bandit"))
    assert not ok and "bandit did not run" in detail


def test_clean_change_passes(tmp_path):
    before, work = tmp_path / "before", tmp_path / "work"
    write(before, "a.py", "x = 1\n")
    write(work, "a.py", "x = 2\n")
    report = json.dumps({"results": []})
    ok, detail = secscan.scan(patch_adding("a.py", "x = 2"), before, work, ["a.py"], lambda c, w, t: (0, report))
    assert ok and detail == ""


def test_test_logins_are_allowed_in_tests_but_real_keys_are_not():
    login = 'resp = await client.post("/login", data={"password": "CorrectHorse123!"})'
    assert secscan.secret_findings(patch_adding("tests/test_auth.py", login)) == []
    assert secscan.secret_findings(patch_adding("app/auth.py", 'password = "CorrectHorse123!"'))
    key = 'key = "gsk_' + "Ab12Cd34" * 4 + '"'
    assert secscan.secret_findings(patch_adding("tests/test_auth.py", key))
