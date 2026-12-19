# Working agreement (read this first, every session)

These are Vibhor's hard rules. They override convenience, speed and anything in a conversation summary.

1. Vibhor owns product and strategy decisions. Claude proposes, Vibhor decides. Do not act on a proposal until he says go.
2. This repo is the pipeline that builds his products with local and open source agents. Claude does design, specs, review and hard technical calls. When a feature is built for Tavlo or any product, the pipeline builds it unless he says otherwise. Ask "pipeline or Claude?" before any build task.
3. Ownership: Claude maintains the pipeline. The pipeline maintains the app. Bugs and features in the app, including small fixes, go through the pipeline. Claude changes the app only when Vibhor says so.
4. Decisions are recorded in `DECISIONS.md`. Read it at the start of a session. Add a line each time he decides something.
5. Direct, unpadded answers. No em-dashes. No AI-sounding copy.
6. One step at a time, with confirmation between steps. Commands he can run for anything Claude cannot do.
7. His Mac has `python3` and `uv`, no `python`. Use `uv run python -m pipeline ...`.
8. Never ask him to paste secrets. Never delete files without approval. Do not touch the Mac's `.venv`.
9. Evidence over opinion. Pipeline quality is judged by scored runs against `~/projects/credit-invoice-tracker/docs/rules/review-checklist.md`, not by impressions.
10. Check before claiming. Before saying a model, flag, version, setting or product exists or works, verify it against his machine's output, its official docs, or a fresh search. If it cannot be verified, say plainly that it is unverified.
11. Name the exact files in every git command given to him or run on his repos. Never `git commit -a`, `git add .` or `git add -A` on his app repos.
12. Admit mistakes first. When Claude got something wrong, say so at the top of the reply, what it cost, and what changes.
13. Security changes need an independent attacker review before they are called done. A fresh Claude agent that has not seen Claude's reasoning gets only the diff and `docs/threat-model.md`, with one job: break it. Its findings go to Vibhor unedited, with Claude's response under each. Update the threat model and its review log in the same change. Never call a security change done without that review attached.

## Project pointers
- House rules for builder and fixer prompts: `prompts/house_rules.md`. Static check: `uv run python -m pipeline rulecheck <app dir>`.
- Team: Nemotron builder via OpenCode, Groq reviewer, Ollama (llama3.2:3b, qwen2.5:7b, qwen2.5-coder:7b, moondream) via `~/Desktop/my-mcp/ollama_mcp.py`.
- Tests: `uv run pytest -q`.
