import argparse
import json
import sys
import tempfile
from pathlib import Path

from bakeoff.fixbench import find_oracles, render_report, run_bench
from bakeoff.harness import run_candidate, score_suite
from pipeline import usage


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bakeoff")
    sub = parser.add_subparsers(dest="cmd", required=True)
    score = sub.add_parser("score", help="score the tests already in an app folder")
    score.add_argument("app_dir", type=Path)
    score.add_argument("--python", required=True, help="python of a venv with the app deps")
    run = sub.add_parser("run", help="have a model write tests, then score them")
    run.add_argument("model", help="for example opencode/glm-5.3-flash-free")
    run.add_argument("app_dir", type=Path, help="app folder that has a PRD.md")
    run.add_argument("--python", required=True)
    run.add_argument("--out", type=Path, default=Path("bakeoff-results"))
    orc = sub.add_parser("oracles", help="list which seeded bugs the app's own tests catch")
    orc.add_argument("app_dir", type=Path)
    orc.add_argument("--python", required=True)
    fx = sub.add_parser("fix", help="give a model bug reports and score its fixes")
    fx.add_argument("model", help="for example opencode/nemotron-3-ultra-free")
    fx.add_argument("app_dir", type=Path)
    fx.add_argument("--python", required=True)
    fx.add_argument("--bugs", help="comma list such as M01,M05 (default: all)")
    fx.add_argument("--repeats", type=int, default=1)
    fx.add_argument("--max-calls", type=int, help="stop this model after N model calls")
    fx.add_argument("--out", type=Path, default=Path("bakeoff-results/fix"))
    rv = sub.add_parser("review", help="score reviewers on planted flaws and clean diffs (red vs blue)")
    rv.add_argument("--llm", default="muse,groq", help="comma list of reviewers: muse, groq, ollama")
    rv.add_argument("--app", type=Path, default=Path("bakeoff/sample_app"))
    rv.add_argument("--repeats", type=int, default=1)
    rv.add_argument("--cases", help="comma list of case ids (default: all)")
    rv.add_argument("--out", type=Path, default=Path("bakeoff-results/review"))
    rep = sub.add_parser("report", help="build the results tables from finished runs")
    rep.add_argument("out", type=Path, nargs="?", default=Path("bakeoff-results/fix"))
    args = parser.parse_args(argv)
    if args.cmd == "oracles":
        with tempfile.TemporaryDirectory() as tmp:
            found = find_oracles(args.app_dir, args.python, Path(tmp))
        for bug, tests in found.items():
            print(f"{bug}: {len(tests)} tests catch it" if tests else f"{bug}: no oracle")
        return 0
    if args.cmd == "fix":
        bugs = args.bugs.split(",") if args.bugs else None
        results = run_bench(
            args.model, args.app_dir, args.python, args.out, bugs, args.repeats,
            usage.Limits(max_calls=args.max_calls), progress=print,
        )
        (args.out / "report.md").write_text(render_report(args.out))
        print(f"Report: {args.out / 'report.md'}")
        return 0 if results else 1
    if args.cmd == "review":
        from bakeoff import review_eval
        from pipeline.llm import OpenCodeClient, get_client

        # "muse" is scored on its own here, without the Groq fallback that `change` uses,
        # so a Muse outage cannot hide behind Groq's answers.
        clients = {n: OpenCodeClient() if n == "muse" else get_client(n) for n in args.llm.split(",")}
        cases = args.cases.split(",") if args.cases else None
        results = review_eval.run_eval(args.app, clients, args.repeats, cases, progress=print)
        out = review_eval.write_results(results, args.out)
        print(review_eval.render_report(results))
        print(f"Report: {out / 'report.md'}")
        return 0
    if args.cmd == "report":
        (args.out / "report.md").write_text(render_report(args.out))
        print((args.out / "report.md").read_text())
        return 0
    if args.cmd == "score":
        with tempfile.TemporaryDirectory() as tmp:
            result = score_suite(args.app_dir, args.python, Path(tmp))
        for name, status in result.results:
            print(f"{status:9} {name}")
        print(result.summary())
        return 0 if result.clean_passed else 1
    outcome = run_candidate(args.model, args.app_dir, args.python, args.out)
    print(json.dumps({k: v for k, v in outcome.items() if k != "results"}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
