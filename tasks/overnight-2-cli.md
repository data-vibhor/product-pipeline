Wire the overnight queue into the CLI. Edit pipeline/__main__.py and add tests/test_overnight_cli.py. pipeline/overnight.py already exists (run_queue, pending_tasks, filter_builders). Do not change it.

New subcommand: queue-run [--folder queue] [--builders LIST] [--llm ollama|groq, default groq] [--no-review] [--max-wait-hours FLOAT, default 8].

Behaviour:
1. Builders list: from --builders (comma list), else pipeline.builders.chain_from().
2. Preflight: run subprocess ["opencode", "models"] (capture output, timeout 60). If it fails or opencode is missing, skip the filter and print "preflight skipped: <reason>". Otherwise listed = the set of output lines stripped. Call filter_builders(builders, listed). Print each dropped model as "dropped: <model> (<why>)". If no builders remain, print "No builder is available" and exit 2.
3. Print how many tasks are pending. If none, print "Queue is empty" and exit 0.
4. llm = None if --no-review, else try get_client(args.llm); if that raises, print "review off: <error>" and use None.
5. runner = a function (staging, request, builders) that calls pipeline.change.run_change(staging, request, llm=llm, builders=builders, limits=Limits()) (import Limits from pipeline.usage).
6. report_dir = Path("runs") / ("queue-" + time.strftime("%Y%m%d-%H%M%S")). Call run_queue(Path("."), folder, runner, builders, max_wait_hours*3600, report_dir).
7. Print one line per item: "<task>: <status>". Print the path of queue-report.md. Exit 0 if every item is done, else exit 1.

Tests: monkeypatch pipeline.__main__.run_queue, subprocess.run (for opencode models) and sys.argv; monkeypatch.chdir(tmp_path). Cases: empty queue exits 0 and says so; a dropped builder is printed and the rest are passed on; all builders dropped exits 2; preflight failure (FileNotFoundError) prints "preflight skipped" and continues with the original builders; a report with a failed item exits 1; --no-review passes llm=None to the runner. Keep ruff clean.
