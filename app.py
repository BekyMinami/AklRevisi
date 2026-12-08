"""Flask UI only. All logic lives in the other modules."""
import os
import re
import secrets
import tempfile
from pathlib import Path

from flask import Flask, jsonify, render_template, request, session

import config  # noqa: F401  (memuat .env: GEMINI_API_KEY & GROQ_API_KEY)
import helpdesk
import rag
import stats
from ingest import build_from_file, load_clean

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(16)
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


# ---------------- Portal pelanggan ----------------
def _pelanggan():
    return session.get("pelanggan")


@app.get("/pelanggan")
def pelanggan():
    return render_template("pelanggan.html", user=_pelanggan())


@app.post("/pelanggan/login")
def pelanggan_login():
    nomor = re.sub(r"\D", "", (request.get_json(silent=True) or {}).get("nomor", ""))
    if not 10 <= len(nomor) <= 14:
        return jsonify(error="Nomor IndiHome harus 10-14 digit angka."), 400
    user = helpdesk.cari_pelanggan(nomor)
    if not user:
        return jsonify(error="Nomor IndiHome tidak terdaftar."), 401
    session["pelanggan"] = user
    return jsonify(ok=True)


@app.post("/pelanggan/logout")
def pelanggan_logout():
    session.pop("pelanggan", None)
    return jsonify(ok=True)


@app.get("/api/pelanggan/node")
def api_pelanggan_node():
    user = _pelanggan()
    if not user:
        return jsonify(error="Silakan login."), 401
    return jsonify(teknisi=helpdesk.status_teknisi(user["wilayah"]), cs=helpdesk.status_cs())


@app.post("/api/pelanggan/keluhan")
def api_pelanggan_keluhan():
    user = _pelanggan()
    if not user:
        return jsonify(error="Silakan login."), 401
    isi = ((request.get_json(silent=True) or {}).get("keluhan") or "").strip()
    if len(isi) < 5:
        return jsonify(error="Tuliskan keluhan Anda (minimal 5 karakter)."), 400
    return jsonify(helpdesk.buat_keluhan(user, isi[:1000]))


@app.get("/api/keluhan")
def api_keluhan():
    """Untuk koordinator: keluhan pelanggan yang masuk."""
    return jsonify(helpdesk.daftar_keluhan())


if __name__ == "__main__":
    app.run(debug=True)