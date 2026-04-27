# MD Analysis Agent – Natural Language Interface for GROMACS

Agent providing natural language interface for MD trajectory analysis built on GROMACS (RMSD, RMSF), LangChain, RAG and local LLMs.

## Features

- Natural language input: "analyse trajectory ./md.xtc and topology ./topol.tpr" – paths extracted automatically.
- RAG FAQ: Built‑in knowledge base for RMSD, RMSF etc. Ask "What is RMSD?" and get answer.
- Double‑layer parallelism: ThreadPoolExecutor for batches + GROMACS OpenMP under the hood.
- Privacy‑first: Run everything locally with Ollama (qwen2.5:7b), optional DeepSeek API.
- Two interfaces: Clean CLI (command history) and Gradio web UI (--ui).

## Quick start

    pip install -r requirements.txt
    cp .env.example .env               # edit paths / model
    python app.py                      # CLI
    # python app.py --ui               # optional web UI

## Usage examples

Knowledge Q&A

    >>> What is RMSD?
    RMSD (Root Mean Square Deviation) measures structural deviation from a reference. Lower values mean closer structures...

Single analysis

    >>> analyse trajectory ./md.xtc and topology ./topol.tpr
    The agent will calculate RMSD and RMSF in parallel and generate a plain‑text report.

Batch analysis (auto‑paired)

    >>> analyse trajectory ./a.xtc ./b.xtc and topology ./a.tpr ./b.tpr
    Each pair is processed concurrently using the thread pool.

## Project layout

    app.py                 main entry (CLI + web)
    tools/                 RMSD / RMSF wrappers (LangChain @tool)
    rag/                   knowledge base + Chroma vector store
    utils/                 report generator, path parser, etc.
    scripts/               real GROMACS wrappers (to be filled)

## Roadmap (complex analysis planned)

Hydrogen bonds, radius of gyration, PCA, free energy landscape … contributions welcome.

## License

MIT – free to use, modify, distribute with appropriate credit.
