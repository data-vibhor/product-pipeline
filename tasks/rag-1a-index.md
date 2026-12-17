Add the first part of a local code retrieval package: chunker, embedder and index. Part 1 of 3 (1a). Create only the files named here. Do not change any existing file. No new dependencies (httpx, sqlite3 and the standard library only). Code must pass `ruff check .` (sorted imports, no unused imports or variables, no dead code such as `if False`).

Create pipeline/rag/__init__.py (empty), pipeline/rag/chunker.py, pipeline/rag/embed.py, pipeline/rag/index.py, tests/test_rag_index.py.

chunker.py
- @dataclass Chunk: file (path relative to repo, str), start, end (1-based inclusive lines), name, kind ("code", "test" for files under tests/ or named test_*, "doc" for markdown), text, id (int, default 0).
- chunk_file(rel: str, text: str) -> list[Chunk] and chunk_repo(repo: Path) -> list[Chunk].
- chunk_repo skips .git, node_modules, .venv, venv, __pycache__, dist, build, runs, files over 200 KB and binary files.
- Python: one chunk per function, async function, method and class (ast module); module-level code outside them is one residue chunk; if ast fails, use line windows.
- JavaScript (.js): one chunk per function, class and method found by regex plus brace matching; if none found, line windows.
- Markdown: one chunk per heading section.
- Other text files (html, css, toml, yaml, json): line windows of 60 lines, 10 lines overlap.

embed.py
- Embedder = Callable[[list[str]], list[list[float]]]. class EmbedError(Exception).
- ollama_embedder(model=None, host="http://localhost:11434", timeout=120.0) -> Embedder. POST {host}/api/embed with {"model", "input": texts} using httpx, model default from env PIPELINE_EMBED_MODEL else "nomic-embed-text". Send in batches of 32. Wrap each call in pipeline.usage.tracked("ollama", model) in the same way OllamaClient in pipeline/llm.py does. Any httpx error or bad response raises EmbedError with one short message.

index.py
- index_path(repo: Path) -> Path: ~/.cache/pipeline-rag/<sha256 of the absolute repo path, first 16 hex chars>/index.db. Never write inside the repo.
- split_identifiers(text: str) -> str: returns the text plus its snake_case and camelCase words split out and lowercased, so "get_due_soon_status" is also searchable as "due soon status".
- class Index(db_path): SQLite with tables chunks(id, file, start, end, name, kind, text, file_hash), an FTS5 table over split_identifiers(text), and vectors(chunk_id, blob float32). Methods: all_chunks() -> list[Chunk], chunk(id) -> Chunk, bm25(query, limit, include_tests=True) -> list[tuple[int, float]] best first, vectors() -> dict[int, list[float]], has_vectors() -> bool, close().
- build_index(repo, embedder: Embedder | None = None, db_path: Path | None = None) -> Index. Incremental: store a hash per file; re-chunk and re-embed only changed files; delete chunks of files that no longer exist. If embedder is None, or raises EmbedError, index without vectors (bm25 still works) and keep going.

tests/test_rag_index.py (no network, fake embedder)
- Python function, method and class get exact line ranges; JS function; markdown sections; ast failure fallback.
- split_identifiers; bm25 finds get_due_soon_status from "due soon status".
- Incremental: unchanged files are not re-embedded (count fake calls); a changed file and a deleted file are handled.
- Embedder raising EmbedError: index still built, has_vectors() False, bm25 works.
