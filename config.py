
"""Central configuration."""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

# API Keys
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

# Chunking
CHUNK_SIZE = 1024
CHUNK_OVERLAP = 256

# Retrieval
TOP_K = 5

# LLM
LLM_MODEL = "qwen/qwen3.8-27b"
TEMPERATURE = 0.1

# Embeddings
EMBED_MODEL = "gemini-embedding-001"

# Vector store
CHROMA_PATH = "chroma_db"
COLLECTION_NAME = "tickets"
EMBED_BATCH_SIZE = 32
