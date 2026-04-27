# MD Analysis Agent – Natural Language Interface for GROMACS

Python 3.10+ | MIT License

MD Analysis Agent is a natural language driven tool that wraps GROMACS (RMSD and RMSF) into an intelligent assistant. It uses LangChain, RAG, and local LLMs (e.g. Qwen2.5) to let researchers analyse MD trajectories without memorising complex gmx commands.

More analysis functions (e.g. hydrogen bonds, radius of gyration, PCA) will be added in future releases.

Core Features

Natural Language Input
Simply type "analyse trajectory ./md.xtc and topology ./topol.tpr". Paths are automatically extracted (supports quotes, spaces, relative/absolute paths).

RAG Knowledge Base
Built in FAQ for MD concepts (RMSD, RMSF, contact frequency). Ask "What is RMSD?" and get an instant answer.

Double Layer Parallelism
Top layer: ThreadPoolExecutor for batch processing of multiple (trajectory, topology) pairs.
Bottom layer: GROMACS itself uses OpenMP (‑ntomp) to efficiently use CPU cores.

Privacy First
Run everything locally with Ollama (qwen2.5:7b), or optionally switch to DeepSeek API. Your unpublished protein data never leaves your server.

Two Interfaces
Clean CLI (with command history) and Gradio web UI (--ui flag).

Quick Start

1. Install dependencies
pip install -r requirements.txt

2. Configure environment
cp .env.example .env
Edit .env to set your LLM_MODEL, paths, etc.

3. Run the agent
CLI mode (recommended for servers):
python app.py

Web UI (interactive browser interface):
python app.py --ui

Important: Make sure Ollama is running (ollama serve > /dev/null 2>&1 &) and the model (e.g. qwen2.5:7b) is pulled before starting the agent.

Usage Examples

Knowledge Q&A
>>> What is RMSD?
RMSD (Root Mean Square Deviation) measures structural deviation from a reference. Lower values mean closer structures...

Single analysis
>>> analyse trajectory ./md.xtc and topology ./topol.tpr
The agent will calculate RMSD and RMSF in parallel and generate a plain text report.

Batch analysis (auto paired)
>>> analyse trajectory ./traj1.xtc ./traj2.xtc and topology ./top1.tpr ./top2.tpr
Each pair is processed concurrently using the thread pool.

Project Structure (simplified)

app.py                 Main entry (CLI and Web)
tools/                 RMSD and RMSF tools (LangChain @tool)
rag/                   RAG knowledge base + Chroma vector store
utils/                 Report generator, path parser, etc.
scripts/               Your GROMACS wrapper scripts (to be added)
requirements.txt
.env.example

Contributing & Roadmap

Currently implemented: RMSD, RMSF, RAG QA, batch parallel analysis.

Planned (complex analysis):
Hydrogen bond analysis
Radius of gyration
Principal component analysis (PCA)
Free energy landscape (FEL)
Contributions are welcome.

License

MIT – feel free to use, modify, and distribute with appropriate credit.

Acknowledgements

Built on LangChain, Ollama, GROMACS, and Gradio.
