"""MC1 perekam memecoin Solana + paper F0. Subproject 2 (tanpa Hyperliquid). Repo publik xiaowen90/memecoin-desk, workflow mc1-rekam.yml, tiap 15 menit.

Tujuan: membangun data maju yang bebas survivorship bias untuk (a) menyaring calon pemenang dan
(b) mencari smart wallet (pembeli awal koin yang kemudian naik berlipat).
- Temukan pool baru/trending di Solana (GeckoTerminal; termasuk pump.fun, meteora).
- Untuk token yang punya daya tarik saat masih muda: simpan trade awal beserta alamat wallet (GeckoTerminal trades).
- Lacak harga/fdv/likuiditas tiap token sampai umur 7 hari (Dexscreener, jadwal makin jarang saat token menua).
- Hasil per token: harga saat pertama terlihat, harga tertinggi sesudahnya (kelipatan maks), harga di +1j/+6j/+24j/+3h/+7h.
- Paper F0 (arsip #35): beli virtual saat filter terpenuhi, exit bertahap. TANPA order nyata (aturan keras 1).
Tanpa look-ahead: keputusan paper hanya memakai snapshot saat itu; label pemenang dihitung sesudahnya.
State disimpan di cache Actions (memecoin/state/), token yang sudah final (umur > 7 hari) diekspor ke memecoin/data/.
"""
import csv, datetime as dt, gzip, json, os, pathlib, time, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
CFG = json.loads((ROOT / "config" / "mc1.json").read_text())
STATE = ROOT / "state"
DATA = ROOT / "data"
HASIL = ROOT / "hasil"
GT = "https://api.geckoterminal.com/api/v2/networks/solana"
DS = "https://api.dexscreener.com/tokens/v1/solana/"
H = {"User-Agent": "Mozilla/5.0 (trading-desk research)", "Accept": "application/json"}
NOW = time.time()
_last_gt = [0.0]
STAT = {"panggilan_gt": 0, "panggilan_ds": 0, "gagal": 0}


def get(url, gt=False):
    if gt:  # batas GeckoTerminal gratis ±30 panggilan/menit
        wait = 4.0 - (time.time() - _last_gt[0])
        if wait > 0:
            time.sleep(wait)
        _last_gt[0] = time.time()
        STAT["panggilan_gt"] += 1
    else:
        STAT["panggilan_ds"] += 1
    for coba in range(3):
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers=H), timeout=25)
            return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(15 * (coba + 1))
                continue
            break
        except Exception:
            time.sleep(3)
    STAT["gagal"] += 1
    return None


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load(nama, default):
    p = STATE / nama
    if p.exists():
        return json.loads(gzip.decompress(p.read_bytes()))
    return default


def save(nama, obj):
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / nama).write_bytes(gzip.compress(json.dumps(obj, separators=(",", ":")).encode()))


# ---------- 1. temukan pool ----------
def dari_gt_pool(p):
    a = p["attributes"]
    rel = p.get("relationships", {})
    mint = rel.get("base_token", {}).get("data", {}).get("id", "").split("_", 1)[-1]
    tx = a.get("transactions", {}) or {}
    vol = a.get("volume_usd", {}) or {}
    created = a.get("pool_created_at")
    c_ts = dt.datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp() if created else None
    return {
        "mint": mint, "pool": a.get("address"), "nama": a.get("name"),
        "dex": rel.get("dex", {}).get("data", {}).get("id"),
        "dibuat": c_ts, "harga": f(a.get("base_token_price_usd")),
        "fdv": f(a.get("fdv_usd")), "likuiditas": f(a.get("reserve_in_usd")),
        "vol_1j": f(vol.get("h1")), "vol_24j": f(vol.get("h24")),
        "beli_1j": (tx.get("h1") or {}).get("buys"), "jual_1j": (tx.get("h1") or {}).get("sells"),
        "pembeli_1j": (tx.get("h1") or {}).get("buyers"), "beli_5m": (tx.get("m5") or {}).get("buys"),
    }


def temukan():
    pools = {}
    c = CFG["temukan"]
    for jenis, n in (("new_pools", c["gt_new_pages"]), ("trending_pools", c["gt_trending_pages"])):
        for page in range(1, n + 1):
            j = get(f"{GT}/{jenis}?page={page}&include=base_token,dex", gt=True)
            if not j or not j.get("data"):
                break
            for p in j["data"]:
                d = dari_gt_pool(p)
                if d["mint"] and d["mint"] != "So11111111111111111111111111111111111111112":
                    d["sumber"] = jenis
                    pools.setdefault(d["mint"], d)
    # Sejak ±2 Des 2026 GeckoTerminal sering mengirim fdv_usd kosong untuk pool baru -> isi dari Dexscreener
    kosong = [m for m, d in pools.items() if not d.get("fdv")]
    if kosong:
        ds = snapshot(kosong)
        for m in kosong:
            s = ds.get(m)
            if s and s.get("fdv"):
                d = pools[m]
                d["fdv"], d["fdv_dari_ds"] = s["fdv"], 1
                if not d.get("harga"):
                    d["harga"] = s.get("harga")
                if not d.get("likuiditas"):
                    d["likuiditas"] = s.get("likuiditas")
                for k in ("vol_24j", "vol_1j", "beli_1j", "jual_1j"):
                    if d.get(k) is None:
                        d[k] = s.get(k)
        STAT["fdv_kosong_gt"] = len(kosong)
        STAT["fdv_diisi_ds"] = sum(1 for m in kosong if pools[m].get("fdv_dari_ds"))
    return pools


