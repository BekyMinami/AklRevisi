"""Portal pelanggan: login nomor IndiHome, klasifikasi keluhan, routing ke teknisi / CS."""
import re
import sqlite3
import csv
import difflib
from contextlib import closing
from datetime import datetime, time
from pathlib import Path

import pandas as pd
from werkzeug.security import generate_password_hash, check_password_hash

from ingest import load_clean

DATA = Path(__file__).parent / "data"
DB_PATH = DATA / "helpdesk.db"
TEKNISI_PATH = DATA / "teknisi.csv"
KAPASITAS_TEKNISI = 5  # beban >= ini -> teknisi dianggap sibuk

KATA_TEKNIS = ("lambat", "lemot", "putus", "mati", "los", "ont", "modem", "router", "wifi",
               "kabel", "sinyal", "gangguan", "redaman", "konek", "koneksi", "disconnect",
               "stb", "iptv", "useetv", "tidak bisa buka", "tidak bisa akses")
KATA_BIDANG = {
    "Pembayaran": ("bayar", "pembayaran", "tagihan", "bill", "invoice", "denda",
                   "tunggakan", "diisolir", "isolir", "refund", "double"),
    "Layanan": ("paket", "upgrade", "downgrade", "pindah", "berhenti", "berlangganan",
                "tarif", "promo", "ganti nama", "pasang baru", "biaya"),
}


# ---------- Database ----------
def _rows(sql: str, args=()) -> list[dict]:
    DATA.mkdir(exist_ok=True)
    with closing(sqlite3.connect(DB_PATH)) as con:
        con.row_factory = sqlite3.Row
        con.execute("""CREATE TABLE IF NOT EXISTS keluhan(
            id INTEGER PRIMARY KEY AUTOINCREMENT, waktu TEXT, nomor TEXT, nama TEXT,
            wilayah TEXT, isi TEXT, kategori TEXT, teknisi TEXT, cs TEXT,
            status TEXT DEFAULT 'Menunggu')""")
        for ddl in ("ALTER TABLE keluhan ADD COLUMN kesimpulan TEXT",
                    "ALTER TABLE keluhan ADD COLUMN berulang INTEGER DEFAULT 0"):
            try:
                con.execute(ddl)
            except sqlite3.OperationalError:
                pass  # kolom sudah ada
        cur = con.execute(sql, args)
        rows = [dict(r) for r in cur.fetchall()]
        con.commit()
        return rows


# ---------- Kehadiran CS (hanya CS yang sedang login yang dapat menerima tugas) ----------
def _ensure_presence():
    # Satu CS boleh memiliki beberapa sesi browser/perangkat sekaligus.
    _rows("CREATE TABLE IF NOT EXISTS cs_presence_sessions("
          "session_id TEXT PRIMARY KEY, username TEXT, nama TEXT, last_seen TEXT, online INTEGER DEFAULT 1)")


def set_cs_presence(username: str, nama: str, online: bool = True, session_id: str | None = None):
    _ensure_presence()
    sid = session_id or username
    now = datetime.now().isoformat(timespec="seconds")
    if online:
        _rows("INSERT INTO cs_presence_sessions(session_id,username,nama,last_seen,online) VALUES(?,?,?,?,1) "
              "ON CONFLICT(session_id) DO UPDATE SET username=excluded.username,nama=excluded.nama,last_seen=excluded.last_seen,online=1",
              (sid, username, nama, now))
    else:
        _rows("DELETE FROM cs_presence_sessions WHERE session_id=?", (sid,))


def cs_sedang_login(now: datetime | None = None) -> set[str]:
    _ensure_presence()
    now = now or datetime.now()
    from datetime import timedelta
    batas = (now - timedelta(seconds=120)).isoformat(timespec="seconds")
    rows = _rows("SELECT DISTINCT nama FROM cs_presence_sessions WHERE online=1 AND last_seen >= ?", (batas,))
    return {r["nama"] for r in rows}


