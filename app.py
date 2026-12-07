"""Flask UI only. All logic lives in the other modules."""
import tempfile
from pathlib import Path

from flask import Flask, jsonify, render_template, request

import config  # noqa: F401  (memuat .env: GEMINI_API_KEY & GROQ_API_KEY)
import rag
import stats
from ingest import build_from_file, load_clean

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024  # 20 MB


def _teknisi_rows() -> list[dict]:
    df = load_clean()
    return [] if df is None else stats.tabel_teknisi(df).to_dict("records")


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/teknisi")
def api_teknisi():
    return jsonify(_teknisi_rows())


@app.get("/api/teknisi/<nama>")
def api_teknisi_detail(nama):
    df = load_clean()
    if df is None:
        return jsonify([])
    return jsonify(stats.tiket_aktif(df, nama).to_dict("records"))


@app.post("/api/upload")
def api_upload():
    f = request.files.get("file")
    suffix = Path(f.filename).suffix.lower() if f else ""
    if suffix not in (".xlsx", ".csv"):
        return jsonify(error="Unggah file .xlsx atau .csv terlebih dahulu."), 400
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        f.save(tmp)
    try:
        n = build_from_file(tmp.name)
    except Exception as e:
        return jsonify(error=f"Gagal membangun index: {e}"), 500
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    return jsonify(chunks=n, teknisi=_teknisi_rows())


@app.post("/api/chat")
def api_chat():
    q = ((request.get_json(silent=True) or {}).get("question") or "").strip()
    if not q:
        return jsonify(error="Pertanyaan kosong."), 400
    answer, sources = rag.answer(q)
    return jsonify(answer=answer, sources=sources)


if __name__ == "__main__":
    app.run(debug=True)