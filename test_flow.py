# ===== test_flow.py =====
"""Uji alur penuh portal helpdesk. Jalankan: pytest test_flow.py -q"""
import pytest

import app as app_module
import helpdesk
import rag

NOMOR_INDIHOME = "121234567890"
NOMOR_TELEPON = "081234567890"

KELUHAN_TEKNIS = "Internet lambat dan wifi sering putus"
KELUHAN_BAYAR = "Tagihan saya double dan sudah bayar"
KELUHAN_UMUM = "Mohon informasi alamat kantor terdekat"


@pytest.fixture
def client(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "customers.csv").write_text(
        "nomor_indihome,no_telepon,nama,wilayah\n"
        f"{NOMOR_INDIHOME},{NOMOR_TELEPON},Pelanggan Uji,Palembang\n",
        encoding="utf-8",
    )
    (data / "customer_service.csv").write_text(
        "nama,bidang,shift_mulai,shift_selesai,status\n"
        "Sinta,Pembayaran,00:00,23:59:59,Tersedia\n"
        "Budi,Umum,00:00,23:59:59,Tersedia\n",
        encoding="utf-8",
    )
    (data / "teknisi.csv").write_text(
        "kode_teknisi,nama,wilayah_utama,spesialisasi,status\n"
        "T01,Andi,Palembang,Fiber,Aktif\n"
        "T02,Rudi,Palembang,Fiber,Aktif\n",
        encoding="utf-8",
    )

    # database & file data sementara
    monkeypatch.setattr(helpdesk, "DATA", data)
    monkeypatch.setattr(helpdesk, "DB_PATH", data / "helpdesk.db")
    monkeypatch.setattr(helpdesk, "TEKNISI_PATH", data / "teknisi.csv")
    monkeypatch.setattr(helpdesk, "load_clean", lambda: None)
    # tanpa panggilan LLM
    monkeypatch.setattr(
        rag, "simpulkan_berulang",
        lambda daftar: f"Kesimpulan uji dari {len(daftar)} keluhan", raising=False,
    )

    helpdesk.seed_cs()  # akun CS: username = nama huruf kecil, password cs12345
    app_module.app.config.update(TESTING=True)
    return app_module.app.test_client()


def login_pelanggan(c, nomor=NOMOR_INDIHOME):
    return c.post("/pelanggan/login", json={"nomor": nomor})


def kirim(c, isi):
    r = c.post("/api/pelanggan/keluhan", json={"keluhan": isi})
    assert r.status_code == 200, r.get_data(as_text=True)
    return r.get_json()


def login_cs(c, username="sinta", password="cs12345"):
    return c.post("/cs", json={"username": username, "password": password})


# (1) login pelanggan pakai nomor IndiHome
def test_login_nomor_indihome(client):
    r = login_pelanggan(client, NOMOR_INDIHOME)
    assert r.status_code == 200 and r.get_json()["ok"] is True
    assert client.get("/api/pelanggan/node").status_code == 200


def test_login_nomor_tidak_terdaftar(client):
    assert login_pelanggan(client, "129999999999").status_code == 401
    assert login_pelanggan(client, "123").status_code == 400


# (2) login pelanggan pakai nomor telepon
def test_login_nomor_telepon(client):
    r = login_pelanggan(client, NOMOR_TELEPON)
    assert r.status_code == 200 and r.get_json()["ok"] is True
    assert client.get("/api/pelanggan/node").status_code == 200


# (3) login CS benar dan salah
def test_login_cs(client):
    ok = login_cs(client, "sinta", "cs12345")
    assert ok.status_code == 200 and ok.get_json()["status"] == "success"

    c2 = app_module.app.test_client()
    assert login_cs(c2, "sinta", "salah").status_code == 401
    assert login_cs(c2, "tidakada", "cs12345").status_code == 401
    assert c2.get("/api/cs/keluhan").status_code == 401


# (4) kirim keluhan -> teknisi atau CS terpilih
def test_keluhan_memilih_teknisi_atau_cs(client):
    login_pelanggan(client)

    teknis = kirim(client, KELUHAN_TEKNIS)
    assert teknis["butuh_teknisi"] is True
    assert teknis["teknisi"] in ("Andi", "Rudi")

    bayar = kirim(client, KELUHAN_BAYAR)
    assert bayar["cs"] == "Sinta"
    assert bayar["teknisi"] is None

    assert teknis["teknisi"] or teknis["cs"]
    assert bayar["teknisi"] or bayar["cs"]


# (5) keluhan sama 3 kali -> berulang + kesimpulan
def test_keluhan_berulang(client):
    login_pelanggan(client)

    pertama = kirim(client, KELUHAN_TEKNIS)
    kedua = kirim(client, KELUHAN_TEKNIS)
    assert not pertama.get("berulang")
    assert not kedua.get("berulang")

    ketiga = kirim(client, KELUHAN_TEKNIS)
    assert ketiga["berulang"] is True
    assert ketiga["kesimpulan"]
    assert "Kesimpulan uji" in ketiga["kesimpulan"]
    assert ketiga["teknisi"] is not None  # berulang memaksa butuh teknisi

    terbaru = helpdesk.daftar_keluhan()[0]
    assert terbaru["berulang"] == 1
    assert terbaru["kesimpulan"]


# (6) CS hanya melihat keluhan miliknya
def test_cs_hanya_lihat_keluhan_sendiri(client):
    login_pelanggan(client)
    kirim(client, KELUHAN_BAYAR)  # -> Sinta (Pembayaran)
    kirim(client, KELUHAN_UMUM)   # -> Budi (Umum)

    semua = helpdesk.daftar_keluhan()
    assert {k["cs"] for k in semua} == {"Sinta", "Budi"}

    cs_client = app_module.app.test_client()
    assert login_cs(cs_client, "sinta", "cs12345").status_code == 200
    r = cs_client.get("/api/cs/keluhan")
    assert r.status_code == 200
    data = r.get_json()
    assert len(data) == 1
    assert all(k["cs"] == "Sinta" for k in data)
    assert KELUHAN_UMUM not in [k["isi"] for k in data]

    # tidak boleh mengubah status keluhan milik CS lain
    milik_budi = next(k for k in semua if k["cs"] == "Budi")
    r = cs_client.post(f"/api/cs/keluhan/{milik_budi['id']}/status", json={"status": "Selesai"})
    assert r.status_code == 403

    milik_sinta = data[0]
    r = cs_client.post(f"/api/cs/keluhan/{milik_sinta['id']}/status", json={"status": "Selesai"})
    assert r.status_code == 200