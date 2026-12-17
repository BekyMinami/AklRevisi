"""Flask UI helpdesk IndiHome: satu form login, dashboard CS, CRUD dan RAG terbatas."""
import csv
import os
import re
import secrets
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from flask import Flask, jsonify, redirect, render_template, request, session, url_for

import config  # noqa: F401  (memuat konfigurasi .env)
import helpdesk

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = 20 * 1024 * 1024  # 20 MB
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
# Aktifkan secure cookie ketika menggunakan HTTPS
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("FLASK_ENV") == "production"

KECAMATAN_BUNGO = [
    "Pasar Muaro Bungo", "Rimbo Tengah", "Bungo Dani", "Bathin III",
    "Bathin III Ulu", "Bathin II Babeko", "Tanah Sepenggal",
    "Tanah Sepenggal Lintas", "Tanah Tumbuh", "Rantau Pandan",
    "Muko-Muko Bathin VII", "Pelepat", "Pelepat Ilir", "Jujuhan",
    "Jujuhan Ilir", "Limbur Lubuk Mengkuang", "Bathin II Pelayang",
]
DATA_DIR = Path(__file__).parent / "data"
DATA_CONFIG = {
    "cs": ("customer_service.csv", ["username", "nama", "bidang", "shift_mulai", "shift_selesai", "status"], "username"),
    "customer": ("customers.csv", ["nomor_indihome", "no_telepon", "nama", "jalan", "nomor_rumah", "kecamatan", "kabupaten"], "nomor_indihome"),
    "teknisi": ("teknisi.csv", ["kode_teknisi", "nama", "wilayah_utama", "spesialisasi", "no_hp"], "kode_teknisi"),
}


# ---------------- Fungsi bantu ----------------

def _is_cs():
    return bool(session.get("cs"))


def _require_cs():
    if not _is_cs():
        return jsonify(error="Akses khusus Customer Service. Silakan login."), 401
    return None


def _login_data():
    return request.get_json(silent=True) or request.form


