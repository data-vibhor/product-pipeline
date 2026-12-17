Make a model review failure non-fatal in pipeline/change.py.

Problem: in run_change, the review step only catches usage.BudgetExceeded. Any other error from review_diff (a Groq error, a missing key, invalid reviewer output raising ValueError) escapes. The run then dies before change.patch, report.md and result.json are written, even when the build and gates succeeded.

Wanted:
- In the review step, also catch Exception from review_diff. Set result.review_verdict = "skipped" and store the error text in a new ChangeResult field review_error: str = "" (cut to 300 characters). Do not catch BaseException. Keep the existing BudgetExceeded handling unchanged.
- A skipped review is never a pass. result.ready still depends only on the gates (as now), but the report must say no second-model review happened.
- render_report: when review_error is not empty, the Review section shows "Verdict: skipped" and a line "Review skipped: <review_error>".
- result.json gets a "review_error" key (empty string when none).
- When --no-review is used, behaviour is unchanged (verdict "skipped", review_error stays empty).

Tests in tests/test_change.py (use the existing fakes and patterns):
1. review_diff raises RuntimeError("boom"): the run still returns, patch, report and result.json exist, review_verdict is "skipped", review_error contains "boom", the report contains "Review skipped: boom".
2. review_diff raises ValueError (invalid output): same expectations.
3. A normal review still works and review_error is empty.
4. Gates failing plus review skipped: ready is False.

Do not change any other behaviour. Keep ruff clean.