def riwayat_pelanggan(nomor: str, limit: int = 100) -> list[dict]:
    """Seluruh riwayat keluhan milik satu nomor pelanggan."""
    return _rows("SELECT id,waktu,nomor,nama,wilayah,isi,kategori,teknisi,cs,status,kesimpulan,berulang "
                 "FROM keluhan WHERE nomor=? ORDER BY id DESC LIMIT ?", (nomor, limit))


def ambil_keluhan(id_keluhan: int, nama_cs: str) -> str:
    """CS yang sedang login dapat mengambil keluhan yang belum ditugaskan."""
    rows = _rows("SELECT cs FROM keluhan WHERE id=?", (id_keluhan,))
    if not rows:
        return "notfound"
    if rows[0]["cs"] and rows[0]["cs"] != nama_cs:
        return "assigned"
    _rows("UPDATE keluhan SET cs=? WHERE id=? AND (cs IS NULL OR cs='')", (nama_cs, id_keluhan))
    return "ok"


# ===== helpdesk.py: ganti cari_pelanggan (agar login bisa pakai nomor telepon juga) =====
def cari_pelanggan(nomor: str, jenis_id: str | None = None) -> dict | None:
    """Cari pelanggan dengan nomor IndiHome atau nomor telepon."""
    path = DATA / "customers.csv"
    if not path.exists():
        return None
    df = pd.read_csv(path, dtype=str).fillna("")
    nomor = re.sub(r"\D", "", str(nomor or ""))
    kolom_map = {
        "indihome": ("nomor_indihome",),
        "telepon": ("no_telepon", "no_telp", "telepon"),
    }
    kolom = kolom_map.get(jenis_id, tuple(k for grup in kolom_map.values() for k in grup))
    for k in kolom:
        if k in df.columns:
            nilai = df[k].astype(str).str.replace(r"\D", "", regex=True)
            hit = df[nilai == nomor]
            if not hit.empty:
                r = hit.iloc[0]
                return {
                    "nomor": str(r.get("nomor_indihome", "")),
                    "nama": str(r.get("nama", "")),
                    "wilayah": str(r.get("kecamatan", r.get("wilayah", ""))),
                    "jalan": str(r.get("jalan", "")),
                    "nomor_rumah": str(r.get("nomor_rumah", "")),
                    "kecamatan": str(r.get("kecamatan", "")),
                    "kabupaten": str(r.get("kabupaten", "Bungo")),
                    "alamat": ", ".join(x for x in [str(r.get("jalan", "")).strip(), ("No. " + str(r.get("nomor_rumah", "")).strip()) if str(r.get("nomor_rumah", "")).strip() else "", str(r.get("kecamatan", "")).strip(), str(r.get("kabupaten", "Bungo")).strip()] if x),
                    "no_telepon": str(r.get("no_telepon", r.get("no_telp", r.get("telepon", "")))),
                }
    return None

# ---------- Klasifikasi ----------
def klasifikasi(teks: str) -> tuple[bool, str | None]:
    """(butuh_teknisi, bidang_cs). Keluhan campuran bisa dua-duanya."""
    t = teks.lower()
    cocok = lambda kws: any(re.search(r"\b" + re.escape(k), t) for k in kws)
    teknis = cocok(KATA_TEKNIS)
    bidang = next((b for b, k in KATA_BIDANG.items() if cocok(k)), None)
    if not teknis and not bidang:
        bidang = "Umum"
    return teknis, bidang


def kata_kunci(teks: str) -> list[str]:
    t = teks.lower()
    semua = list(KATA_TEKNIS) + [k for kws in KATA_BIDANG.values() for k in kws]
    return [k for k in semua if re.search(r"\b" + re.escape(k), t)]


def _bersih(teks: str) -> str:
    return re.sub(r"[^\w\s]", "", (teks or "").lower()).strip()


def klasifikasi_sama(isi_baru: str, isi_lama: str) -> bool:
    """Kategori sama DAN minimal 2 kata kunci sama."""
    if klasifikasi(isi_baru) != klasifikasi(isi_lama):
        return False
    return len(set(kata_kunci(isi_baru)) & set(kata_kunci(isi_lama))) >= 2