# ---------- 2. trade awal (alamat wallet) ----------
def rekam_trade(tok):
    j = get(f"{GT}/pools/{tok['pool']}/trades", gt=True)
    if not j or "data" not in j:
        return None
    out = []
    for t in j["data"]:
        a = t["attributes"]
        ts = dt.datetime.fromisoformat(a["block_timestamp"].replace("Z", "+00:00")).timestamp()
        out.append([int(ts), a.get("tx_from_address"), a.get("kind"), round(f(a.get("volume_in_usd")) or 0, 2),
                    f(a.get("price_to_in_usd") if a.get("kind") == "buy" else a.get("price_from_in_usd")), a.get("tx_hash")])
    out.sort()
    return out


# ---------- 3. snapshot harga ----------
def snapshot(mints):
    hasil = {}
    for i in range(0, len(mints), 30):
        batch = mints[i:i + 30]
        j = get(DS + ",".join(batch))
        if j is None:
            continue
        for pr in j:
            m = pr.get("baseToken", {}).get("address")
            if m not in batch:
                continue
            liq = f((pr.get("liquidity") or {}).get("usd")) or 0
            q = ((pr.get("quoteToken") or {}).get("symbol") or "").upper()
            utama = q in QUOTE_UTAMA
            if m in hasil and (hasil[m]["_utama"], hasil[m]["likuiditas"]) >= (utama, liq):
                continue  # utamakan pair ber-quote SOL/USDC/USDT, lalu likuiditas terbesar
            hasil[m] = {"_utama": utama, "quote": q, "harga": f(pr.get("priceUsd")), "fdv": f(pr.get("fdv") or pr.get("marketCap")),
                        "likuiditas": liq, "vol_24j": f((pr.get("volume") or {}).get("h24")),
                        "vol_1j": f((pr.get("volume") or {}).get("h1")),
                        "beli_1j": ((pr.get("txns") or {}).get("h1") or {}).get("buys"),
                        "jual_1j": ((pr.get("txns") or {}).get("h1") or {}).get("sells"), "dex": pr.get("dexId")}
        time.sleep(0.25)
    return hasil


QUOTE_UTAMA = {"SOL", "WSOL", "USDC", "USDT"}
# Saringan kewajaran (30 Nov 2026): snapshot dengan FDV/likuiditas atau lonjakan harga yang mustahil
# (mis. LAMBDOGE FDV $21 miliar dari pair salah) tidak dipakai untuk harga maks, checkpoint, maupun paper.
WAJAR = {"fdv_per_liq_maks": 1000, "fdv_maks_usd": 5e9, "lonjakan_maks_per_snapshot": 1000,
         # v2 (3 Des 2026): suplai tersirat (fdv/harga) tiap snapshot harus cocok (< 2x) dengan median snapshot sebelumnya;
         # token dengan FDV awal > $50 jt pada umur < 60 menit tidak dilacak (ATX $3,29 miliar pada 0,9 menit).
         "suplai_selisih_maks": 2.0, "fdv_awal_maks_usd": 50e6, "fdv_awal_umur_menit": 60}


