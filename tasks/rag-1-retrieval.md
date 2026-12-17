Add a local code retrieval package (RAG, step 1 of 3) to this pipeline project, and a recall scorer that measures it. Do not wire it into any prompt yet. Do not change build.py, change.py, builders.py or bakeoff/fixbench.py.

Why: later steps will give the builder model the most relevant code chunks of the target repo. This step builds the index and search, and proves with a number (recall@k) that search finds the buggy code, before any model is involved.

Package: pipeline/rag/ with chunker.py, embed.py, index.py, search.py, recall.py. No new dependencies (httpx, sqlite3 and the standard library only). Everything runs at zero cost.

Chunker (chunker.py)
- Input: a repo folder. Walk it, skipping .git, node_modules, .venv, venv, __pycache__, dist, build, runs, files over 200 KB and binary files.
- Python files: one chunk per function, async function, class method and class (use the ast module); module-level code outside them becomes one residue chunk. If ast fails to parse, fall back to line windows.
- JavaScript files: one chunk per function, class and method found by regex plus brace matching; if that finds nothing, fall back to line windows.
- Markdown: one chunk per heading section.
- Other text files (html, css, toml, yaml, json): line windows of 60 lines with 10 lines of overlap.
- Each chunk records: file (path relative to the repo), start line, end line (1-based, inclusive), name, kind ("code", "test" for files under tests/ or named test_*, "doc"), and text.

Embeddings (embed.py)
- Ollama /api/embed through httpx, model from env PIPELINE_EMBED_MODEL, default nomic-embed-text, host http://localhost:11434. Follow the style of OllamaClient in pipeline/llm.py, and record each call through pipeline.usage with stage "embed" and cost zero.
- The embedder is a plain callable list[str] -> list[list[float]] passed into the index, so tests use a fake one. No test may touch the network.

Index (index.py)
- One SQLite file per repo, stored outside the repo in ~/.cache/pipeline-rag/<hash of the absolute repo path>/index.db. Never write inside the target repo.
- Tables: chunks (id, file, start, end, name, kind, text, file_hash) with an FTS5 virtual table over the text, and vectors (chunk id, float32 blob).
- Before indexing text for keyword search, split snake_case and camelCase identifiers into words and keep the original too, so a query "due soon status" matches get_due_soon_status.
- Incremental: store a hash per file; re-chunk and re-embed only files whose hash changed; delete chunks of files that no longer exist.

Search (search.py)
- search(index, query, k, mode) with mode "bm25", "vector" or "hybrid" (default hybrid).
- hybrid = reciprocal rank fusion (constant 60) of the bm25 ranking and the vector ranking, each taken to depth 50.
- Vector similarity is cosine, computed in pure Python over the stored vectors (a few thousand chunks is fine).
- Returns a list of hits: chunk fields plus score. Optional filter to exclude kind "test".

Recall scorer (recall.py)
- Input: a repo folder and a JSON file of cases: [{"id": "T01", "query": "<user style bug report>", "file": "app/x.py", "start": 10, "end": 14}]. A case is a hit at rank r if the r-th result is in the same file and its line range overlaps start..end.
- For each mode (bm25, vector, hybrid) report recall@1, @3, @5, @10, and mean reciprocal rank, over all cases, and list each case with the rank of its first hit (or "miss").
- Search excludes kind "test" chunks while scoring.
- Output a markdown table to stdout and write recall.json next to the case file.

CLI (add to pipeline/__main__.py as a "rag" subcommand group)
- pipeline rag index <repo>
- pipeline rag search <repo> "<query>" [-k 5] [--mode hybrid]
- pipeline rag recall <repo> <cases.json> [-k 10]
- If Ollama or the embedding model is not reachable, bm25 must still work and the command must print one clear line saying vectors are unavailable, not a traceback.

Tests (tests/test_rag.py)
- Chunker: Python functions, methods and classes get exact line ranges; JS functions; markdown sections; fallbacks.
- Identifier splitting and bm25 finding get_due_soon_status from "due soon status".
- Incremental indexing: unchanged files are not re-embedded (count fake embedder calls), changed and deleted files are handled.
- Hybrid fusion order on a small hand-made example with the fake embedder.
- Recall scorer on a tiny fixture repo with known answers, including a miss.
- Unreachable embedder: bm25 still returns results.

Also: document the rag commands in README.md in a short "Code retrieval" section, and add a line to docs/RULES.md under the existing sections stating that the index lives outside the target repo.