def cek_berulang(nomor: str, isi_baru: str) -> list[str]:
    """Isi keluhan lama (dari 5 terakhir nomor yang sama) yang mirip dengan isi_baru."""
    terakhir = _rows("SELECT isi FROM keluhan WHERE nomor = ? ORDER BY id DESC LIMIT 5", (nomor,))
    baru = _bersih(isi_baru)
    mirip = []
    for k in terakhir:
        lama = k["isi"] or ""
        rasio = difflib.SequenceMatcher(None, _bersih(lama), baru).ratio()
        if rasio >= 0.6 or klasifikasi_sama(isi_baru, lama):
            mirip.append(lama)
    return mirip


# ---------- Teknisi ----------
def status_teknisi(wilayah: str | None = None) -> list[dict]:
    df = load_clean()
    if df is None:
        df = pd.DataFrame(columns=["teknisi", "status", "wilayah"])
    else:
        df = df[df["teknisi"] != ""]

    proses = df[df["status"] == "Dalam Proses"].groupby("teknisi").size() if not df.empty else {}
    antre = {
        r["teknisi"]: r["n"]
        for r in _rows(
            "SELECT teknisi, COUNT(*) n FROM keluhan "
            "WHERE teknisi IS NOT NULL AND status != 'Selesai' GROUP BY teknisi"
        )
    }
    pengalaman = (
        df[df["wilayah"] == wilayah].groupby("teknisi").size()
        if (wilayah and not df.empty)
        else {}
    )

    master_map: dict[str, dict] = {}
    if TEKNISI_PATH.exists():
        tdf = pd.read_csv(TEKNISI_PATH, dtype=str).fillna("")
        for r in tdf.itertuples():
            master_map[r.nama] = {
                "kode_teknisi": r.kode_teknisi,
                "wilayah_utama": r.wilayah_utama,
                "spesialisasi": r.spesialisasi,
            }

    semua_nama = sorted(set(master_map.keys()) | set(df["teknisi"].unique()))
    out = []
    for nama in semua_nama:
        info = master_map.get(nama, {})
        beban = int(proses.get(nama, 0)) + int(antre.get(nama, 0))
        out.append({
            "kode_teknisi": info.get("kode_teknisi", ""),
            "nama": nama,
            "wilayah_utama": info.get("wilayah_utama", ""),
            "spesialisasi": info.get("spesialisasi", ""),
            "beban": beban,
            "tersedia": beban < KAPASITAS_TEKNISI,
            "pengalaman": int(pengalaman.get(nama, 0)),
        })
    return out


def pilih_teknisi(daftar: list[dict]) -> dict | None:
    """Beban terendah; tie-break: paling berpengalaman di wilayah pelanggan."""
    if not daftar:
        return None
    kandidat = [t for t in daftar if t["tersedia"]] or daftar
    return min(kandidat, key=lambda t: (t["beban"], -t["pengalaman"]))


# ---------- Status teknisi live ----------
def status_teknisi_live() -> list[dict]:
    """Ketersediaan teknisi dari master teknisi + tugas aktif di SQLite.

    Tidak membaca tickets_clean.csv atau ChromaDB, sehingga tidak membutuhkan
    proses Build Index. Status ini adalah estimasi berdasarkan data aplikasi.
    """
    master_map: dict[str, dict] = {}
    if TEKNISI_PATH.exists():
        tdf = pd.read_csv(TEKNISI_PATH, dtype=str).fillna("")
        for r in tdf.itertuples():
            master_map[r.nama] = {
                "kode_teknisi": r.kode_teknisi,
                "wilayah_utama": r.wilayah_utama,
                "spesialisasi": r.spesialisasi,
            }

    tugas_aktif = {
        r["teknisi"]: int(r["jumlah"])
        for r in _rows(
            "SELECT teknisi, COUNT(*) AS jumlah FROM keluhan "
            "WHERE teknisi IS NOT NULL AND TRIM(teknisi) != '' "
            "AND COALESCE(status, 'Menunggu') != 'Selesai' GROUP BY teknisi"
        )
    }

    hasil = []
    for nama, info in sorted(master_map.items()):
        beban = tugas_aktif.get(nama, 0)
        hasil.append({
            "kode_teknisi": info.get("kode_teknisi", ""),
            "nama": nama,
            "wilayah_utama": info.get("wilayah_utama", ""),
            "spesialisasi": info.get("spesialisasi", ""),
            "beban": beban,
            "tersedia": beban < KAPASITAS_TEKNISI,
            "ketersediaan": "Aktif" if beban < KAPASITAS_TEKNISI else "Tidak Aktif",
        })
    return hasil


