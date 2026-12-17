from pathlib import Path

from pipeline.rulecheck import check_app


def write(root: Path, files: dict) -> Path:
    for name, body in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    return root


GOOD = {
    "requirements.txt": "fastapi==0.115.0\n",
    "requirements-dev.txt": "pytest==8.0.0\n",
    "NOTES.md": "none\n",
    "app/main.py": '@app.get("/health")\ndef health():\n    return {}\n@app.delete("/x")\ndef d():\n    pass\n',
    "app/models.py": "owner_id = 1\ndeleted_at = None\nIndex(unique=True, postgresql_where=1)\n",
    "app/utils.py": "MAX_AMOUNT = 5\namount = 1\ndef normalize_phone(p):\n    return p\n",
    "tests/test_a.py": "def test_other_user_gets_404():\n    pass\n",
}


def rules(root):
    return {(f.rule, f.severity) for f in check_app(root)}


def test_a_good_app_has_no_errors(tmp_path):
    findings = check_app(write(tmp_path, GOOD))
    assert [f for f in findings if f.severity == "error"] == []


def test_unpinned_missing_and_hard_delete(tmp_path):
    files = {**GOOD, "requirements.txt": "fastapi>=0.1\n", "app/models.py": "owner_id = 1\n"}
    r = rules(write(tmp_path, files))
    assert ("HR-01", "error") in r and ("HR-03", "error") in r


def test_unique_key_needs_partial_index(tmp_path):
    r = rules(write(tmp_path, {**GOOD, "app/models.py": "owner_id = 1\ndeleted_at = None\nUniqueConstraint('a')\n"}))
    assert ("HR-04", "error") in r


def test_no_second_user_test(tmp_path):
    r = rules(write(tmp_path, {**GOOD, "tests/test_a.py": "def test_x():\n    pass\n"}))
    assert ("HR-05", "error") in r


def test_personal_data_in_logs(tmp_path):
    body = GOOD["app/main.py"] + "\ndef f(customer_phone):\n    logger.info(f'sent to {customer_phone}')\n"
    r = rules(write(tmp_path, {**GOOD, "app/main.py": body}))
    assert ("HR-06", "error") in r


def test_swallowed_exceptions(tmp_path):
    body = GOOD["app/main.py"] + (
        "\ntry:\n    x = 1\nexcept Exception:\n    pass\n"
        "try:\n    x = 1\nexcept ValueError:\n    pass\n"
        "try:\n    x = 1\nexcept Exception:  # rulecheck: ok cleanup is best effort\n    pass\n"
    )
    found = [f for f in check_app(write(tmp_path, {**GOOD, "app/main.py": body})) if f.rule == "HR-07"]
    assert sorted(f.severity for f in found) == ["error", "warn"]


def test_secret_amount_health_and_phone(tmp_path):
    files = {**GOOD, "app/config.py": 'API_KEY = "abcdefghijklmnop1234"\n',
             "app/main.py": "x = 1\n", "app/utils.py": "amount = 1\nphone = 2\n"}
    r = rules(write(tmp_path, files))
    assert ("HR-08", "error") in r and ("HR-09", "error") in r and ("HR-13", "error") in r and ("HR-10", "warn") in r


def test_em_dash_and_naive_time_warn(tmp_path):
    files = {**GOOD, "static/a.js": "x = 'a — b'\n", "app/t.py": "import datetime\ndatetime.now()\n"}
    r = rules(write(tmp_path, files))
    assert ("HR-14", "warn") in r and ("HR-12", "warn") in r


def test_rule_errors_become_review_issues(tmp_path):
    import json

    from pipeline import state as st
    from pipeline.autopilot import blocking_numbers, merge_rule_issues

    run = st.new_run("idea", tmp_path)
    base = st.run_dir(run.run_id, tmp_path)
    write(base / "build", {"app/main.py": "x = 1\n"})
    (base / "review.json").write_text(json.dumps({"issues": []}))
    added = merge_rule_issues(run.run_id, tmp_path)
    assert added >= 1
    assert len(blocking_numbers(run.run_id, tmp_path)) == added


def test_unpinned_pyproject_dependency_is_an_error(tmp_path):
    files = {
        **GOOD,
        "pyproject.toml": '[project]\nname = "x"\nversion = "1"\ndependencies = ["fastapi", "segno>=1.0"]\n',
    }
    findings = [f for f in check_app(write(tmp_path, files)) if f.rule == "HR-16"]
    assert findings and findings[0].severity == "error" and "segno" in str(findings[0])


def test_pinned_pyproject_dependencies_pass(tmp_path):
    files = {
        **GOOD,
        "pyproject.toml": '[project]\nname = "x"\nversion = "1"\ndependencies = ["fastapi>=0.1"]\n',
        "requirements-dev.txt": "-r requirements.txt\npytest==8.0.0\n",
    }
    assert not [f for f in check_app(write(tmp_path, files)) if f.rule == "HR-16"]
