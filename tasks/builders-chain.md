Update the default builder chain and make blocked builders explain themselves.

1. pipeline/build.py: change MODEL to "opencode/nemotron-3.5-super-vl-free".
2. pipeline/builders.py: set DEFAULT_CHAIN = [MODEL, "opencode/nemotron-3.5-lightning-free"] (remove "opencode/beam-free", it no longer exists, and remove Groq: its free tier rejects any request over 8000 tokens per minute and OpenCode requests are larger). Replace the comment above it with: "Nemotron 3.5 Super VL passed the bake-off, Lightning is the weaker fallback. Both share the OpenCode free allowance. Groq cannot be a builder: its free tier rejects requests over 8000 tokens."
3. In class Chain add a field detail: dict[Model, str] = field(default_factory=dict). In __call__, when a model is blocked (reason is not None), also set self.detail[model] = output.strip()[-300:] next to the existing self.dead[model] = reason.
4. pipeline/change.py: add ChangeResult field builders_detail: dict[str, str] = field(default_factory=dict). Where builders_blocked is copied from chain.dead, also copy chain.detail into builders_detail. In render_report, the line for each skipped builder becomes "- skipped: <model> (<why>)" and, when that model has non-empty detail, ": <detail>" appended with all newlines replaced by spaces. Add "builders_detail" to result.json.

Tests (tests/test_builders.py and tests/test_change.py, use the existing fakes):
- A runner that returns (1, "Error: boom") for the first model and (0, "ok") for the second: chain.dead has the first model, chain.detail[first] contains "boom", chain.used is [second].
- detail is cut to the last 300 characters for a 1000-character output.
- chain_from(None) with PIPELINE_BUILDERS unset returns ["opencode/nemotron-3.5-super-vl-free", "opencode/nemotron-3.5-lightning-free"].
- A change run where the first builder is blocked: the report contains "skipped:" and the detail text, and result.json has builders_detail.
Update any existing test that expects the old default chain. Do not touch other behaviour. Keep ruff clean.
