from pathlib import Path
import pandas as pd
from loader import load_tickets
from preprocess import preprocess
from chunker import make_chunks
from vectorstore import build_index

CLEAN_PATH = Path("data/tickets_clean.csv")

def build_from_file(path) -> int:
    df = preprocess(load_tickets(path))
    df.to_csv(CLEAN_PATH, index=False)      # <- yang sebelumnya hilang
    chunks = make_chunks(df)
    build_index(chunks)
    return len(chunks)

def load_clean():
    return pd.read_csv(CLEAN_PATH) if CLEAN_PATH.exists() else None