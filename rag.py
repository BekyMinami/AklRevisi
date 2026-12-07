"""Retrieve context, build the prompt, call the LLM, return answer + sources."""
import os

from openai import OpenAI

from config import LLM_MODEL, TEMPERATURE, TOP_K
from vectorstore import search

SYSTEM_PROMPT = """Kamu adalah asisten analisis kerja lapangan untuk koordinator operasional.
Aturan:
1. Jawab HANYA berdasarkan KONTEKS dan STATISTIK yang diberikan.
2. Jika konteks tidak cukup, jawab persis: "Data tidak cukup untuk menjawab."
3. Selalu sebutkan ticket_id yang kamu pakai, misalnya (TKT-0012).
4. Jawab dalam Bahasa Indonesia, singkat dan jelas.
5. Jangan mengarang data.
6. Untuk pertanyaan jumlah/ranking, utamakan STATISTIK (dihitung dari seluruh data)."""

# Kata kunci pertanyaan hitungan/ranking -> dijawab dengan pandas, bukan top-k RAG
KATA_STATISTIK = (
    "paling banyak", "terbanyak", "berapa", "jumlah", "ranking",
    "sedang", "tertunda", "pending", "selesai", "dalam proses", "teknisi",
)


def stats_context(question: str) -> str:
    """Ringkasan pandas untuk pertanyaan hitungan; string kosong jika tidak relevan."""
    from ingest import load_clean
    import stats

    df = load_clean()
    if df is None or not any(k in question.lower() for k in KATA_STATISTIK):
        return ""
    return (
        "STATISTIK (dihitung pandas dari seluruh data, per teknisi):\n"
        + stats.tabel_teknisi(df).to_string(index=False)
    )


def build_prompt(question: str, hits: list[dict]) -> str:
    """Combine the retrieved chunks, statistics and the question into one user prompt."""
    context = "\n\n".join(
        f"[{h['metadata'].get('ticket_id', '-')}] {h['text']}" for h in hits
    )
    extra = stats_context(question)
    extra = f"\n\n{extra}" if extra else ""
    return f"KONTEKS:\n{context}{extra}\n\nPERTANYAAN:\n{question}"


def answer(question: str) -> tuple[str, list[dict]]:
    """Return (answer_text, sources). Sources come from the retrieved chunks."""
    try:
        hits = search(question, TOP_K)
    except Exception:
        return "Index belum dibuat. Unggah data dan klik 'Build index' dulu.", []

    if not hits:
        return "Data tidak cukup untuk menjawab.", []

    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        return "GROQ_API_KEY belum diatur.", []

    client = OpenAI(api_key=api_key, base_url="https://api.groq.com/openai/v1")
    response = client.chat.completions.create(
        model=LLM_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_prompt(question, hits)},
        ],
        temperature=TEMPERATURE,
    )
    text = response.choices[0].message.content

    sources = [
        {
            "ticket_id": h["metadata"].get("ticket_id", ""),
            "tanggal": h["metadata"].get("tanggal", ""),
            "wilayah": h["metadata"].get("wilayah", ""),
            "isi": h["text"],
        }
        for h in hits
    ]
    return text, sources