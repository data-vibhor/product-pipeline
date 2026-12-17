Add the command line and docs for the local code retrieval package. Part 3 of 3 (1c). Parts 1a and 1b already exist in pipeline/rag/: Chunk, Embedder, EmbedError, ollama_embedder, Index, build_index, search, Hit, score_cases, render_table, run_recall. Read them first and use them as they are. Do not change anything in pipeline/rag/. No new dependencies. Code must pass `ruff check .` (sorted imports, no unused imports or variables, no dead code).

Change pipeline/__main__.py, README.md, docs/RULES.md, and add tests/test_rag_cli.py. Follow how the existing subcommands (usage, usage-days, change) are wired.

Add a "rag" subcommand group:
- pipeline rag index <repo>: builds the index with ollama_embedder, prints how many chunks and files and whether vectors were stored.
- pipeline rag search <repo> "<query>" [-k 5] [--mode hybrid|bm25|vector] [--no-tests]: prints each hit as `file:start-end  name  score`, then the first 3 lines of its text.
- pipeline rag recall <repo> <cases.json> [-k 10]: runs run_recall and prints render_table.
- If the embedder is unreachable, or the index has no vectors, print exactly one line starting with "Vectors unavailable" explaining that only keyword search was used, then continue. Never print a traceback for that case.

README.md: add a short "Code retrieval" section with the three commands, how to get the embedding model (ollama pull nomic-embed-text) and the cases.json format ([{"id","query","file","start","end"}]).
docs/RULES.md: add one line under the existing sections: the retrieval index is stored outside the target repo and the repo is never written to.

tests/test_rag_cli.py: run the CLI main function with a fake embedder injected (or with no embedder) on a tmp_path repo and check the output of index, search and recall, including the "Vectors unavailable" line. No network.