def _read_master(jenis):
    filename, _, _ = DATA_CONFIG[jenis]
    path = DATA_DIR / filename
    if not path.exists():
        return []
    with path.open("r", newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _write_master(jenis, rows):
    filename, fields, _ = DATA_CONFIG[jenis]
    with (DATA_DIR / filename).open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(
            [{field: str(row.get(field, "")).strip() for field in fields} for row in rows]
        )


def _hapus_akun_cs(username):
    with closing(sqlite3.connect(helpdesk.DB_PATH)) as con:
        con.execute("DELETE FROM cs_akun WHERE username=?", (username,))
        con.commit()


# ---------------- Halaman, login, logout ----------------

@app.get("/")
def index():
    return render_template("index.html", user=session.get("pelanggan"), cs=session.get("cs"))


@app.route("/login", methods=["GET", "POST"])
def unified_login():
    if request.method == "GET":
        return render_template(
            "login.html",
            active_cs=session.get("cs"),
            active_pelanggan=session.get("pelanggan"),
        )

    try:
        data = _login_data()
        role = str(data.get("role", "")).strip().lower()
        identifier = str(data.get("identifier", "")).strip()
        password = str(data.get("password", "") or "")

        if not identifier:
            return jsonify(ok=False, error="Masukkan nomor IndiHome/telepon atau username CS."), 400

        # Role dipilih secara eksplisit agar nomor pelanggan tidak tertukar
        # dengan username CS. Kunci sesi kedua role disimpan terpisah.
        if role in ("customer", "pelanggan"):
            digits = re.sub(r"\D", "", identifier)
            if not digits:
                return jsonify(ok=False, error="Masukkan nomor IndiHome atau nomor telepon yang valid."), 400
            user = helpdesk.cari_pelanggan(digits, "auto")
            if not user:
                return jsonify(ok=False, error="Nomor IndiHome atau nomor telepon tidak terdaftar."), 401
            session["pelanggan"] = user
            return jsonify(ok=True, role="customer", redirect=url_for("pelanggan"))

        if role in ("cs", "customer_service"):
            if not password:
                return jsonify(ok=False, error="Password Customer Service wajib diisi."), 400
            helpdesk.seed_cs()
            info = helpdesk.login_cs(identifier.lower(), password)
            if not info:
                return jsonify(ok=False, error="Username atau password Customer Service salah."), 401
            old_cs = session.get("cs")
            old_sid = session.get("cs_session_id")
            if old_cs and old_sid:
                helpdesk.set_cs_presence(old_cs["username"], old_cs["nama"], False, old_sid)
            sid = secrets.token_urlsafe(24)
            session["cs"] = info
            session["cs_session_id"] = sid
            helpdesk.set_cs_presence(info["username"], info["nama"], True, sid)
            return jsonify(ok=True, role="cs", redirect=url_for("cs_dashboard"))

        return jsonify(ok=False, error="Pilih jenis akun: Pelanggan atau Customer Service."), 400
    except Exception:
        app.logger.exception("Terjadi kesalahan saat memproses login")
        return jsonify(ok=False, error="Server mengalami kesalahan saat login. Periksa terminal Flask."), 500


@app.post("/logout")
def unified_logout():
    cs = session.get("cs")
    if cs:
        helpdesk.set_cs_presence(cs["username"], cs["nama"], False, session.get("cs_session_id"))
    session.clear()
    return redirect(url_for("unified_login"))


# ---------------- Dashboard CS ----------------

@app.get("/cs")
def cs_dashboard():
    if not _is_cs():
        return redirect(url_for("unified_login"))
    return render_template("cs.html", cs=session["cs"], active="beranda")


@app.get("/cs/data/<jenis>")
def cs_data(jenis):
    if not _is_cs():
        return redirect(url_for("unified_login"))
    sumber = {
        "cs": helpdesk.daftar_cs_master,
        "customer": helpdesk.daftar_customer,
        "teknisi": helpdesk.status_teknisi_live,
    }
    if jenis not in sumber:
        return redirect(url_for("cs_dashboard"))
    return render_template(
        "cs_data.html",
        cs=session["cs"],
        jenis=jenis,
        kecamatan=KECAMATAN_BUNGO,
        rows=sumber[jenis](),
    )


@app.post("/cs/logout")
def cs_logout():
    cs = session.get("cs")
    if cs:
        helpdesk.set_cs_presence(cs["username"], cs["nama"], False, session.get("cs_session_id"))
    session.pop("cs", None)
    session.pop("cs_session_id", None)
    return redirect(url_for("unified_login"))


@app.post("/api/cs/heartbeat")
def api_cs_heartbeat():
    cs = session.get("cs")
    if not cs:
        return jsonify(error="Unauthorized"), 401
    helpdesk.set_cs_presence(cs["username"], cs["nama"], True, session.get("cs_session_id"))
    return jsonify(ok=True)


@app.get("/api/cs/status")
def api_cs_status():
    return jsonify(helpdesk.status_cs())


# ---------------- Data master (CRUD) ----------------

@app.get("/api/data/<jenis>")
def api_master_list(jenis):
    denied = _require_cs()
    if denied:
        return denied
    if jenis not in DATA_CONFIG:
        return jsonify(error="Jenis data tidak valid."), 404
    return jsonify(_read_master(jenis))


@app.post("/api/data/<jenis>")
def api_master_create(jenis):
    denied = _require_cs()
    if denied:
        return denied
    if jenis not in DATA_CONFIG:
        return jsonify(error="Jenis data tidak valid."), 404
    _, fields, key = DATA_CONFIG[jenis]
    data = _login_data()
    row = {f: str(data.get(f, "")).strip() for f in fields}
    if not row[key]:
        return jsonify(error=f"{key} wajib diisi."), 400
    if jenis == "customer":
        if row["kecamatan"] not in KECAMATAN_BUNGO:
            return jsonify(error="Pilih kecamatan di Kabupaten Bungo."), 400
        row["kabupaten"] = "Bungo"
        if not row["jalan"] or not row["nomor_rumah"]:
            return jsonify(error="Jalan dan nomor rumah wajib diisi."), 400
    if jenis == "cs":
        if not row["nama"]:
            return jsonify(error="Username dan nama CS wajib diisi."), 400
        if not re.fullmatch(r"[A-Za-z0-9._-]{3,40}", row["username"]):
            return jsonify(error="Username CS hanya boleh berisi huruf, angka, titik, garis bawah, atau tanda hubung (3-40 karakter)."), 400
        if row["status"] not in ("Tersedia", "Tidak Tersedia"):
            row["status"] = "Tersedia"
    rows = _read_master(jenis)
    if any(r.get(key) == row[key] for r in rows):
        return jsonify(error=f"{key} sudah terdaftar."), 409
    rows.append(row)
    _write_master(jenis, rows)
    if jenis == "cs":
        helpdesk.seed_cs()
    return jsonify(ok=True), 201


@app.route("/api/data/<jenis>/<path:key_value>", methods=["PUT", "DELETE"])
def api_master_update_delete(jenis, key_value):
    denied = _require_cs()
    if denied:
        return denied
    if jenis not in DATA_CONFIG:
        return jsonify(error="Jenis data tidak valid."), 404
    _, fields, key = DATA_CONFIG[jenis]
    rows = _read_master(jenis)
    found = next((r for r in rows if r.get(key) == key_value), None)
    if not found:
        return jsonify(error="Data tidak ditemukan."), 404

    if request.method == "DELETE":
        rows.remove(found)
        _write_master(jenis, rows)
        if jenis == "cs":
            _hapus_akun_cs(key_value)
        return jsonify(ok=True)

    data = _login_data()
    updated = {f: str(data.get(f, found.get(f, ""))).strip() for f in fields}
    if jenis == "customer":
        if updated["kecamatan"] not in KECAMATAN_BUNGO:
            return jsonify(error="Pilih kecamatan di Kabupaten Bungo."), 400
        updated["kabupaten"] = "Bungo"
        if not updated["jalan"] or not updated["nomor_rumah"]:
            return jsonify(error="Jalan dan nomor rumah wajib diisi."), 400
    if jenis == "cs":
        if not re.fullmatch(r"[A-Za-z0-9._-]{3,40}", updated["username"]):
            return jsonify(error="Format username CS tidak valid."), 400
        if updated["status"] not in ("Tersedia", "Tidak Tersedia"):
            return jsonify(error="Status CS tidak valid."), 400
    if updated[key] != key_value and any(r.get(key) == updated[key] for r in rows):
        return jsonify(error=f"{key} sudah digunakan."), 409
    rows[rows.index(found)] = updated
    _write_master(jenis, rows)
    if jenis == "cs":
        helpdesk.seed_cs()
        if updated[key] != key_value:
            _hapus_akun_cs(key_value)
    return jsonify(ok=True)


# ---------------- Teknisi ----------------

@app.get("/api/teknisi")
def api_teknisi():
    denied = _require_cs()
    return denied or jsonify(helpdesk.status_teknisi_live())


@app.get("/api/teknisi/master")
def api_teknisi_master():
    denied = _require_cs()
    return denied or jsonify(helpdesk.status_teknisi_live())


@app.get("/api/teknisi/<nama>")
def api_teknisi_detail(nama):
    denied = _require_cs()
    return denied or jsonify(helpdesk.keluhan_untuk_teknisi(nama))


# ---------------- Upload data dan chatbot (RAG) ----------------
# Import dilakukan di dalam fungsi agar aplikasi tetap bisa start
# walaupun library RAG bermasalah.

@app.post("/api/upload")
def api_upload():
    denied = _require_cs()
    if denied:
        return denied
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify(error="Pilih file terlebih dahulu."), 400
    suffix = Path(f.filename).suffix.lower()
    if suffix not in (".xlsx", ".csv"):
        return jsonify(error="Unggah file .xlsx atau .csv terlebih dahulu."), 400

    tmp_path = None
    try:
        from ingest import build_from_file

        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp_path = Path(tmp.name)
        f.save(tmp_path)
        n = build_from_file(str(tmp_path))
        return jsonify(chunks=n, teknisi=helpdesk.status_teknisi_live())
    except Exception:
        app.logger.exception("Gagal memproses upload")
        return jsonify(error="Gagal membangun index. Periksa log server."), 500
    finally:
        if tmp_path:
            tmp_path.unlink(missing_ok=True)


@app.post("/api/chat")
def api_chat():
    if not (session.get("cs") or session.get("pelanggan")):
        return jsonify(error="Silakan login."), 401
    q = str(_login_data().get("question") or "").strip()
    if not q:
        return jsonify(error="Pertanyaan kosong."), 400
    try:
        import rag

        answer, sources = rag.answer(q)
        return jsonify(answer=answer, sources=sources)
    except Exception:
        app.logger.exception("Gagal menjalankan chatbot")
        return jsonify(error="Terjadi kesalahan saat memproses pertanyaan."), 500


# ---------------- Portal pelanggan ----------------

@app.get("/pelanggan")
def pelanggan():
    if not session.get("pelanggan"):
        return redirect(url_for("unified_login"))
    return render_template("pelanggan.html", user=session["pelanggan"], cs=session.get("cs"))


@app.post("/pelanggan/logout")
def pelanggan_logout():
    session.pop("pelanggan", None)
    return redirect(url_for("unified_login"))


@app.get("/api/pelanggan/riwayat")
def api_riwayat_pelanggan():
    user = session.get("pelanggan")
    if not user:
        return jsonify(error="Silakan login sebagai pelanggan."), 401
    return jsonify(helpdesk.riwayat_pelanggan(user["nomor"]))


@app.get("/api/pelanggan/node")
def api_pelanggan_node():
    user = session.get("pelanggan")
    if not user:
        return jsonify(error="Silakan login."), 401
    return jsonify(teknisi=helpdesk.status_teknisi(user["wilayah"]), cs=helpdesk.status_cs())


@app.post("/api/pelanggan/keluhan")
def api_pelanggan_keluhan():
    user = session.get("pelanggan")
    if not user:
        return jsonify(error="Silakan login."), 401
    isi = str(_login_data().get("keluhan") or "").strip()
    if len(isi) < 5:
        return jsonify(error="Keluhan minimal 5 karakter."), 400
    hasil = helpdesk.buat_keluhan(user, isi[:1000])
    hasil["riwayat"] = helpdesk.riwayat_pelanggan(user["nomor"], limit=1)[0]
    return jsonify(hasil)


# ---------------- Keluhan (CS) ----------------

@app.get("/api/keluhan")
def api_keluhan():
    denied = _require_cs()
    return denied or jsonify(helpdesk.daftar_keluhan(500))


@app.get("/api/cs/keluhan")
def api_cs_keluhan():
    denied = _require_cs()
    if denied:
        return denied
    return jsonify(
        ditangani=helpdesk.keluhan_untuk_cs(session["cs"]["nama"]),
        antrian=helpdesk.keluhan_belum_ditangani(),
    )


@app.post("/api/cs/keluhan")
def api_tambah_keluhan():
    denied = _require_cs()
    if denied:
        return denied
    try:
        new_id = helpdesk.tambah_keluhan_manual(_login_data())
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(ok=True, id=new_id), 201


@app.route("/api/cs/keluhan/<int:id>", methods=["PUT", "DELETE"])
def api_crud_keluhan(id):
    denied = _require_cs()
    if denied:
        return denied
    if request.method == "DELETE":
        result = helpdesk.hapus_keluhan(id)
    else:
        try:
            result = helpdesk.edit_keluhan(id, _login_data())
        except ValueError as e:
            return jsonify(error=str(e)), 400
    if result == "notfound":
        return jsonify(error="Keluhan tidak ditemukan."), 404
    return jsonify(ok=True)


@app.post("/api/cs/keluhan/<int:id>/ambil")
def api_ambil_keluhan(id):
    denied = _require_cs()
    if denied:
        return denied
    result = helpdesk.ambil_keluhan(id, session["cs"]["nama"])
    if result == "notfound":
        return jsonify(error="Keluhan tidak ditemukan."), 404
    if result == "assigned":
        return jsonify(error="Keluhan sudah ditangani CS lain."), 409
    return jsonify(ok=True)


@app.post("/api/cs/keluhan/<int:id>/status")
def api_update_keluhan_status(id):
    denied = _require_cs()
    if denied:
        return denied
    status = str(_login_data().get("status") or "").strip()
    if status not in ("Menunggu", "Diproses", "Selesai"):
        return jsonify(error="Status tidak valid."), 400
    result = helpdesk.ubah_status_keluhan(id, session["cs"]["nama"], status)
    if result == "notfound":
        return jsonify(error="Keluhan tidak ditemukan."), 404
    if result == "forbidden":
        return jsonify(error="Keluhan bukan tanggung jawab Anda."), 403
    return jsonify(ok=True)


# ---------------- Hosting EthioDeploy ----------------

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)