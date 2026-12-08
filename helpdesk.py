"""Portal pelanggan: login nomor IndiHome, klasifikasi keluhan, routing ke teknisi / CS."""
import re
import sqlite3
from contextlib import closing
from datetime import datetime, time
from pathlib import Path

import pandas as pd

from ingest import load_clean

DATA = Path(__file__).parent / "data"
DB_PATH = DATA / "helpdesk.db"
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


def _rows(sql: str, args=()) -> list[dict]:
    DATA.mkdir(exist_ok=True)
    with closing(sqlite3.connect(DB_PATH)) as con:
        con.row_factory = sqlite3.Row
        con.execute("""CREATE TABLE IF NOT EXISTS keluhan(
            id INTEGER PRIMARY KEY AUTOINCREMENT, waktu TEXT, nomor TEXT, nama TEXT,
            wilayah TEXT, isi TEXT, kategori TEXT, teknisi TEXT, cs TEXT,
            status TEXT DEFAULT 'Menunggu')""")
        cur = con.execute(sql, args)
        rows = [dict(r) for r in cur.fetchall()]
        con.commit()
        return rows


def cari_pelanggan(nomor: str) -> dict | None:
    """Cocokkan nomor IndiHome dengan data/customers.csv."""
    df = pd.read_csv(DATA / "customers.csv", dtype=str).fillna("")
    hit = df[df["nomor_indihome"] == nomor]
    if hit.empty:
        return None
    r = hit.iloc[0]
    return {"nomor": r["nomor_indihome"], "nama": r["nama"], "wilayah": r["wilayah"]}


def klasifikasi(teks: str) -> tuple[bool, str | None]:
    """(butuh_teknisi, bidang_cs). Keluhan campuran bisa dua-duanya."""
    t = teks.lower()
    cocok = lambda kws: any(re.search(r"\b" + re.escape(k), t) for k in kws)
    teknis = cocok(KATA_TEKNIS)
    bidang = next((b for b, k in KATA_BIDANG.items() if cocok(k)), None)
    if not teknis and not bidang:
        bidang = "Umum"
    return teknis, bidang


# ---------- Teknisi ----------
def status_teknisi(wilayah: str | None = None) -> list[dict]:
    df = load_clean()
    if df is None:
        return []
    df = df[df["teknisi"] != ""]
    proses = df[df["status"] == "Dalam Proses"].groupby("teknisi").size()
    antre = {r["teknisi"]: r["n"] for r in _rows(
        "SELECT teknisi, COUNT(*) n FROM keluhan "
        "WHERE teknisi IS NOT NULL AND status != 'Selesai' GROUP BY teknisi")}
    pengalaman = df[df["wilayah"] == wilayah].groupby("teknisi").size() if wilayah else {}
    out = []
    for nama in sorted(df["teknisi"].unique()):
        beban = int(proses.get(nama, 0)) + int(antre.get(nama, 0))
        out.append({"nama": nama, "beban": beban, "tersedia": beban < KAPASITAS_TEKNISI,
                    "pengalaman": int(pengalaman.get(nama, 0))})
    return out


def pilih_teknisi(daftar: list[dict]) -> dict | None:
    """Beban terendah; tie-break: paling berpengalaman di wilayah pelanggan."""
    if not daftar:
        return None
    kandidat = [t for t in daftar if t["tersedia"]] or daftar
    return min(kandidat, key=lambda t: (t["beban"], -t["pengalaman"]))


# ---------- Customer service ----------
def _dalam_shift(mulai: str, selesai: str, now: datetime) -> bool:
    m, s, t = time.fromisoformat(mulai), time.fromisoformat(selesai), now.time()
    return m <= t < s if m < s else (t >= m or t < s)  # shift lewat tengah malam


def status_cs(now: datetime | None = None) -> list[dict]:
    now = now or datetime.now()
    df = pd.read_csv(DATA / "customer_service.csv", dtype=str).fillna("")
    antre = {r["cs"]: r["n"] for r in _rows(
        "SELECT cs, COUNT(*) n FROM keluhan WHERE cs IS NOT NULL AND status != 'Selesai' GROUP BY cs")}
    return [{"nama": r.nama, "bidang": r.bidang, "beban": int(antre.get(r.nama, 0)),
             "jam": f"{r.shift_mulai}-{r.shift_selesai}",
             "tersedia": r.status == "Tersedia" and _dalam_shift(r.shift_mulai, r.shift_selesai, now)}
            for r in df.itertuples()]


def pilih_cs(daftar: list[dict], bidang: str) -> dict | None:
    aktif = [c for c in daftar if c["tersedia"]]
    for b in (bidang, "Umum", None):  # bidang sama -> Umum -> siapa pun yang aktif
        kandidat = [c for c in aktif if b is None or c["bidang"] == b]
        if kandidat:
            return min(kandidat, key=lambda c: c["beban"])
    return None


# ---------- Keluhan ----------
def buat_keluhan(pelanggan: dict, isi: str, now: datetime | None = None) -> dict:
    now = now or datetime.now()
    teknis, bidang = klasifikasi(isi)
    teknisi = pilih_teknisi(status_teknisi(pelanggan["wilayah"])) if teknis else None
    cs = pilih_cs(status_cs(now), bidang) if bidang else None
    kategori = " + ".join(x for x in ("Teknis" if teknis else None, bidang) if x)
    _rows("INSERT INTO keluhan(waktu,nomor,nama,wilayah,isi,kategori,teknisi,cs) VALUES(?,?,?,?,?,?,?,?)",
          (now.strftime("%Y-%m-%d %H:%M"), pelanggan["nomor"], pelanggan["nama"],
           pelanggan["wilayah"], isi, kategori,
           teknisi["nama"] if teknisi else None, cs["nama"] if cs else None))
    kode = "KLH-%04d" % _rows("SELECT MAX(id) m FROM keluhan")[0]["m"]
    return {"kode": kode, "kategori": kategori,
            "teknisi": teknisi["nama"] if teknisi else None,
            "teknisi_antre": bool(teknisi and not teknisi["tersedia"]),
            "cs": cs["nama"] if cs else None, "cs_bidang": bidang,
            "butuh_teknisi": teknis, "butuh_cs": bool(bidang)}


def daftar_keluhan(limit: int = 50) -> list[dict]:
    return _rows("SELECT id,waktu,nomor,nama,wilayah,isi,kategori,teknisi,cs,status "
                 "FROM keluhan ORDER BY id DESC LIMIT ?", (limit,))

TEKNISI_PATH = DATA / "teknisi.csv"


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
                "status_master": r.status,
            }

    semua_nama = sorted(set(master_map.keys()) | set(df["teknisi"].unique()))
    out = []
    for nama in semua_nama:
        info = master_map.get(nama, {})
        beban = int(proses.get(nama, 0)) + int(antre.get(nama, 0))
        aktif_master = info.get("status_master", "Aktif") == "Aktif"
        out.append({
            "kode_teknisi": info.get("kode_teknisi", ""),
            "nama": nama,
            "wilayah_utama": info.get("wilayah_utama", ""),
            "spesialisasi": info.get("spesialisasi", ""),
            "beban": beban,
            "tersedia": aktif_master and (beban < KAPASITAS_TEKNISI),
            "pengalaman": int(pengalaman.get(nama, 0)),
        })
    return out