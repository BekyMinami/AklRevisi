"""Statistik dari DataFrame tiket (pandas). Tidak memakai LLM."""
import pandas as pd

STATUS_KERJA = "Dalam Proses"
STATUS_TUNDA = ("Pending", "Eskalasi")
STATUS_SELESAI = "Selesai"


def tabel_teknisi(df: pd.DataFrame) -> pd.DataFrame:
    """Satu baris per teknisi: jumlah tiket per status."""
    t = pd.crosstab(df["teknisi"], df["status"])
    for s in (STATUS_KERJA, *STATUS_TUNDA, STATUS_SELESAI):
        if s not in t:
            t[s] = 0
    t["Tertunda"] = t[list(STATUS_TUNDA)].sum(axis=1)
    t["Total"] = t[[STATUS_KERJA, "Tertunda", STATUS_SELESAI]].sum(axis=1)
    t["Kondisi"] = t[STATUS_KERJA].map(
        lambda n: "Sedang bekerja" if n > 0 else "Tidak sedang bekerja")
    return t[["Kondisi", STATUS_KERJA, "Tertunda", STATUS_SELESAI, "Total"]].reset_index()


def tiket_aktif(df: pd.DataFrame, teknisi: str) -> pd.DataFrame:
    """Tiket yang belum selesai milik satu teknisi."""
    m = (df["teknisi"] == teknisi) & (df["status"] != STATUS_SELESAI)
    return df.loc[m, ["ticket_id", "tanggal", "wilayah", "jenis_gangguan", "status"]]