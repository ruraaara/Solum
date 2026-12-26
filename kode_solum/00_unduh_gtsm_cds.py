import argparse
import json
import logging
import shutil
import sys
import time
import traceback
import zipfile
from pathlib import Path

DATASET = "sis-water-level-change-indicators-cmip6"
PENANDA = "_SELESAI.json"

VAR_EKSTREM = ["total_water_level", "surge_level"]
VAR_PASUT = ["mean_sea_level", "highest_astronomical_tide", "tidal_range"]

PERIODE_ULANG = ["1_year", "2_year", "5_year", "10_year",
                 "25_year", "50_year", "75_year", "100_year"]
PERSENTIL = ["5th", "10th", "25th", "50th", "75th", "90th", "95th"]

STAT_ENSEMBEL = ["ensemble_mean", "ensemble_median", "ensemble_standard_deviation"]
STAT_ENSEMBEL_PERUBAHAN = ["positive_ensemble_counts", "negative_ensemble_counts"]

SEMUA_CI = ["best_fit", "low_bound_confidence_interval", "high_bound_confidence_interval"]

PERIODE_NILAI = {"historical": ["1985_2014", "1951_1980"], "future": ["2021_2050"]}
PERIODE_PERUBAHAN = {"future": ["2021_2050"], "historical": ["1951_1980"]}

def buat_daftar_tugas():
    tugas = []

    def tambah(grup, nama, req, pecah=None):
        tugas.append({"grup": grup, "nama": nama, "request": req, "pecah": pecah})

    for exp in ["historical", "future"]:
        for per in PERIODE_NILAI[exp]:
            for var in VAR_EKSTREM:
                for ens in STAT_ENSEMBEL:
                    dasar = {
                        "variable": [var],
                        "derived_variable": ["absolute_value"],
                        "product_type": ["multi_model_ensemble"],
                        "multi_model_ensemble_statistic": [ens],
                        "experiment": [exp],
                        "period": [per],
                    }
                    tambah("1_ensembel_nilai",
                           f"{var}__{ens}__{exp}__{per}__periode_ulang",
                           dict(dasar, statistic=list(PERIODE_ULANG),
                                confidence_interval=["best_fit"]),
                           pecah="statistic")
                    tambah("1_ensembel_nilai",
                           f"{var}__{ens}__{exp}__{per}__persentil",
                           dict(dasar, statistic=list(PERSENTIL)),
                           pecah="statistic")

    for var in VAR_EKSTREM:
        dasar = {
            "variable": [var],
            "derived_variable": ["absolute_value"],
            "product_type": ["reanalysis"],
            "period": ["1985_2014"],
        }
        tambah("2_reanalisis_1985_2014",
               f"{var}__reanalisis__1985_2014__periode_ulang_ci",
               dict(dasar, statistic=list(PERIODE_ULANG),
                    confidence_interval=list(SEMUA_CI)),
               pecah="statistic")
        tambah("2_reanalisis_1985_2014",
               f"{var}__reanalisis__1985_2014__persentil",
               dict(dasar, statistic=list(PERSENTIL)),
               pecah="statistic")

    for var in VAR_PASUT:
        for exp in ["historical", "future"]:
            for per in PERIODE_NILAI[exp]:
                tambah("3_pasut",
                       f"{var}__absolute_value__{exp}__{per}",
                       {"variable": [var], "derived_variable": ["absolute_value"],
                        "experiment": [exp], "period": [per]})
        for exp in ["future", "historical"]:
            for per in PERIODE_PERUBAHAN[exp]:
                tambah("3_pasut",
                       f"{var}__absolute_change__{exp}__{per}",
                       {"variable": [var], "derived_variable": ["absolute_change"],
                        "experiment": [exp], "period": [per]})

    for exp in ["future", "historical"]:
        for per in PERIODE_PERUBAHAN[exp]:
            for var in VAR_EKSTREM:
                for ens in STAT_ENSEMBEL_PERUBAHAN:
                    dasar = {
                        "variable": [var],
                        "derived_variable": ["absolute_change"],
                        "product_type": ["multi_model_ensemble"],
                        "multi_model_ensemble_statistic": [ens],
                        "experiment": [exp],
                        "period": [per],
                    }
                    tambah("4_ensembel_perubahan",
                           f"{var}__{ens}__{exp}__{per}__periode_ulang",
                           dict(dasar, statistic=list(PERIODE_ULANG),
                                confidence_interval=["best_fit"]),
                           pecah="statistic")
                    tambah("4_ensembel_perubahan",
                           f"{var}__{ens}__{exp}__{per}__persentil",
                           dict(dasar, statistic=list(PERSENTIL)),
                           pecah="statistic")
    return tugas

log = logging.getLogger("unduh_gtsm")

def siapkan_log(folder_keluar):
    folder_keluar.mkdir(parents=True, exist_ok=True)
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s  %(message)s", "%Y-%m-%d %H:%M:%S")
    h1 = logging.StreamHandler(sys.stdout)
    h1.setFormatter(fmt)
    h2 = logging.FileHandler(folder_keluar / "log_unduh.txt", encoding="utf-8")
    h2.setFormatter(fmt)
    log.addHandler(h1)
    log.addHandler(h2)

