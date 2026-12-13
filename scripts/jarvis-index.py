#!/usr/bin/env python3
"""JARVIS RAG indexer — indexes ~/Notes/*.md into ChromaDB via Ollama embeddings."""

import argparse
import sys
from pathlib import Path

import chromadb
import requests

NOTES_DIR = Path.home() / "Notes"
DB_PATH = Path.home() / ".local/share/jarvis/chroma"
OLLAMA_URL = "http://localhost:11434/api/embeddings"
EMBED_MODEL = "embeddinggemma:300m"
COLLECTION = "notes"
CHUNK_WORDS = 400
OVERLAP_WORDS = 50


def embed(text: str) -> list[float]:
    resp = requests.post(
        OLLAMA_URL,
        json={"model": EMBED_MODEL, "prompt": text},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()["embedding"]


def chunk_text(text: str) -> list[str]:
    words = text.split()
    if not words:
        return []
    chunks = []
    start = 0
    while start < len(words):
        end = start + CHUNK_WORDS
        chunks.append(" ".join(words[start:end]))
        if end >= len(words):
            break
        start = end - OVERLAP_WORDS
    return chunks


def index_file(col, path: Path) -> int:
    text = path.read_text(encoding="utf-8", errors="replace")
    chunks = chunk_text(text)
    if not chunks:
        return 0

    abs_path = str(path.resolve())
    stem = path.stem
    meta = {"source": abs_path, "stem": stem}

    ids = [f"{abs_path}::{i}" for i in range(len(chunks))]
    embeddings = []
    for i, chunk in enumerate(chunks):
        embeddings.append(embed(chunk))
        print(f"indexed {abs_path}::{i}")

    col.upsert(
        ids=ids,
        embeddings=embeddings,
        documents=chunks,
        metadatas=[meta] * len(chunks),
    )
    return len(chunks)


def get_collection() -> chromadb.Collection:
    DB_PATH.mkdir(parents=True, exist_ok=True)
    client = chromadb.PersistentClient(path=str(DB_PATH))
    return client.get_or_create_collection(COLLECTION)


def cmd_index(file_path: str | None) -> None:
    col = get_collection()
    if file_path:
        path = Path(file_path).expanduser().resolve()
        if not path.exists():
            print(f"error: {path} not found", file=sys.stderr)
            sys.exit(1)
        index_file(col, path)
    else:
        md_files = sorted(NOTES_DIR.rglob("*.md"))
        if not md_files:
            print(f"no .md files found under {NOTES_DIR}", file=sys.stderr)
            sys.exit(1)
        total = 0
        for p in md_files:
            try:
                total += index_file(col, p)
            except Exception as e:
                print(f"warning: skipped {p}: {e}", file=sys.stderr)
        print(f"\ndone — {total} chunks across {len(md_files)} files")


def cmd_query(query_text: str) -> None:
    col = get_collection()
    vec = embed(query_text)
    results = col.query(query_embeddings=[vec], n_results=3)
    docs = results["documents"][0]
    metas = results["metadatas"][0]
    distances = results["distances"][0]
    print(f"\nTop 3 results for: {query_text!r}\n")
    for i, (doc, meta, dist) in enumerate(zip(docs, metas, distances), 1):
        print(f"[{i}] source: {meta['source']}  distance: {dist:.4f}")
        print(f"    {doc[:200].replace(chr(10), ' ')}...")
        print()


def main() -> None:
    parser = argparse.ArgumentParser(description="JARVIS notes indexer")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--file", metavar="PATH", help="re-index a single file")
    group.add_argument("--query", metavar="TEXT", help="test retrieval with a query")
    args = parser.parse_args()

    if args.query:
        cmd_query(args.query)
    else:
        cmd_index(args.file)


if __name__ == "__main__":
    main()
