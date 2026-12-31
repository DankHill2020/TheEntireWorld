# embed_store.py
"""Embedding store for Project‑Analysis.

Uses the Nomic embed model via Ollama's embeddings endpoint.
Embeddings are stored in the same SQLite DB (table `embeddings`).
"""
import json
import sqlite3
import requests
from pathlib import Path
from typing import List

DB_PATH = Path(__file__).with_name("project_analysis.db")


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS embeddings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            text TEXT NOT NULL,
            vector BLOB NOT NULL,
            UNIQUE(text)
        )
    """)
    return conn

def _call_ollama(model: str, input_text: str) -> List[float]:
    payload = {"model": model, "prompt": input_text}
    from tech_connector.services.ollama_service import OLLAMA_BASE_URL, track_desktop_model
    track_desktop_model(model)
    resp = requests.post(f"{OLLAMA_BASE_URL}/api/embeddings", json=payload)
    resp.raise_for_status()
    data = resp.json()
    # Ollama returns a list of floats under "embedding"
    return data.get("embedding", [])

def embed_text(text: str, model: str = "nomic-embed-text") -> List[float]:
    """Get (and cache) the embedding for *text* using the given model.
    Returns a list of floats.
    """
    conn = _get_conn()
    cur = conn.execute("SELECT vector FROM embeddings WHERE text = ?", (text,))
    row = cur.fetchone()
    if row:
        conn.close()
        # Stored as JSON string of list
        return json.loads(row[0])
    # Not cached – call Ollama
    vector = _call_ollama(model, text)
    conn.execute(
        "INSERT INTO embeddings (text, vector) VALUES (?, ?)",
        (text, json.dumps(vector)),
    )
    conn.commit()
    conn.close()
    return vector

if __name__ == "__main__":
    sample = "def hello():\n    print(\"hi\")"
    print("Embedding length:", len(embed_text(sample)))