def ambil_biaya(client, request):
    try:
        hasil = client.client.estimate_costs(DATASET, request)
    except Exception as e:
        log.info(f"   (cek biaya gagal, lanjut tanpa cek: {str(e).splitlines()[0][:150]})")
        return None, None

    def cari(d, kunci):
        if isinstance(d, dict):
            if kunci in d and isinstance(d[kunci], (int, float)):
                return d[kunci]
            for v in d.values():
                r = cari(v, kunci)
                if r is not None:
                    return r
        elif isinstance(d, list):
            for v in d:
                r = cari(v, kunci)
                if r is not None:
                    return r
        return None

    return cari(hasil, "cost"), cari(hasil, "limit")

def kemahalan(pesan):
    p = pesan.lower()
    return ("too large" in p) or ("cost" in p and "limit" in p)

def error_fatal(pesan):
    p = pesan.lower()
    if "licen" in p:
        return ("Lisensi dataset belum diterima. Buka halaman dataset di CDS, tab Download, "
                "gulir ke bawah, klik 'Accept' pada Terms of use, lalu jalankan lagi.")
    if "401" in p or "unauthor" in p or "authentication" in p or "invalid api key" in p:
        return ("Kunci API ditolak. Cek isi ~/.cdsapirc (url dan key) sesuai halaman "
                "profil CDS kamu.")
    return None

def bongkar(file_unduhan, folder_tujuan, nama):
    with open(file_unduhan, "rb") as f:
        kepala = f.read(8)
    if kepala[:2] == b"PK":
        with zipfile.ZipFile(file_unduhan) as z:
            z.extractall(folder_tujuan)
            daftar = z.namelist()
        file_unduhan.unlink()
        return daftar
    if kepala[:4] == b"\x89HDF" or kepala[:3] == b"CDF":
        tujuan = folder_tujuan / f"{nama}.nc"
        shutil.move(str(file_unduhan), str(tujuan))
        return [tujuan.name]
    tujuan = folder_tujuan / f"{nama}.unduhan"
    shutil.move(str(file_unduhan), str(tujuan))
    return [tujuan.name]

class Fatal(Exception):
    pass

def jalankan_satu(client, tugas, folder, opsi, boleh_pecah=True):
    folder.mkdir(parents=True, exist_ok=True)
    if (folder / PENANDA).exists():
        log.info("   sudah ada, dilewati")
        return True

    req = tugas["request"]
    bisa_dipecah = boleh_pecah and tugas.get("pecah") and len(req.get(tugas["pecah"], [])) > 1

    if not opsi.tanpa_cek_biaya:
        biaya, batas = ambil_biaya(client, req)
        if biaya is not None:
            log.info(f"   biaya {biaya:g} (batas {batas if batas is not None else '?'})")
            if batas is not None and biaya > batas:
                if bisa_dipecah:
                    log.info("   kemahalan, dipecah per statistik")
                    return jalankan_pecahan(client, tugas, folder, opsi)
                log.info("   kemahalan dan tidak bisa dipecah lagi, dilewati")
                return False

    for percobaan in range(1, opsi.coba + 1):
        sementara = folder / "_sedang_diunduh.part"
        try:
            t0 = time.time()
            client.retrieve(DATASET, req, str(sementara))
            daftar = bongkar(sementara, folder, tugas["nama"])
            with open(folder / PENANDA, "w", encoding="utf-8") as f:
                json.dump({"dataset": DATASET, "request": req, "file": daftar,
                           "selesai": time.strftime("%Y-%m-%d %H:%M:%S")},
                          f, indent=2, ensure_ascii=False)
            log.info(f"   BERHASIL ({time.time() - t0:.0f} dtk): {', '.join(daftar)[:200]}")
            return True
        except KeyboardInterrupt:
            raise
        except Exception as e:
            pesan = str(e)
            if sementara.exists():
                sementara.unlink()
            fatal = error_fatal(pesan)
            if fatal:
                log.info(f"   ERROR: {pesan.splitlines()[0][:300]}")
                raise Fatal(fatal)
            if kemahalan(pesan) and bisa_dipecah:
                log.info("   CDS bilang kemahalan, dipecah per statistik")
                return jalankan_pecahan(client, tugas, folder, opsi)
            log.info(f"   gagal (percobaan {percobaan}/{opsi.coba}): "
                     f"{pesan.strip().splitlines()[-1][:300] if pesan.strip() else type(e).__name__}")
            if opsi.debug:
                log.info(traceback.format_exc())
            if percobaan < opsi.coba:
                tunggu = min(60 * 2 ** (percobaan - 1), 900)
                log.info(f"   coba lagi {tunggu} detik lagi...")
                time.sleep(tunggu)
    return False

