import argparse
import json

from pipeline import state as st
from pipeline.autopilot import RealOps, autopilot
from pipeline.brief import run_brief
from pipeline.build import created_files, run_build
from pipeline.checks import check_brief, check_prd
from pipeline.complete import TASKS, run_complete
from pipeline.deploy import write_kit
from pipeline.driver import Steps, drive, run_all
from pipeline.fix import apply_fix, load_issues, run_fix
from pipeline.gate import blocking_issues
from pipeline.llm import get_client
from pipeline.prd import run_prd
from pipeline.review import run_review
from pipeline.revise import STAGES, run_revise
from pipeline.rulecheck import check_app, summarize
from pipeline.testfix import repair_until_green, restore_previous
from pipeline.testrun import run_tests


def report(issues: list[str]) -> None:
    if issues:
        print("Checks FAILED:")
        for issue in issues:
            print(f"  - {issue}")
    else:
        print("Checks passed")


def real_steps(llm_name: str) -> Steps:
    llm = get_client(llm_name)
    return Steps(
        brief=lambda idea: run_brief(idea, llm),
        prd=lambda run_id: run_prd(run_id, llm),
        revise=lambda run_id, stage, text: run_revise(run_id, stage, text, llm),
        build=run_build,
        review=lambda run_id: run_review(run_id, llm),
        fix=run_fix,
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="pipeline")
    sub = parser.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("brief", help="stage 1: idea to brief")
    b.add_argument("idea")
    b.add_argument("--llm", choices=["ollama", "groq"], default="groq")
    p = sub.add_parser("prd", help="stage 2: approved brief to PRD")
    p.add_argument("run_id")
    p.add_argument("--llm", choices=["ollama", "groq"], default="groq")
    r = sub.add_parser("revise", help="apply your written feedback to a stage output")
    r.add_argument("run_id")
    r.add_argument("stage", choices=sorted(STAGES))
    r.add_argument("feedback")
    r.add_argument("--llm", choices=["ollama", "groq"], default="groq")
    bu = sub.add_parser("build", help="stage 3: approved PRD to code")
    bu.add_argument("run_id")
    rv = sub.add_parser("review", help="stage 4: review the generated code")
    rv.add_argument("run_id")
    rv.add_argument("--llm", choices=["ollama", "groq"], default="groq")
    iss = sub.add_parser("issues", help="list the numbered review issues")
    iss.add_argument("run_id")
    ts = sub.add_parser("test", help="stage 5: run the generated tests in Docker")
    ts.add_argument("run_id")
    tf = sub.add_parser("test-fix", help="run the tests and let the fixer repair failures")
    tf.add_argument("run_id")
    tf.add_argument("--rounds", type=int, default=3, help="maximum fix rounds")
    tf.add_argument("--note", default="", help="extra guidance for the fixer")
    bt = sub.add_parser("browser-test", help="stage 5b: crawl the running app in a headless browser (Docker)")
    bt.add_argument("run_id")
    dk = sub.add_parser("deploy-kit", help="stage 6: write the deploy files into the build")
    dk.add_argument("run_id")
    dk.add_argument("--skip-browser", action="store_true", help="write the kit without a passed browser check")
    fx = sub.add_parser("fix", help="fix chosen review issues with Nemotron")
    fx.add_argument("run_id")
    fx.add_argument("numbers", help="issue numbers, for example 1,2,5-7")
    fx.add_argument("--note", default="", help="extra instruction for the fixer")
    cp = sub.add_parser("complete", help="finish a build that stopped early, one piece at a time")
    cp.add_argument("run_id")
    cp.add_argument("task", choices=list(TASKS))
    ap = sub.add_parser("autopilot", help="run every remaining stage unattended, stop on failure")
    ap.add_argument("run_id")
    ra = sub.add_parser("run-all", help="run every stage, asking for your approvals")
    ra.add_argument("idea", nargs="?", help="a one-sentence product idea")
    ra.add_argument("--resume", metavar="RUN_ID", help="continue an existing run")
    ra.add_argument("--llm", choices=["ollama", "groq"], default="groq")
    rc = sub.add_parser("rulecheck", help="check a generated app against the house rules")
    rc.add_argument("target", help="a run id, or a path to an app folder")
    ch = sub.add_parser("change", help="make one change to an existing app and return a patch")
    ch.add_argument("repo", help="path to the app repo (never modified)")
    ch.add_argument("request", help="the change request, or a file path with --file")
    ch.add_argument("--file", action="store_true", help="read the request from the file given")
    ch.add_argument(
        "--llm",
        choices=["sonnet-groq-muse", "groq-muse", "groq", "muse", "ollama"],
        default="sonnet-groq-muse",
        help=(
            "reviewer: sonnet-groq-muse (Claude Code Sonnet, then Groq gpt-oss-120b, then Muse Ember via OpenCode), "
            "groq-muse (Groq, then Muse), groq, muse or ollama (default: sonnet-groq-muse)"
        ),
    )
    ch.add_argument("--rounds", type=int, default=2, help="build and fix rounds")
    ch.add_argument("--no-review", action="store_true", help="skip the model review of the diff")
    ch.add_argument("--builders", help="builder models in fallback order, comma separated")
    ch.add_argument("--max-calls", type=int, help="stop after this many model calls")
    ch.add_argument("--max-tokens", type=int, help="stop after this many tokens (where reported)")
    ch.add_argument("--allow", default="", help="files or folders/ outside the app files the builder may change, "
                    "comma separated (e.g. pyproject.toml,requirements.txt,requirements-dev.txt)")
    ch.add_argument("--allow-sources", action="store_true",
                    help="also allow changes to where packages come from (indexes, URLs, uv sources)")
    us = sub.add_parser("usage", help="show model calls, tokens, time and cost for a run")
    us.add_argument("target", help="a usage.jsonl file or a run folder")
    ud = sub.add_parser("usage-days", help="model calls per day, across all runs and benchmark folders")
    ud.add_argument("folders", nargs="*", default=["runs", "bakeoff-results"])
    apc = sub.add_parser("apply", help="apply a READY change to your repo and commit it, with git hooks off")
    apc.add_argument("run", help="change run id (runs/<id>) or its folder")
    apc.add_argument("--repo", help="the app repo; must be the one the change ran on")
    apc.add_argument("--push", action="store_true", help="also push, with hooks off")
    apc.add_argument("--message", help="commit message (default: from the request)")
    apc.add_argument("--unreviewed", action="store_true",
                     help="apply a run whose review did not pass (only after reading the whole diff)")
    gt = sub.add_parser("gates", help="run every change gate on a copy of an app, with no builder or model calls")
    gt.add_argument("app")
    dr = sub.add_parser("doctor", help="check tools, model names, keys and the bench venv before a long run")
    dr.add_argument("--live", action="store_true", help="also send one tiny prompt to each model")
    a = sub.add_parser("approve", help="approve a stage output")
    a.add_argument("run_id")
    a.add_argument("stage")
    a.add_argument("--force", action="store_true", help="approve despite failed checks")
    s = sub.add_parser("status", help="show run state")
    s.add_argument("run_id")
    args = parser.parse_args()
    run_id = getattr(args, "run_id", None)
    if run_id and args.cmd not in {"usage", "approve", "status", "issues", "rulecheck"}:
        from pipeline import usage

        usage.install(usage.Recorder(st.run_dir(run_id) / "usage.jsonl"))

    if args.cmd == "brief":
        run = run_brief(args.idea, get_client(args.llm))
        path = st.run_dir(run.run_id) / "brief.md"
        print(f"Run {run.run_id}: brief at {path}")
        report(check_brief(path.read_text()))
    elif args.cmd == "prd":
        run = run_prd(args.run_id, get_client(args.llm))
        path = st.run_dir(run.run_id) / "prd.md"
        print(f"Run {run.run_id}: PRD at {path}")
        report(check_prd(path.read_text()))
    elif args.cmd == "revise":
        run = run_revise(args.run_id, args.stage, args.feedback, get_client(args.llm))
        filename, checker, _ = STAGES[args.stage]
        path = st.run_dir(run.run_id) / filename
        print(f"Revised {args.stage}: {path} (old version kept as {args.stage}.prev.md)")
        report(checker(path.read_text()))
    elif args.cmd == "build":
        run = run_build(args.run_id)
        workspace = st.run_dir(run.run_id) / "build"
        print(f"Build status: {run.stages['build']}")
        print(f"Files created: {len(created_files(workspace))} in {workspace}")
        print(f"Log: {st.run_dir(run.run_id) / 'build.log'}")
        if run.stages["build"] == "failed":
            raise SystemExit(1)
    elif args.cmd == "review":
        run, verdict = run_review(args.run_id, get_client(args.llm))
        data = json.loads((st.run_dir(run.run_id) / "review.json").read_text())
        counts = {
            level: sum(1 for i in data["issues"] if i["severity"] == level)
            for level in ("critical", "major", "minor")
        }
        print(
            f"Verdict: {verdict} (critical {counts['critical']}, "
            f"major {counts['major']}, minor {counts['minor']})"
        )
        for issue in data["issues"][:15]:
            print(f"  [{issue['severity']}] {issue['file']}: {issue['problem']}")
        print(f"Full report: {st.run_dir(run.run_id) / 'review.md'}")
        if verdict == "block":
            raise SystemExit(1)
    elif args.cmd == "rulecheck":
        from pathlib import Path

        folder = Path(args.target)
        if not folder.is_dir():
            folder = st.run_dir(args.target) / "build"
        findings = check_app(folder)
        print(summarize(findings))
        if any(f.severity == "error" for f in findings):
            raise SystemExit(1)
    elif args.cmd == "change":
        from pathlib import Path

        from pipeline.change import run_change
        from pipeline.usage import Limits

        request = Path(args.request).read_text() if args.file else args.request
        try:
            result = run_change(
                Path(args.repo),
                request,
                llm=None if args.no_review else get_client(args.llm),
                rounds=args.rounds,
                builders=[b.strip() for b in args.builders.split(",") if b.strip()] if args.builders else None,
                allow=tuple(a for a in args.allow.split(",") if a.strip()),
                allow_sources=args.allow_sources,
                limits=Limits(max_calls=args.max_calls, max_tokens=args.max_tokens),
            )
        except (ValueError, RuntimeError) as err:
            print(err)
            raise SystemExit(1) from err
        print(f"Change {result.run_id}: {'READY' if result.ready else 'NOT READY'}")
        for gate in result.gates:
            print(f"  {'pass' if gate.ok else 'FAIL'}: {gate.name}")
        print(f"  review: {result.review_verdict}")
        print(f"  builders used: {', '.join(result.builders_used) or 'none'}")
        if result.reviewed_by:
            print(f"  reviewed by: {result.reviewed_by}" + (f" (skipped: {', '.join(result.reviewers_skipped)})" if result.reviewers_skipped else ""))
        for model, why in result.builders_blocked.items():
            print(f"  skipped: {model} ({why})")
        print(f"Report: {result.report_path}")
        print(f"Patch: {result.patch_path}")
        if not result.ready:
            raise SystemExit(1)
    elif args.cmd == "usage":
        from pathlib import Path

        from pipeline import usage

        target = Path(args.target)
        if not target.exists():
            target = st.run_dir(args.target)
        print(usage.render_table(usage.load_calls(target)))
    elif args.cmd == "apply":
        from pathlib import Path

        from pipeline.applychange import apply_change

        raise SystemExit(apply_change(args.run, repo=Path(args.repo) if args.repo else None, push=args.push,
                                      message=args.message, unreviewed=args.unreviewed))
    elif args.cmd == "gates":
        from pathlib import Path

        from pipeline.change import check_app_gates

        gates = check_app_gates(Path(args.app).expanduser().resolve())
        for g in gates:
            print(f"  {'pass' if g.ok else 'FAIL'}: {g.name}")
            if not g.ok and g.detail:
                print("    " + g.detail[-1500:].replace("\n", "\n    "))
        if not all(g.ok for g in gates):
            raise SystemExit(1)
    elif args.cmd == "doctor":
        from pipeline.doctor import render, run_doctor

        checks = run_doctor(live=args.live)
        print(render(checks, args.live))
        if any(c.status == "fail" for c in checks):
            raise SystemExit(1)
    elif args.cmd == "usage-days":
        from pathlib import Path

        from pipeline import usage

        calls: list[dict] = []
        for folder in args.folders:
            for path in sorted(Path(folder).rglob("usage.jsonl")):
                calls += usage.load_calls(path)
        print(usage.render_daily(calls))
    elif args.cmd == "test":
        ok, tail = run_tests(args.run_id)
        print(f"Tests: {'passed' if ok else 'FAILED'}")
        print(tail)
        print(f"Full log: {st.run_dir(args.run_id) / 'test.log'}")
        if not ok:
            raise SystemExit(1)
    elif args.cmd == "test-fix":
        ok = repair_until_green(
            args.run_id,
            run_tests,
            lambda rid, message: apply_fix(rid, message, keep_partial=True),
            max_rounds=args.rounds,
            restore=restore_previous,
            note=args.note,
        )
        print(f"Result: {'tests pass' if ok else 'tests still failing'}")
        print(f"Full log: {st.run_dir(args.run_id) / 'test.log'}")
        if not ok:
            raise SystemExit(1)
    elif args.cmd == "browser-test":
        from pipeline.browsertest import run_browser_check

        ok, tail = run_browser_check(args.run_id)
        print(f"Browser check: {'passed' if ok else 'FAILED'}")
        print(tail)
        print(f"Full log: {st.run_dir(args.run_id) / 'browser.log'}")
        if not ok:
            raise SystemExit(1)
    elif args.cmd == "deploy-kit":
        try:
            written = write_kit(args.run_id, require_browser=not args.skip_browser)
        except ValueError as err:
            print(err)
            raise SystemExit(1) from err
        print("Deploy files written into the build folder:")
        for name in written:
            print(f"  {name}")
    elif args.cmd == "issues":
        for number, issue in enumerate(load_issues(args.run_id), start=1):
            print(f"{number}. [{issue['severity']}] {issue['file']}: {issue['problem']}")
    elif args.cmd == "fix":
        run, ok, work = run_fix(args.run_id, args.numbers, args.note)
        print(f"Fix status: {'done' if ok else 'failed'}")
        print(f"Fix workspace: {work}")
        print(f"Log: {st.run_dir(run.run_id) / 'fix.log'}")
        if ok:
            print("Review is reset. Run the review again on the fixed code.")
        else:
            print("The fix failed. See the log. The build folder was checked for edits.")
            raise SystemExit(1)
    elif args.cmd == "complete":
        _run, ok, _work = run_complete(args.run_id, args.task)
        print(f"Complete {args.task}: {'applied' if ok else 'FAILED'}")
        print(f"Log: {st.run_dir(args.run_id) / 'fix.log'}")
        if not ok:
            raise SystemExit(1)
    elif args.cmd == "autopilot":
        if not autopilot(args.run_id, RealOps(args.run_id)):
            raise SystemExit(1)
    elif args.cmd == "run-all":
        steps = real_steps(args.llm)
        if args.resume:
            run = drive(args.resume, steps, input, print)
        elif args.idea:
            run = run_all(args.idea, steps, input, print)
        else:
            parser.error("give an idea, or use --resume RUN_ID")
        print(f"\nStopped at run {run.run_id}. Stages: {run.stages}")
        print(f"Resume later with: run-all --resume {run.run_id}")
    elif args.cmd == "approve":
        issues = blocking_issues(args.run_id, args.stage)
        if issues and not args.force:
            print("Not approved. Checks failed:")
            for issue in issues:
                print(f"  - {issue}")
            print("Rerun the stage, or approve anyway with --force")
            raise SystemExit(1)
        try:
            run = st.approve(args.run_id, args.stage)
        except ValueError as err:
            print(err)
            raise SystemExit(1) from err
        print(f"Approved {args.stage} for {run.run_id}")
    else:
        print(st.load(args.run_id).model_dump_json(indent=2))


if __name__ == "__main__":
    main()