def median(x):
    x = sorted(x)
    return x[len(x) // 2] if x else None


def suplai_cocok(t, s):
    """Kembalikan True bila suplai tersirat snapshot cocok dengan median suplai snapshot Dexscreener sebelumnya."""
    fdv, h = s.get("fdv") or 0, s.get("harga") or 0
    if fdv <= 0 or h <= 0:
        return True  # tidak bisa dicek
    ref = median(t.get("sup_ds") or [])
    if ref is None:
        return True
    r = (fdv / h) / ref
    return 1 / WAJAR["suplai_selisih_maks"] < r < WAJAR["suplai_selisih_maks"]


def wajar(t, s):
    fdv, liq, h = s.get("fdv") or 0, s.get("likuiditas") or 0, s.get("harga")
    if not h or h <= 0:
        return False
    if fdv > WAJAR["fdv_maks_usd"]:
        return False
    if liq > 0 and fdv / liq > WAJAR["fdv_per_liq_maks"]:
        return False
    ref = t.get("harga_akhir") or t.get("harga0_ds")
    if ref and h / ref > WAJAR["lonjakan_maks_per_snapshot"]:
        return False
    if not suplai_cocok(t, s):
        t["snap_tak_cocok"] = t.get("snap_tak_cocok", 0) + 1
        return False
    return True


def label(t):
    """Label kelipatan dari rasio FDV (Dexscreener, fallback GT) + cek cocok dengan rasio harga (selisih < 2x)."""
    f0, h0 = awal(t)
    kf = t["fdv_maks"] / f0 if f0 and t.get("fdv_maks") else None
    kh = t["harga_maks"] / h0 if h0 and t.get("harga_maks") else None
    cocok = bool(kf and kh and 0.5 < kh / kf < 2 and f0 >= FDV_AWAL_MIN and not t.get("maks_mati"))
    return kf, kh, cocok


FDV_AWAL_MIN = 1000  # v3 (4 Des 2026): FDV awal < $1.000 mustahil untuk token pump.fun/pumpswap -> label tidak dipakai


def awal(t):
    """Titik awal label (FDV, harga). v3 (4 Des 2026): bila FDV awal Dexscreener dan GeckoTerminal berbeda >= 2x,
    pakai yang LEBIH BESAR (konservatif). Kasus: TERMINUS FDV awal DS ±$38 vs GT $14.203 -> kelipatan palsu 149x
    padahal FDV puncak $5.678 di bawah FDV awal GT."""
    fd, hd, fg, hg = t.get("fdv0_ds"), t.get("harga0_ds"), t.get("fdv0"), t.get("harga0")
    if fd and hd and fg and hg and not 0.5 < fd / fg < 2:
        return (fd, hd) if fd > fg else (fg, hg)
    if fd and hd:
        return fd, hd
    return fg, hg


def bersihkan_v2(t):
    """Satu kali (3 Des 2026): harga/fdv maks yang suplai tersiratnya tidak cocok dengan snapshot terakhir dikembalikan."""
    if t.get("dibersihkan_v2"):
        return
    t["dibersihkan_v2"] = 1
    hm, fm, ha, fa = t.get("harga_maks"), t.get("fdv_maks"), t.get("harga_akhir"), t.get("fdv_akhir")
    if hm and fm and ha and fa:
        r = (fm / hm) / (fa / ha)
        if not 0.5 < r < 2:
            t["harga_maks"], t["fdv_maks"], t["maks_dibersihkan"] = ha, fa, 2
    if ha and fa:
        t.setdefault("sup_ds", [fa / ha])
    hd, h0 = t.get("harga0_ds"), t.get("harga0")
    if hd and ha and fa and t.get("fdv0") and not t.get("fdv0_ds"):
        # harga0_ds tidak dapat dicek langsung (fdv-nya tidak disimpan): bila sangat jauh dari GT, pakai GT
        if h0 and not 0.2 < hd / h0 < 5:
            t["harga0_ds_lama"], t["harga0_ds"] = hd, h0


def fdv_awal_aneh(fdv, umur_menit):
    return (fdv or 0) > WAJAR["fdv_awal_maks_usd"] and umur_menit < WAJAR["fdv_awal_umur_menit"]


def bersihkan(t):
    """Satu kali untuk state lama: buang harga maks/checkpoint yang tidak wajar."""
    if t.get("dibersihkan_v1"):
        return
    t["dibersihkan_v1"] = 1
    h0 = t.get("harga0")
    aneh = (t.get("fdv_maks") or 0) > WAJAR["fdv_maks_usd"] or (h0 and (t.get("harga_maks") or 0) / h0 > 1e4)
    if aneh:
        t["maks_dibersihkan"] = 1
        akhir_ok = t.get("harga_akhir") and (t.get("fdv_akhir") or 0) <= WAJAR["fdv_maks_usd"] and (not h0 or t["harga_akhir"] / h0 <= 1e4)
        t["harga_maks"], t["fdv_maks"] = (t["harga_akhir"], t.get("fdv_akhir")) if akhir_ok else (h0, t.get("fdv0"))
        for k, _ in CHECK:
            v = t.get("p_" + k)
            if v and h0 and v / h0 > 1e4:
                t.pop("p_" + k)


CHECK = (("h1", 3600), ("h6", 6 * 3600), ("h24", 86400), ("d3", 3 * 86400), ("d7", 7 * 86400))


def perbarui_token(t, s):
    if not t.get("harga0_ds") and s.get("harga"):
        t["harga0_ds"], t["quote"] = s["harga"], s.get("quote")
    if not t.get("fdv0_ds") and s.get("fdv"):
        t["fdv0_ds"] = s["fdv"]
    if s.get("fdv") and s.get("harga"):
        t["sup_ds"] = ((t.get("sup_ds") or []) + [s["fdv"] / s["harga"]])[-9:]
    t["harga_akhir"], t["fdv_akhir"], t["liq_akhir"], t["t_akhir"] = s["harga"], s["fdv"], s["likuiditas"], NOW
    t["n_snap"] = t.get("n_snap", 0) + 1
    # v4 (5 Des 2026): snapshot dengan likuiditas < $500 (pool mati/LP ditarik) TIDAK dipakai untuk harga maks, label,
    # maupun paper: harga Dexscreener di pool kosong bisa melonjak palsu (BEAST 225x, QRL 45x dengan likuiditas $0).
    hidup = hidup_snap(s)
    if hidup and s["harga"] and (t.get("harga_maks") or 0) < s["harga"]:
        t["harga_maks"], t["t_maks"], t["fdv_maks"], t["liq_saat_maks"] = s["harga"], NOW, s["fdv"], s["likuiditas"]
    t["liq_maks"] = max(t.get("liq_maks") or 0, s["likuiditas"] or 0)
    umur = NOW - t["t0"]
    for k, sec in CHECK:
        if umur >= sec and ("p_" + k) not in t:
            t["p_" + k] = s["harga"] if hidup else 0.0   # pool mati = tidak bisa dijual = 0
    t["mati"] = 0 if (s["likuiditas"] or 0) >= 500 else t.get("mati", 0) + 1


LIQ_HIDUP = 500


def hidup_snap(s):
    return (s.get("likuiditas") or 0) >= LIQ_HIDUP


def bersihkan_v4(t):
    """Satu kali (5 Des 2026): token yang harga maksnya tercatat saat pool sudah mati (likuiditas akhir < $500 dan
    puncak = harga akhir, atau puncak jatuh di dalam deretan snapshot mati) -> label tidak dipakai (maks_mati = 1)."""
    if t.get("dibersihkan_v4"):
        return
    t["dibersihkan_v4"] = 1
    la, ha, hm, tm, ta, mati = (t.get(k) for k in ("liq_akhir", "harga_akhir", "harga_maks", "t_maks", "t_akhir", "mati"))
    if la is None or la >= LIQ_HIDUP or not hm:
        return
    beku = bool(ha and abs(ha / hm - 1) < 1e-9)
    dalam = bool(mati and tm and ta and tm >= ta - (mati - 1) * 900)
    if beku or dalam:
        t["maks_mati"] = 1


# ---------- 4. paper F0 ----------
def lolos_f0(d, umur_menit):
    fl = CFG["paper_f0"]["filter"]
    return (d.get("fdv") and fl["fdv_min"] <= d["fdv"] <= fl["fdv_maks"]
            and (d.get("likuiditas") or 0) >= fl["likuiditas_min"]
            and (d.get("vol_24j") or 0) >= fl["volume_24j_min"]
            and fl["umur_menit_min"] <= umur_menit <= fl["umur_menit_maks"]
            and (d.get("beli_1j") or 0) >= fl["beli_1jam_min"])


def pita_acak(d, umur_menit):
    """Pita ukuran/umur yang sama dengan filter F0 (tanpa syarat volume/beli/likuiditas) untuk buku pembanding acak (M6)."""
    fl_ = CFG["paper_f0"]["filter"]
    return bool(d.get("fdv") and fl_["fdv_min"] <= d["fdv"] <= fl_["fdv_maks"] and fl_["umur_menit_min"] <= umur_menit <= fl_["umur_menit_maks"])


def paper(posisi, jurnal, mint, d, umur_menit, tok, paksa=False, tanpa_batas=False):
    P = CFG["paper_f0"]
    biaya = P["biaya_per_sisi"]
    usd = P["ukuran_idr"] / P["kurs_idr_per_usd"]
    pos = posisi.get(mint)
    harga = d.get("harga")
    if pos is not None and pos["sisa"] > 0 and d.get("mati_total"):
        # v4: pool mati 3x berturut -> tidak bisa dijual, nilai 0 (bukan harga terakhir Dexscreener yang bisa palsu)
        pos["sisa"] = 0.0
        jurnal["log"].append([iso(NOW), mint, pos["nama"], "MATI", 0, 0.0])
        return
    if not harga or not hidup_snap(d):
        return  # snapshot pool mati / tanpa harga: tidak beli, tidak jual
    if pos is None:
        terbuka = sum(1 for p in posisi.values() if p["sisa"] > 0)
        kas = jurnal.setdefault("kas_usd", P["modal_idr"] / P["kurs_idr_per_usd"])
        if mint in jurnal["pernah"] or not (paksa or lolos_f0(d, umur_menit)):
            return
        if not tanpa_batas and (terbuka >= P["maks_posisi_terbuka"] or kas < usd):
            return
        jurnal["kas_usd"] = kas - usd
        jurnal["pernah"].append(mint)
        posisi[mint] = {"t_masuk": NOW, "harga_masuk": harga * (1 + biaya), "usd": usd, "sisa": 1.0,
                        "puncak": harga, "tp1": False, "tp2": False, "terima_usd": 0.0, "nama": tok.get("nama"),
                        "fdv_masuk": d.get("fdv"), "liq_masuk": d.get("likuiditas"), "quote": d.get("quote")}
        jurnal["log"].append([iso(NOW), mint, tok.get("nama"), "BELI", round(harga, 12), round(usd, 2)])
        return
    if pos["sisa"] <= 0:
        return
    pos["puncak"] = max(pos["puncak"], harga)
    jual_px = harga * (1 - biaya)
    naik = harga / pos["harga_masuk"] - 1

    def jual(porsi, alasan):
        porsi = min(porsi, pos["sisa"])
        terima = pos["usd"] * porsi * jual_px / pos["harga_masuk"]
        pos["sisa"] -= porsi
        pos["terima_usd"] += terima
        jurnal["kas_usd"] = jurnal.get("kas_usd", 0) + terima
        jurnal["log"].append([iso(NOW), mint, pos["nama"], alasan, round(harga, 12), round(terima, 2)])

    if naik <= P["stop"] and not pos["tp1"]:
        jual(pos["sisa"], "STOP")
    elif d.get("mati_total"):
        jual(pos["sisa"], "MATI")
    else:
        if not pos["tp1"] and naik >= P["tp1"]["naik"]:
            pos["tp1"] = True
            jual(P["tp1"]["jual"], "TP1")
        if not pos["tp2"] and naik >= P["tp2"]["naik"]:
            pos["tp2"] = True
            jual(P["tp2"]["jual"], "TP2")
        if pos["sisa"] > 0 and pos["tp1"] and harga <= pos["puncak"] * (1 - P["trailing_runner"]):
            jual(pos["sisa"], "TRAIL")
        if pos["sisa"] > 0 and pos["tp1"] and naik <= 0:
            jual(pos["sisa"], "IMPAS")
        if pos["sisa"] > 0 and NOW - pos["t_masuk"] > P["maks_hari"] * 86400:
            jual(pos["sisa"], "WAKTU")


def ringkas_paper(posisi, jurnal):
    P = CFG["paper_f0"]
    kurs = P["kurs_idr_per_usd"]
    modal_usd = sum(p["usd"] for p in posisi.values())
    terima = sum(p["terima_usd"] for p in posisi.values())
    selesai = [p for p in posisi.values() if p["sisa"] <= 0]
    menang = sum(1 for p in selesai if p["terima_usd"] > p["usd"])
    return {"posisi_total": len(posisi), "selesai": len(selesai), "terbuka": len(posisi) - len(selesai),
            "menang_selesai": menang, "modal_terpakai_idr": round(modal_usd * kurs),
            "uang_kembali_idr": round(terima * kurs),
            "kas_idr": round(jurnal.get("kas_usd", P["modal_idr"] / kurs) * kurs)}


# ---------- 5. utama ----------
def benih_state():
    """Run pertama di repo publik: state belum ada di cache -> pakai salinan dari repo lama (memecoin/state_seed)."""
    seed = ROOT / "state_seed"
    if seed.exists() and not (STATE / "registry.json.gz").exists():
        STATE.mkdir(parents=True, exist_ok=True)
        for f in seed.glob("*.gz"):
            (STATE / f.name).write_bytes(f.read_bytes())
        print("state diambil dari state_seed")


def main():
    benih_state()
    reg = load("registry.json.gz", {})
    trades = load("trades.json.gz", {})
    posisi = load("paper_posisi.json.gz", {})
    jurnal = load("paper_jurnal.json.gz", {"pernah": [], "log": []})
    # buku bayangan (M6, sejak 3 Des 2026), tanpa batas kas/posisi: "f0s" = semua sinyal F0; "acak" = tiap sinyal F0,
    # beli juga 1 token acak dari pita ukuran/umur sama di snapshot yang sama; exit identik
    posisi_s = load("f0s_posisi.json.gz", {})
    jurnal_s = load("f0s_jurnal.json.gz", {"pernah": [], "log": []})
    posisi_a = load("acak_posisi.json.gz", {})
    jurnal_a = load("acak_jurnal.json.gz", {"pernah": [], "log": []})
    calon_a = []
    for t in reg.values():
        bersihkan(t)
        bersihkan_v2(t)
        bersihkan_v4(t)
    aneh = [m for m, t in reg.items() if fdv_awal_aneh(t.get("fdv0"), t.get("umur0_menit") or 1e9)]
    if aneh:
        ekspor(reg, trades, aneh, alasan="dibuang_fdv_awal")
        for m in aneh:
            reg.pop(m, None)
            trades.pop(m, None)
    baru = temukan()
    n_baru = n_trade = 0
    rt = CFG["rekam_trade"]
    fdv_kecil = []
    for m, d in baru.items():
        umur_menit = (NOW - d["dibuat"]) / 60 if d["dibuat"] else 1e9
        STAT["gt_pool"] = STAT.get("gt_pool", 0) + 1
        if m in reg:
            STAT["lewat_sudah_dilacak"] = STAT.get("lewat_sudah_dilacak", 0) + 1
        if m not in reg:
            if (d["fdv"] or 0) < CFG["temukan"]["min_fdv_lacak"]:
                STAT["lewat_fdv_kecil"] = STAT.get("lewat_fdv_kecil", 0) + 1
                fdv_kecil.append(d["fdv"] or 0)
                continue
            if umur_menit > CFG["temukan"]["maks_umur_hari"] * 1440:
                STAT["lewat_tua"] = STAT.get("lewat_tua", 0) + 1
                continue
            if fdv_awal_aneh(d["fdv"], umur_menit):
                STAT["fdv_awal_dibuang"] = STAT.get("fdv_awal_dibuang", 0) + 1
                continue
            reg[m] = {k: d[k] for k in ("pool", "nama", "dex", "dibuat", "sumber")}
            if d.get("fdv_dari_ds"):
                reg[m]["fdv0_dari_ds"] = 1
            reg[m].update({"t0": NOW, "umur0_menit": round(umur_menit, 1), "harga0": d["harga"], "fdv0": d["fdv"],
                           "liq0": d["likuiditas"], "vol24_0": d["vol_24j"], "beli1j_0": d["beli_1j"],
                           "jual1j_0": d["jual_1j"], "pembeli1j_0": d["pembeli_1j"], "f0_0": bool(lolos_f0(d, umur_menit))})
            n_baru += 1
        t = reg[m]
        if (m not in trades and n_trade < rt["maks_per_run"] and umur_menit <= rt["maks_umur_menit"]
                and ((d["fdv"] or 0) >= rt["min_fdv"] or (d["beli_1j"] or 0) >= rt["min_beli_1jam"])):
            tr = rekam_trade(d)
            if tr is not None:
                trades[m] = tr
                t["trade_direkam"] = len(tr)
                n_trade += 1
    if fdv_kecil:
        STAT["fdv_kecil_median"] = round(sorted(fdv_kecil)[len(fdv_kecil) // 2])
    # snapshot token terlacak sesuai jadwal
    jad = CFG["jadwal_snapshot_menit"]
    perlu = []
    for m, t in reg.items():
        if t.get("final"):
            continue
        umur = NOW - t["t0"]
        jeda = jad["0-6j"] if umur < 6 * 3600 else jad["6-48j"] if umur < 48 * 3600 else jad["2-7h"]
        if NOW - t.get("t_akhir", 0) >= jeda * 60:
            perlu.append(m)
    snap = snapshot(perlu)
    for m in perlu:
        t = reg[m]
        s = snap.get(m)
        if s is None:
            t["mati"] = t.get("mati", 0) + 1
            t["t_akhir"] = NOW
            continue
        if not wajar(t, s):
            t["snap_aneh"] = t.get("snap_aneh", 0) + 1
            t["t_akhir"] = NOW
            STAT["snap_aneh"] = STAT.get("snap_aneh", 0) + 1
            continue
        perbarui_token(t, s)
        umur_menit = (NOW - (t.get("dibuat") or t["t0"])) / 60
        s["mati_total"] = t.get("mati", 0) >= 3
        paper(posisi, jurnal, m, s, umur_menit, t)
        paper(posisi_s, jurnal_s, m, s, umur_menit, t, tanpa_batas=True)
        if m in posisi_a:
            paper(posisi_a, jurnal_a, m, s, umur_menit, t, paksa=True, tanpa_batas=True)
        elif pita_acak(s, umur_menit) and m not in jurnal_a["pernah"]:
            calon_a.append((m, s, umur_menit, t))
    n_beli = sum(1 for r in jurnal_s["log"] if r[3] == "BELI" and r[0] == iso(NOW))
    acak = __import__("random").Random(int(NOW))
    for m, s, umur_menit, t in acak.sample(calon_a, min(n_beli, len(calon_a))):
        paper(posisi_a, jurnal_a, m, s, umur_menit, t, paksa=True, tanpa_batas=True)
    # posisi terbuka yang tidak tersnapshot (token hilang) -> dianggap mati setelah 3x
    for m, p in posisi.items():
        if p["sisa"] > 0 and reg.get(m, {}).get("mati", 0) >= 3 and m not in snap:
            paper(posisi, jurnal, m, {"harga": reg[m].get("harga_akhir") or 0, "mati_total": True}, 0, reg[m])
    for pos_, jur_ in ((posisi_s, jurnal_s), (posisi_a, jurnal_a)):
        for m, p in pos_.items():
            if p["sisa"] > 0 and reg.get(m, {}).get("mati", 0) >= 3 and m not in snap:
                paper(pos_, jur_, m, {"harga": reg[m].get("harga_akhir") or 0, "mati_total": True}, 0, reg[m], paksa=True, tanpa_batas=True)
    # finalisasi & ekspor
    final = []
    for m, t in reg.items():
        umur = NOW - t["t0"]
        if not t.get("final") and (umur > CFG["umur_final_hari"] * 86400 or (t.get("mati", 0) >= 6 and umur > 86400)):
            t["final"] = True
            final.append(m)
    if final:
        ekspor(reg, trades, final)
    # buang token final yang sudah diekspor dari state supaya cache tetap kecil
    for m in final:
        reg.pop(m, None)
        trades.pop(m, None)
    # batasi jumlah lacak: buang yang paling mati
    if len(reg) > CFG["temukan"]["maks_lacak"]:
        urut = sorted(reg, key=lambda k: (reg[k].get("mati", 0), -(reg[k].get("fdv_akhir") or 0)), reverse=True)
        lebih = urut[: len(reg) - CFG["temukan"]["maks_lacak"]]
        ekspor(reg, trades, lebih, alasan="dibuang_batas")
        for m in lebih:
            reg.pop(m, None)
            trades.pop(m, None)
    save("registry.json.gz", reg)
    save("trades.json.gz", trades)
    save("paper_posisi.json.gz", posisi)
    save("paper_jurnal.json.gz", jurnal)
    save("f0s_posisi.json.gz", posisi_s)
    save("f0s_jurnal.json.gz", jurnal_s)
    save("acak_posisi.json.gz", posisi_a)
    save("acak_jurnal.json.gz", jurnal_a)
    STAT["f0s"] = ringkas_paper(posisi_s, jurnal_s)
    STAT["acak"] = ringkas_paper(posisi_a, jurnal_a)
    ekspor_aktif(reg, trades, posisi, jurnal)
    tulis_status(reg, trades, posisi, jurnal, n_baru, n_trade, len(perlu), len(snap))


def ekspor_aktif(reg, trades, posisi, jurnal):
    """Salinan publik token yang masih dilacak + trade awalnya + jurnal paper F0 (untuk MC2/MC3), tiap 12 jam.
    Data on-chain publik saja (alamat wallet pembeli adalah data publik blockchain); tidak ada kunci/data pribadi."""
    meta = load("meta.json.gz", {})
    if not os.environ.get("MC1_EKSPOR_AKTIF") and NOW - meta.get("ekspor_aktif", 0) < 12 * 3600:
        return
    meta["ekspor_aktif"] = NOW
    save("meta.json.gz", meta)
    DATA.mkdir(parents=True, exist_ok=True)
    HASIL.mkdir(parents=True, exist_ok=True)
    teks = ",".join(KOLOM) + "\n" + "".join(
        ",".join(str(v).replace(",", " ") for v in baris_token(t, m, "aktif")) + "\n" for m, t in reg.items())
    (DATA / "aktif.csv.gz").write_bytes(gzip.compress(teks.encode(), mtime=0))
    rows = [[m] + r for m, tr in trades.items() for r in tr]
    teks = "mint,ts,wallet,jenis,usd,harga,tx\n" + "".join(",".join("" if v is None else str(v) for v in r) + "\n" for r in rows)
    (DATA / "trades-aktif.csv.gz").write_bytes(gzip.compress(teks.encode(), mtime=0))
    kol = ["mint", "nama", "t_masuk", "harga_masuk", "usd", "sisa", "puncak", "tp1", "tp2", "terima_usd", "fdv_masuk", "liq_masuk",
           "quote"]
    q_ = lambda m, p: dict(p, mint=m, quote=p.get("quote") or (reg.get(m) or {}).get("quote", ""))
    teks = ",".join(kol) + "\n" + "".join(
        ",".join(str(q_(m, p).get(k, "")).replace(",", " ") for k in kol) + "\n" for m, p in posisi.items())
    (HASIL / "paper-f0-posisi.csv").write_text(teks)
    teks = "waktu,mint,nama,aksi,harga,usd\n" + "".join(",".join(str(v).replace(",", " ") for v in r) + "\n" for r in jurnal["log"])
    (HASIL / "paper-f0-log.csv").write_text(teks)
    for nama in ("f0s", "acak"):
        pos_ = load(f"{nama}_posisi.json.gz", {})
        teks = ",".join(kol) + "\n" + "".join(
            ",".join(str(q_(m, p).get(k, "")).replace(",", " ") for k in kol) + "\n" for m, p in pos_.items())
        (HASIL / f"paper-{nama}-posisi.csv").write_text(teks)


KOLOM = ["mint", "nama", "dex", "sumber", "dibuat", "t0", "umur0_menit", "harga0", "fdv0", "liq0", "vol24_0", "beli1j_0",
         "jual1j_0", "pembeli1j_0", "f0_0", "harga_maks", "t_maks", "fdv_maks", "liq_maks", "p_h1", "p_h6", "p_h24", "p_d3",
         "p_d7", "harga_akhir", "fdv_akhir", "liq_akhir", "t_akhir", "n_snap", "mati", "trade_direkam", "kelipatan_maks", "alasan",
         "harga0_ds", "kelipatan_ds", "quote", "snap_aneh", "maks_dibersihkan",
         "fdv0_ds", "kelipatan_fdv", "label_cocok", "snap_tak_cocok", "maks_mati", "liq_saat_maks"]


def baris_token(t, m, alasan):
    t = dict(t, mint=m, alasan=alasan)
    if t.get("harga0") and t.get("harga_maks"):
        t["kelipatan_maks"] = round(t["harga_maks"] / t["harga0"], 3)
    if t.get("harga0_ds") and t.get("harga_maks"):
        t["kelipatan_ds"] = round(t["harga_maks"] / t["harga0_ds"], 3)
    kf, kh, cocok = label(t)
    t["kelipatan_fdv"] = round(kf, 3) if kf else ""
    t["label_cocok"] = int(cocok)
    return ["" if t.get(k) is None else t.get(k) for k in KOLOM]


def ekspor(reg, trades, mints, alasan="final"):
    DATA.mkdir(parents=True, exist_ok=True)
    bulan = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m")
    hari = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    p = DATA / f"token-{bulan}.csv"
    if p.exists():
        with p.open() as fh:
            lama = list(csv.DictReader(fh))
        if lama and list(lama[0].keys()) != KOLOM:  # tambah kolom baru tanpa mengubah baris lama
            with p.open("w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=KOLOM)
                w.writeheader()
                for r in lama:
                    w.writerow({k: r.get(k, "") for k in KOLOM})
    baru = not p.exists()
    with p.open("a", newline="") as fh:
        w = csv.writer(fh)
        if baru:
            w.writerow(KOLOM)
        for m in mints:
            w.writerow(baris_token(reg[m], m, alasan))
    rows = [[m] + r for m in mints for r in trades.get(m, [])]
    if rows:
        q = DATA / "trades" / f"{hari}.csv.gz"
        q.parent.mkdir(parents=True, exist_ok=True)
        lama = gzip.decompress(q.read_bytes()).decode() if q.exists() else "mint,ts,wallet,jenis,usd,harga,tx\n"
        tambahan = "".join(",".join("" if v is None else str(v) for v in r) + "\n" for r in rows)
        q.write_bytes(gzip.compress((lama + tambahan).encode()))


def tulis_status(reg, trades, posisi, jurnal, n_baru, n_trade, n_perlu, n_snap):
    HASIL.mkdir(parents=True, exist_ok=True)
    top = sorted(((label(t)[0], m, t) for m, t in reg.items() if label(t)[0] and label(t)[2]), reverse=True)[:15]
    rp = ringkas_paper(posisi, jurnal)
    md = [f"# MC1 status perekam memecoin ({iso(NOW)})\n",
          f"- Token dilacak: **{len(reg)}** (baru run ini: {n_baru}); trade awal tersimpan: {len(trades)} token (run ini {n_trade})",
          f"- Snapshot run ini: {n_snap}/{n_perlu}; panggilan GT {STAT['panggilan_gt']}, Dexscreener {STAT['panggilan_ds']}, gagal {STAT['gagal']}",
          f"- Pool GT run ini: {STAT.get('gt_pool', 0)}; dilewati: sudah dilacak {STAT.get('lewat_sudah_dilacak', 0)}, FDV < ${CFG['temukan']['min_fdv_lacak']:,} {STAT.get('lewat_fdv_kecil', 0)} (median ${STAT.get('fdv_kecil_median', 0):,}), umur > {CFG['temukan']['maks_umur_hari']} hari {STAT.get('lewat_tua', 0)}; FDV kosong di GT {STAT.get('fdv_kosong_gt', 0)} (diisi Dexscreener {STAT.get('fdv_diisi_ds', 0)})",
          f"- Token dengan kelipatan ≥10× sejak pertama terlihat: {sum(1 for x in top if x[0] >= 10)} (dari 15 teratas)\n",
          f"- Snapshot ditolak saringan kewajaran run ini: {STAT.get('snap_aneh', 0)}; token dengan harga maks dibersihkan: {sum(1 for t in reg.values() if t.get('maks_dibersihkan'))}",
          f"- Token dengan label tidak cocok (rasio harga vs FDV selisih ≥ 2×, tidak ditampilkan): {sum(1 for t in reg.values() if label(t)[0] and not label(t)[2])}; FDV awal > $50 jt pada umur < 60 menit dibuang run ini: {STAT.get('fdv_awal_dibuang', 0)}",
          "## 15 kenaikan terbesar sejak pertama terlihat (belum final; kelipatan = FDV puncak / FDV awal, hanya yang cocok dengan rasio harga)\n",
          "| Token | DEX | Umur saat terlihat (menit) | FDV awal | FDV puncak | Kelipatan |", "|---|---|---|---|---|---|"]
    for k, m, t in top:
        md.append(f"| {t.get('nama')} `{m[:6]}…` | {t.get('dex')} | {t.get('umur0_menit')} | ${(awal(t)[0] or 0):,.0f} | ${(t.get('fdv_maks') or 0):,.0f} | {k:,.1f}× |")
    md += ["\n## Paper F0 (virtual, aturan arsip #35, belum teruji)\n",
           f"- Posisi: {rp['posisi_total']} (selesai {rp['selesai']}, terbuka {rp['terbuka']}, selesai untung {rp['menang_selesai']})",
           f"- Modal terpakai Rp{rp['modal_terpakai_idr']:,}; uang sudah kembali Rp{rp['uang_kembali_idr']:,} (posisi terbuka belum dihitung); kas tersisa Rp{rp['kas_idr']:,} dari modal Rp{CFG['paper_f0']['modal_idr']:,}\n",
           "- Buku bayangan M6 (sejak 3 Des, tanpa batas kas; Rp200 rb per taruhan, exit identik): "
           + "; ".join(f"{nm}: posisi {a['posisi_total']} (selesai {a['selesai']}, untung {a['menang_selesai']}), modal Rp{a['modal_terpakai_idr']:,}, kembali Rp{a['uang_kembali_idr']:,}"
                       for nm, a in (("semua sinyal F0", STAT.get("f0s") or ringkas_paper({}, {})), ("ACAK pita FDV/umur sama", STAT.get("acak") or ringkas_paper({}, {})))) + "\n",
           "| Waktu (UTC) | Token | Aksi | Harga | USD |", "|---|---|---|---|---|"]
    for r in jurnal["log"][-25:]:
        md.append(f"| {r[0]} | {r[2]} `{r[1][:6]}…` | {r[3]} | {r[4]} | {r[5]} |")
    (HASIL / "mc1-status.md").write_text("\n".join(md))
    (HASIL / "mc1-status.json").write_text(json.dumps({"waktu": iso(NOW), "dilacak": len(reg), "trade_token": len(trades),
                                                       "paper": rp, "stat": STAT}, indent=1))
    print("\n".join(md[:6]))


if __name__ == "__main__":
    main()