def jalankan_pecahan(client, tugas, folder, opsi):
    kunci = tugas["pecah"]
    semua_ok = True
    for nilai in tugas["request"][kunci]:
        sub = {"nama": f"{tugas['nama']}__{nilai}",
               "request": dict(tugas["request"], **{kunci: [nilai]}),
               "pecah": None}
        log.info(f"   - bagian {kunci}={nilai}")
        ok = jalankan_satu(client, sub, folder / nilai, opsi, boleh_pecah=False)
        semua_ok = semua_ok and ok
        time.sleep(opsi.jeda)
    if semua_ok:
        with open(folder / PENANDA, "w", encoding="utf-8") as f:
            json.dump({"dataset": DATASET, "request": tugas["request"],
                       "catatan": f"dipecah per {kunci}, lihat subfolder",
                       "selesai": time.strftime("%Y-%m-%d %H:%M:%S")},
                      f, indent=2, ensure_ascii=False)
    return semua_ok

def main():
    ap = argparse.ArgumentParser(description="Unduh indikator GTSM (CDS) sedikit-sedikit.")
    ap.add_argument("--keluar", default="data_gtsm_cds",
                    help="folder hasil unduhan (bawaan: data_gtsm_cds)")
    ap.add_argument("--dry-run", action="store_true",
                    help="hanya tampilkan daftar permintaan, tidak mengunduh")
    ap.add_argument("--cek-biaya", action="store_true",
                    help="hanya tanya biaya tiap permintaan ke CDS, tidak mengunduh")
    ap.add_argument("--tanpa-cek-biaya", action="store_true",
                    help="langsung kirim permintaan tanpa cek biaya dulu")
    ap.add_argument("--grup", nargs="*",
                    help="hanya grup tertentu, mis. --grup 1_ensembel_nilai 3_pasut")
    ap.add_argument("--coba", type=int, default=4,
                    help="jumlah percobaan per permintaan (bawaan 4)")
    ap.add_argument("--putaran", type=int, default=2,
                    help="berapa kali mengulang yang gagal setelah satu putaran (bawaan 2)")
    ap.add_argument("--jeda", type=float, default=3,
                    help="jeda detik antar permintaan (bawaan 3)")
    ap.add_argument("--debug", action="store_true", help="tampilkan detail error")
    opsi = ap.parse_args()

    folder_keluar = Path(opsi.keluar).resolve()
    siapkan_log(folder_keluar)

    tugas = buat_daftar_tugas()
    if opsi.grup:
        tugas = [t for t in tugas if t["grup"] in opsi.grup]
    log.info(f"Dataset: {DATASET}")
    log.info(f"Folder hasil: {folder_keluar}")
    log.info(f"Jumlah permintaan: {len(tugas)}")

    if opsi.dry_run:
        for i, t in enumerate(tugas, 1):
            log.info(f"[{i}/{len(tugas)}] {t['grup']}/{t['nama']}")
            log.info("    " + json.dumps(t["request"]))
        return

    try:
        import cdsapi
    except ImportError:
        log.info("Modul cdsapi belum terpasang. Jalankan:  pip install \"cdsapi>=0.7.7\"")
        sys.exit(1)

    client = cdsapi.Client(quiet=True, progress=False, retry_max=30, sleep_max=60)
    if not hasattr(client, "client"):
        log.info("Versi cdsapi terlalu lama atau ~/.cdsapirc masih format lama (ada 'UID:').")
        log.info("Jalankan: pip install -U cdsapi, dan isi key dengan token baru dari CDS.")
        sys.exit(1)

    if opsi.cek_biaya:
        for i, t in enumerate(tugas, 1):
            biaya, batas = ambil_biaya(client, t["request"])
            log.info(f"[{i}/{len(tugas)}] {t['nama']}: biaya={biaya} batas={batas}")
        return

    sisa = list(tugas)
    for putaran in range(1, opsi.putaran + 1):
        if not sisa:
            break
        log.info(f"===== Putaran {putaran}: {len(sisa)} permintaan =====")
        gagal = []
        for i, t in enumerate(sisa, 1):
            log.info(f"[{i}/{len(sisa)}] {t['grup']}/{t['nama']}")
            try:
                ok = jalankan_satu(client, t, folder_keluar / t["grup"] / t["nama"], opsi)
            except Fatal as e:
                log.info(f"BERHENTI: {e}")
                sys.exit(2)
            except KeyboardInterrupt:
                log.info("Dihentikan. Jalankan perintah yang sama lagi untuk melanjutkan.")
                sys.exit(130)
            if not ok:
                gagal.append(t)
            time.sleep(opsi.jeda)
        sisa = gagal

    with open(folder_keluar / "gagal.json", "w", encoding="utf-8") as f:
        json.dump([{"grup": t["grup"], "nama": t["nama"], "request": t["request"]}
                   for t in sisa], f, indent=2, ensure_ascii=False)
    log.info("===== SELESAI =====")
    log.info(f"Berhasil: {len(tugas) - len(sisa)} dari {len(tugas)}")
    if sisa:
        log.info(f"Masih gagal: {len(sisa)} (daftar di gagal.json). "
                 "Jalankan lagi perintah yang sama nanti untuk mencoba ulang.")

if __name__ == "__main__":
    main()
