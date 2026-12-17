Fix a crash on the Today screen.

Problem: in static/screens/today.js, the function showError() ends with
document.getElementById('today-count').textContent = 'Error';
If the user has already left the Today screen (or the screen was re-rendered) when a request fails, that element does not exist and the line throws a TypeError. The CI browser crawl caught this once.

Wanted: showError() must never throw when the Today screen is no longer on the page. Look up each element first and skip it if missing. Check the other places in today.js that touch elements after an await for the same mistake and fix those too, but change nothing else.

Test: add a test in tests/ that fails before the fix. The tests are Python, so use the existing style in the repo to check the JS source (for example a regression test that asserts showError does not call getElementById(...).textContent directly without a null check), or use whatever frontend test method already exists in tests/. Do not add new tooling.
