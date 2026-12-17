Add search and the recall scorer to the local code retrieval package. Part 2 of 3 (1b). Part 1a already exists: pipeline/rag/chunker.py, embed.py, index.py (Chunk, Embedder, EmbedError, Index with bm25(), vectors(), chunk(), has_vectors(), build_index). Read them first and use them as they are. Create only the files named here. Do not change any existing file. No new dependencies. Code must pass `ruff check .` (sorted imports, no unused imports or variables, no dead code).

Create pipeline/rag/search.py, pipeline/rag/recall.py, tests/test_rag_search.py.

search.py
- @dataclass Hit: chunk (Chunk), score (float).
- search(index, query, k=5, mode="hybrid", embedder=None, include_tests=True) -> list[Hit]. Modes "bm25", "vector", "hybrid".
- bm25 mode: Index.bm25.
- vector mode: embed the query with the embedder, cosine similarity in pure Python against index.vectors(), excluding test chunks when include_tests is False.
- hybrid: reciprocal rank fusion, constant 60, of the bm25 ranking and the vector ranking, each to depth 50.
- If mode needs vectors but embedder is None, index.has_vectors() is False, or the embedder raises EmbedError, fall back to bm25 and do not raise.

recall.py
- Case: dict with id, query, file, start, end. A result is a hit if it is in the same file and its line range overlaps start..end.
- score_cases(index, cases, embedder=None, k=10) -> dict. For each mode in bm25, vector, hybrid (skip vector and hybrid and say so in the result if vectors are unavailable) compute recall@1, @3, @5, @10 (only those <= k) and mean reciprocal rank, plus per case the rank of the first hit or "miss". Search excludes test chunks while scoring.
- render_table(result) -> str: a markdown table of the metrics per mode, then the per-case ranks.
- run_recall(repo, cases_path, embedder=None, k=10) -> dict: builds the index with build_index, loads the JSON list of cases, scores, writes recall.json next to the cases file, returns the result.

tests/test_rag_search.py (no network, fake embedder, small fixture repo in tmp_path)
- bm25 search ranks the right chunk first for a bug-report style query.
- hybrid fusion order on a hand-made example with the fake embedder.
- Fallback to bm25 when the embedder raises EmbedError.
- Recall scorer on a fixture repo with known answers, including one miss, correct recall@k and MRR numbers.
- render_table contains the mode names and the miss.
