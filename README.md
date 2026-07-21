# 🧠 Data-Dex

**Your Data Index. Taking your data back from the man, to make it work for YOU... man.**

Data-Dex turns your own Facebook and Instagram message exports into a private,
searchable archive and analyzes it with a **local** AI. Everything runs on your
own computer — your messages, the database, and the model never leave the machine.

## Features

- **Evidence Chat** — ask questions and get answers that cite exact message IDs
- **Messages** — exact full-text search and complete thread viewing
- **People** — who you talk to most, deduplicated across overlapping exports
- **Spam Review** — keep or exclude group rooms; nothing is ever deleted
- **Evidence Map** — a visual graph of people, events, topics, and patterns
- **Reflection Lab** — evidence-based, non-diagnostic self-reflection
- **Timeline** — how your messaging changed over the years

## Requirements

- Windows 10/11. **No Python required** — the first run installs its own private
  copy automatically (needs internet that one time only).
- A free local model runner:
  - [LM Studio](https://lmstudio.ai) (recommended, has a UI), or
  - [Ollama](https://ollama.com) (command line)
- Your own message export (Settings → *Download your information* → **HTML**,
  including Messages), unzipped.

## Quick start

1. Download or clone this repo.
2. Double-click `run.bat`.
3. Follow the guided wizard: it checks your hardware, helps you get a model,
   asks your name, and imports the export folder(s) you drop into `exports/`.
4. It builds your private archive and opens the app at `http://127.0.0.1:8501`.

See `GETTING_STARTED.txt` for details.

## Privacy

- 100% local. No cloud, no uploads, no telemetry.
- Your data stays in this folder (`conversation_archive.db`, `conversation_chroma/`).
- For strong protection, keep the folder on an encrypted drive (BitLocker/VeraCrypt).
  SQLite itself is not encrypted at rest.

## Note

Data-Dex surfaces patterns and testable hypotheses. It does not diagnose you and
cannot read anyone's mind. Treat its suggestions as starting points for your own
reflection.

## Tech

Local ONNX embeddings (`fastembed`) + ChromaDB vector search + SQLite full-text
search, with a Streamlit UI and any OpenAI-compatible local model (LM Studio / Ollama).
No PyTorch, no accounts, no keys.
