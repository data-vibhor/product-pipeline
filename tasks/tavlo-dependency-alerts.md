Update three pinned dependencies to clear GitHub's Dependabot security alerts.

Target versions (the first versions without the known vulnerabilities):
- pypdf 6.21.4 (currently 6.21.2; 14 high alerts)
- dnspython 2.9.2 (currently 2.9.0; 2 high alerts)
- opentelemetry-api 1.45.2 (currently 1.45.1; 2 medium alerts)

Both requirements.txt and requirements-dev.txt carry these pins. They are generated files, so do not edit them by hand. Regenerate each one with the command in its first line, upgrading only these three packages:

    uv pip compile pyproject.toml --universal --python-version 3.12 -o requirements.txt --no-header --upgrade-package pypdf==6.21.4 --upgrade-package dnspython==2.9.2 --upgrade-package opentelemetry-api==1.45.2
    uv pip compile pyproject.toml --universal --python-version 3.12 --extra dev -o requirements-dev.txt --no-header --upgrade-package pypdf==6.21.4 --upgrade-package dnspython==2.9.2 --upgrade-package opentelemetry-api==1.45.2

Then check:
- grep shows pypdf==6.21.4, dnspython==2.9.2 and opentelemetry-api==1.45.2 in both files.
- No other pinned version changed, apart from a dependency those three packages now require. If anything else moved, say which and why in your notes.
- pyproject.toml is unchanged.

This is a dependency update with no change in behaviour, so no new test is needed: the existing test suite is the check that nothing broke. Do not change any app code.