# ---------- Customer service ----------
def seed_cs():
    """Isi tabel cs_akun dari data/customer_service.csv (password awal: cs12345)."""
    _rows("CREATE TABLE IF NOT EXISTS cs_akun("
          "username TEXT PRIMARY KEY, nama TEXT, password_hash TEXT)")
    with open(DATA / "customer_service.csv", "r", newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            _rows("INSERT INTO cs_akun (username, nama, password_hash) VALUES (?, ?, ?) "
                  "ON CONFLICT(username) DO UPDATE SET nama=excluded.nama",
                  (row.get("username") or row["nama"].lower(), row["nama"], generate_password_hash("cs12345")))


def _dalam_shift(mulai: str, selesai: str, now: datetime) -> bool:
    m, s, t = time.fromisoformat(mulai), time.fromisoformat(selesai), now.time()
    return m <= t < s if m < s else (t >= m or t < s)  # shift lewat tengah malam


def status_cs(now: datetime | None = None) -> list[dict]:
    """Hanya CS yang baru-baru ini mengirim heartbeat login yang dianggap tersedia."""
    now = now or datetime.now()
    online = cs_sedang_login(now)
    path = DATA / "customer_service.csv"
    if not path.exists():
        return []
    df = pd.read_csv(path, dtype=str).fillna("")
    antre = {r["cs"]: r["n"] for r in _rows(
        "SELECT cs, COUNT(*) n FROM keluhan WHERE cs IS NOT NULL AND status != 'Selesai' GROUP BY cs")}
    hasil = []
    for r in df.itertuples():
        sedang_login = r.nama in online
        dalam_shift = _dalam_shift(r.shift_mulai, r.shift_selesai, now)
        siap_melayani = sedang_login and r.status.strip().lower() == "tersedia" and dalam_shift
        if not sedang_login:
            keterangan = "Offline"
        elif siap_melayani:
            keterangan = "Siap melayani"
        elif r.status.strip().lower() != "tersedia":
            keterangan = "Aktif · tidak menerima tugas"
        else:
            keterangan = "Aktif · di luar shift"
        hasil.append({"nama": r.nama, "bidang": r.bidang, "beban": int(antre.get(r.nama, 0)),
                      "jam": f"{r.shift_mulai}-{r.shift_selesai}", "aktif_login": sedang_login,
                      "tersedia": siap_melayani, "keterangan": keterangan})
    return hasil


def pilih_cs(daftar: list[dict], bidang: str) -> dict | None:
    aktif = [c for c in daftar if c["tersedia"]]
    for b in (bidang, "Umum", None):  # bidang sama -> Umum -> siapa pun yang aktif
        kandidat = [c for c in aktif if b is None or c["bidang"] == b]
        if kandidat:
            return min(kandidat, key=lambda c: c["beban"])
    return None


def login_cs(username: str, password: str) -> dict | None:
    """Verifikasi akun CS di tabel cs_akun. Kembalikan {username, nama, bidang} atau None."""
    _rows("CREATE TABLE IF NOT EXISTS cs_akun("
          "username TEXT PRIMARY KEY, nama TEXT, password_hash TEXT)")
    r = _rows("SELECT username, nama, password_hash FROM cs_akun WHERE username = ?",
              ((username or "").strip().lower(),))
    if not r or not check_password_hash(r[0]["password_hash"], password or ""):
        return None
    df = pd.read_csv(DATA / "customer_service.csv", dtype=str).fillna("")
    hit = df[df["nama"] == r[0]["nama"]]
    bidang = hit.iloc[0]["bidang"] if not hit.empty else ""
    return {"username": r[0]["username"], "nama": r[0]["nama"], "bidang": bidang}


def keluhan_untuk_cs(nama_cs: str, limit: int = 100) -> list[dict]:
    """Keluhan yang ditugaskan ke satu CS (terbaru dulu)."""
    return _rows("SELECT id,waktu,nomor,nama,wilayah,isi,kategori,teknisi,cs,status,kesimpulan,berulang "
                 "FROM keluhan WHERE cs = ? ORDER BY id DESC LIMIT ?", (nama_cs, limit))



def keluhan_belum_ditangani(limit: int = 100) -> list[dict]:
    """Keluhan aktif yang belum memiliki CS penanggung jawab."""
    return _rows(
        "SELECT id,waktu,nomor,nama,wilayah,isi,kategori,teknisi,cs,status,kesimpulan,berulang "
        "FROM keluhan "
        "WHERE (cs IS NULL OR TRIM(cs)='') "
        "AND COALESCE(status,'Menunggu') != 'Selesai' "
        "ORDER BY id DESC LIMIT ?",
        (limit,)
    )

def ubah_status_keluhan(id: int, nama_cs: str, status: str) -> str:
    """Kembalikan 'ok', 'notfound', atau 'forbidden' (bukan milik CS ini)."""
    r = _rows("SELECT cs FROM keluhan WHERE id = ?", (id,))
    if not r:
        return "notfound"
    if r[0]["cs"] != nama_cs:
        return "forbidden"
    _rows("UPDATE keluhan SET status = ? WHERE id = ?", (status, id))
    return "ok"


# ---------- Keluhan ----------
def _kesimpulan(daftar: list[str]) -> str:
    try:
        import rag  # import lokal agar tidak circular
        return rag.simpulkan_berulang(daftar)
    except Exception:
        return f"Pelanggan melaporkan masalah yang sama {len(daftar)} kali: {daftar[-1]}"


def buat_keluhan(pelanggan: dict, isi: str, now: datetime | None = None) -> dict:
    now = now or datetime.now()
    teknis, bidang = klasifikasi(isi)

    mirip = cek_berulang(pelanggan["nomor"], isi)
    berulang = len(mirip) >= 2  # keluhan ini yang ketiga
    kesimpulan = None
    if berulang:
        kesimpulan = _kesimpulan(mirip + [isi])
        teknis = True

    teknisi = pilih_teknisi(status_teknisi(pelanggan["wilayah"])) if teknis else None
    cs = pilih_cs(status_cs(now), bidang) if bidang else None
    kategori = " + ".join(x for x in ("Teknis" if teknis else None, bidang) if x)
    _rows("INSERT INTO keluhan(waktu,nomor,nama,wilayah,isi,kategori,teknisi,cs,kesimpulan,berulang) "
          "VALUES(?,?,?,?,?,?,?,?,?,?)",
          (now.strftime("%Y-%m-%d %H:%M"), pelanggan["nomor"], pelanggan["nama"],
           pelanggan["wilayah"], isi, kategori,
           teknisi["nama"] if teknisi else None, cs["nama"] if cs else None,
           kesimpulan, 1 if berulang else 0))
    kode = "KLH-%04d" % _rows("SELECT MAX(id) m FROM keluhan")[0]["m"]
    hasil = {"kode": kode, "kategori": kategori,
             "teknisi": teknisi["nama"] if teknisi else None,
             "teknisi_antre": bool(teknisi and not teknisi["tersedia"]),
             "cs": cs["nama"] if cs else None, "cs_bidang": bidang,
             "butuh_teknisi": teknis, "butuh_cs": bool(bidang)}
    if berulang:
        hasil["berulang"] = True
        hasil["kesimpulan"] = kesimpulan
    return hasil


def daftar_keluhan(limit: int = 50) -> list[dict]:
    return _rows("SELECT id,waktu,nomor,nama,wilayah,isi,kategori,teknisi,cs,status,kesimpulan,berulang "
                 "FROM keluhan ORDER BY id DESC LIMIT ?", (limit,))

# ---------- CRUD keluhan untuk Customer Service ----------
def tambah_keluhan_manual(data: dict) -> int:
    now = datetime.now()
    nama = str(data.get("nama", "")).strip()[:120]
    nomor = re.sub(r"\D", "", str(data.get("nomor", "")))[:20]
    wilayah = str(data.get("wilayah", "Offline" )).strip()[:120] or "Offline"
    isi = str(data.get("isi", "")).strip()[:1000]
    teknisi = str(data.get("teknisi", "")).strip() or None
    cs = str(data.get("cs", "")).strip() or None
    status = str(data.get("status", "Menunggu"))
    if not nama or len(isi) < 5:
        raise ValueError("Nama dan isi keluhan minimal 5 karakter wajib diisi.")
    if status not in ("Menunggu", "Diproses", "Selesai"):
        raise ValueError("Status keluhan tidak valid.")
    teknis, bidang = klasifikasi(isi)
    kategori = " + ".join(x for x in ("Teknis" if teknis else None, bidang) if x) or "Umum"
    # Ensure schema/migrations, then obtain lastrowid on the same SQLite connection.
    _rows("SELECT 1")
    with closing(sqlite3.connect(DB_PATH)) as con:
        cur = con.execute("INSERT INTO keluhan(waktu,nomor,nama,wilayah,isi,kategori,teknisi,cs,status) VALUES(?,?,?,?,?,?,?,?,?)",
                          (now.strftime("%Y-%m-%d %H:%M"), nomor, nama, wilayah, isi, kategori, teknisi, cs, status))
        new_id = cur.lastrowid
        con.commit()
    return int(new_id)


def edit_keluhan(id_keluhan: int, data: dict) -> str:
    rows = _rows("SELECT id FROM keluhan WHERE id=?", (id_keluhan,))
    if not rows: return "notfound"
    nama = str(data.get("nama", "")).strip()[:120]
    nomor = re.sub(r"\D", "", str(data.get("nomor", "")))[:20]
    wilayah = str(data.get("wilayah", "Offline")).strip()[:120] or "Offline"
    isi = str(data.get("isi", "")).strip()[:1000]
    teknisi = str(data.get("teknisi", "")).strip() or None
    cs = str(data.get("cs", "")).strip() or None
    status = str(data.get("status", "Menunggu"))
    if not nama or len(isi) < 5: raise ValueError("Nama dan isi keluhan wajib diisi.")
    if status not in ("Menunggu", "Diproses", "Selesai"): raise ValueError("Status tidak valid.")
    teknis, bidang = klasifikasi(isi)
    kategori = " + ".join(x for x in ("Teknis" if teknis else None, bidang) if x) or "Umum"
    _rows("UPDATE keluhan SET nama=?,nomor=?,wilayah=?,isi=?,kategori=?,teknisi=?,cs=?,status=? WHERE id=?",
          (nama, nomor, wilayah, isi, kategori, teknisi, cs, status, id_keluhan))
    return "ok"


def hapus_keluhan(id_keluhan: int) -> str:
    rows = _rows("SELECT id FROM keluhan WHERE id=?", (id_keluhan,))
    if not rows: return "notfound"
    _rows("DELETE FROM keluhan WHERE id=?", (id_keluhan,))
    return "ok"


def daftar_customer() -> list[dict]:
    path = DATA / "customers.csv"
    if not path.exists(): return []
    return pd.read_csv(path, dtype=str).fillna("").to_dict("records")


def daftar_cs_master() -> list[dict]:
    path = DATA / "customer_service.csv"
    if not path.exists(): return []
    return pd.read_csv(path, dtype=str).fillna("").to_dict("records")



def keluhan_untuk_teknisi(nama_teknisi: str, limit: int = 100) -> list[dict]:
    return _rows("SELECT id,waktu,nama,wilayah,isi,status,kategori FROM keluhan "
                 "WHERE teknisi=? AND COALESCE(status,'Menunggu')!='Selesai' ORDER BY id DESC LIMIT ?",
                 (nama_teknisi, limit))
