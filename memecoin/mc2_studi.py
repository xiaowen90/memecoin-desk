"""MC2 / MC3 + penilaian F0 vs beli acak. Subproject 2 memecoin (paper saja, aturan M1).
Skenario dan kriteria dikunci di Claude Project: memecoin/skenario-mc2-mc3.md (3 Des 2026).

A. F0 vs beli acak (M6): return 24 jam setelah biaya 3%/sisi, token lolos filter F0 vs token pita ukuran/umur sama.
B. MC2: ciri awal (saat pertama terlihat) pemenang 10x/100x vs mati, hanya token yang sudah dilacak >= 7 hari (M2).
C. MC3: wallet pembeli awal di >= 2 pemenang berlabel, tanpa klaster dev/bundler, uji vs wallet acak.
Output: memecoin/hasil/mc2-<tgl>.md (+ mc2-ringkas.json).
"""
import csv, datetime as dt, gzip, io, json, math, pathlib, random, statistics, time
from collections import Counter, defaultdict

ROOT = pathlib.Path(__file__).resolve().parent
DATA, HASIL = ROOT / "data", ROOT / "hasil"
NOW = time.time()
BIAYA = 0.03
SEED = 20261203
V4_MULAI = 1796418000  # 4 Des 2026 21:00 UTC: perekam v4 (snapshot pool mati tidak dipakai untuk paper); buku dinilai ulang sejak ini


def fl(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def baca_csv(p):
    if not p.exists():
        return []
    teks = gzip.decompress(p.read_bytes()).decode() if p.suffix == ".gz" else p.read_text()
    return list(csv.DictReader(io.StringIO(teks)))


# ---------------------------------------------------------------- data token
def muat_token():
    tok = {}
    for r in baca_csv(DATA / "aktif.csv.gz"):
        r["_final"] = False
        tok[r["mint"]] = r
    for p in sorted(DATA.glob("token-*.csv")):
        for r in baca_csv(p):
            r["_final"] = True
            tok[r["mint"]] = r  # final menimpa aktif
    bersih, buang = {}, Counter()
    for m, r in tok.items():
        h0, f0, hm, fm, u0 = (fl(r.get(k)) for k in ("harga0", "fdv0", "harga_maks", "fdv_maks", "umur0_menit"))
        km = fl(r.get("kelipatan_maks"))
        if r.get("alasan") == "dibuang_fdv_awal" or ((f0 or 0) > 50e6 and (u0 or 1e9) < 60):
            buang["fdv awal > $50 jt pada umur < 60 menit"] += 1
            continue
        if km and km > 1000 and not r.get("label_cocok"):
            buang["kelipatan lama > 1.000"] += 1
            continue
        fd0 = fl(r.get("fdv0_ds")) or f0
        hd0 = fl(r.get("harga0_ds")) if fl(r.get("fdv0_ds")) else h0
        if fl(r.get("fdv0_ds")) and hd0 and f0 and h0 and not 0.5 < fd0 / f0 < 2 and f0 > fd0:
            fd0, hd0 = f0, h0  # v3 (4 Des): awal DS jauh di bawah GT -> pakai GT (konservatif, sama dengan mc1_rekam.awal)
        if fd0 and fd0 < 1000:
            buang["FDV awal < $1.000 (mustahil)"] += 1
            continue
        kf = fm / fd0 if fm and fd0 else None
        kh = hm / hd0 if hm and hd0 else None
        if kf and kh and not 0.5 < kh / kf < 2:
            buang["label tidak cocok (rasio harga vs FDV >= 2x)"] += 1
            continue
        # v4 (5 Des 2026): puncak tercatat saat pool sudah mati (likuiditas < $500) = harga palsu -> label tidak dipakai.
        # Baris lama belum punya kolom maks_mati: tanda dihitung ulang dari likuiditas akhir, harga akhir = puncak,
        # atau waktu puncak di dalam deretan snapshot mati. Token TETAP dihitung di bagian A (return 24 jam) bila datanya ada.
        la, ha_, ta, tm, mt = (fl(r.get(k)) for k in ("liq_akhir", "harga_akhir", "t_akhir", "t_maks", "mati"))
        beku = bool(la is not None and la < 500 and hm and ((ha_ and abs(ha_ / hm - 1) < 1e-9)
                                                          or (mt and tm and ta and tm >= ta - (mt - 1) * 900)))
        r["_beku"] = beku or str(r.get("maks_mati")) in ("1", "1.0")
        if r["_beku"] and kf and kf > 1.5:
            buang["label tidak dipakai: puncak dari snapshot pool mati (tetap di bagian A)"] += 1
            r["_label_mati"] = True
        r["_kf"] = kf if kf else 1.0
        hds = fl(r.get("harga0_ds"))
        ha, fa = fl(r.get("harga_akhir")), fl(r.get("fdv_akhir"))
        sup_ok = bool(h0 and f0 and ha and fa and 0.5 < (fa / ha) / (f0 / h0) < 2)
        r["_dasar"] = hds if hds and h0 and 0.5 < hds / h0 < 2 else (h0 if not hds and sup_ok else None)
        r["_umur_lacak"] = NOW - (fl(r.get("t0")) or NOW)
        r["_mati"] = (fl(r.get("mati")) or 0) >= (6 if r["_final"] else 3)
        bersih[m] = r
    return bersih, buang


def ret24(r):
    """Return 24 jam setelah biaya; None bila belum diketahui."""
    if not r["_dasar"]:
        return None
    p = fl(r.get("p_h24"))
    if p:
        return (1 - BIAYA) * p / r["_dasar"] / (1 + BIAYA) - 1
    if r["_mati"]:
        return -1.0  # mati sebelum snapshot +24 jam berhasil
    return None


# ---------------------------------------------------------------- A. F0 vs acak
def bagian_f0(tok, rng):
    pita = [r for r in tok.values() if 50e3 <= (fl(r.get("fdv0")) or 0) <= 500e3 and 5 <= (fl(r.get("umur0_menit")) or -1) <= 1440]
    acak = [(r, ret24(r)) for r in pita]
    acak = [(r, x) for r, x in acak if x is not None]
    f0 = [(r, x) for r, x in acak if str(r.get("f0_0")) in ("True", "1", "true")]
    out = {"n_acak": len(acak), "n_f0": len(f0)}
    md = ["## A. F0 vs beli acak (M6): return 24 jam setelah biaya 3%/sisi", ""]

    def ring(xs):
        if not xs:
            return dict(n=0, rata=0, median=0, x2=0, mati=0)
        return dict(n=len(xs), rata=statistics.mean(xs), median=statistics.median(xs),
                    x2=sum(1 for x in xs if x >= 1) / len(xs), mati=sum(1 for x in xs if x <= -0.999) / len(xs))
    ra, rf = ring([x for _, x in acak]), ring([x for _, x in f0])
    p = None
    if f0 and len(acak) > len(f0):
        xs = [x for _, x in acak]
        sim = [statistics.mean(rng.sample(xs, len(f0))) for _ in range(10000)]
        p = (sum(1 for s in sim if s >= rf["rata"]) + 1) / 10001
    out.update(acak=ra, f0=rf, p=p)
    pc = lambda x: f"{x * 100:+.1f}%".replace(".", ",")
    md += ["| Kelompok | Token | Rata return 24 j | Median | ≥ 2× (setelah biaya) | Mati < 24 j |", "|---|---|---|---|---|---|",
           f"| Beli acak saat pertama terlihat (FDV $50–500 rb, umur 5–1.440 mnt) | {ra['n']} | {pc(ra['rata'])} | {pc(ra['median'])} | {pc(ra['x2'])[1:]} | {pc(ra['mati'])[1:]} |",
           f"| Lolos filter F0 saat pertama terlihat | {rf['n']} | {pc(rf['rata'])} | {pc(rf['median'])} | {pc(rf['x2'])[1:]} | {pc(rf['mati'])[1:]} |", "",
           ("p (F0 ≥ subset acak ukuran sama, 10.000×): **" + f"{p:.3f}".replace(".", ",") + "**") if p is not None else "p: sampel belum cukup", ""]
    # paper nyata
    for nama, berkas in (("Paper F0 nyata (exit bertahap, jurnal)", "paper-f0-posisi.csv"),
                         ("Buku bayangan semua sinyal F0 (tanpa batas kas, sejak 3 Des)", "paper-f0s-posisi.csv"),
                         ("Buku bayangan ACAK (1 token acak pita FDV/umur sama per sinyal F0, exit identik, sejak 3 Des)", "paper-acak-posisi.csv")):
        pos = baca_csv(HASIL / berkas)
        sel = [(fl(r["usd"]), fl(r["terima_usd"])) for r in pos if (fl(r.get("sisa")) or 0) <= 0 and fl(r.get("usd"))]
        # koreksi pool mati (5 Des 2026): untung pada token yang puncaknya tercatat saat likuiditas < $500 dianggap 0
        # (sebelum perbaikan v4, buku paper bisa "menjual" di harga palsu pool kosong)
        sel_k = [(fl(r["usd"]), 0.0 if (tok.get(r["mint"], {}).get("_beku") and fl(r["terima_usd"]) > fl(r["usd"])) else fl(r["terima_usd"]))
                 for r in pos if (fl(r.get("sisa")) or 0) <= 0 and fl(r.get("usd"))]
        terb = [r for r in pos if (fl(r.get("sisa")) or 0) > 0]
        if not pos:
            continue
        hasil = [t / u - 1 for u, t in sel]
        kurs = 16500
        hk = [t / u - 1 for u, t in sel_k]
        v4 = [fl(r["terima_usd"]) / fl(r["usd"]) - 1 for r in pos
              if (fl(r.get("sisa")) or 0) <= 0 and fl(r.get("usd")) and (fl(r.get("t_masuk")) or 0) >= V4_MULAI]
        P = dict(selesai=len(sel), menang=sum(1 for x in hasil if x > 0), exp=statistics.mean(hasil) if hasil else 0,
                 bersih_idr=sum(t - u for u, t in sel) * kurs, terbuka=len(terb),
                 exp_koreksi=statistics.mean(hk) if hk else 0, n_koreksi=sum(1 for a, b in zip(sel, sel_k) if a != b),
                 n_v4=len(v4), exp_v4=statistics.mean(v4) if v4 else None, menang_v4=sum(1 for x in v4 if x > 0))
        out[berkas] = P
        md += [f"### {nama}", "",
               f"- Taruhan selesai: **{P['selesai']}** (menang {P['menang']}), posisi terbuka {P['terbuka']}",
               f"- Expectancy per taruhan setelah biaya: **{pc(P['exp'])}**; hasil bersih taruhan selesai: "
               + f"Rp{P['bersih_idr']:,.0f}".replace(",", ".") + " (Rp200 rb/taruhan)",
               f"- Setelah koreksi pool mati ({P['n_koreksi']} taruhan untung pada token yang puncaknya dari snapshot likuiditas < $500 dianggap 0): "
               f"expectancy **{pc(P['exp_koreksi'])}** (batas bawah; angka sebenarnya di antara keduanya)",
               f"- **Sejak perekam v4 (masuk ≥ 4 Des 21:00 UTC, data bersih):** {P['n_v4']} taruhan selesai (menang {P['menang_v4']})"
               + (f", expectancy {pc(P['exp_v4'])}" if P["exp_v4"] is not None else ""), ""]
    return md, out


# ---------------------------------------------------------------- B. MC2
CIRI = [("FDV awal ($)", lambda r: fl(r.get("fdv0"))), ("Likuiditas awal ($)", lambda r: fl(r.get("liq0"))),
        ("Likuiditas/FDV", lambda r: (fl(r.get("liq0")) or 0) / fl(r["fdv0"]) if fl(r.get("fdv0")) else None),
        ("Volume 24 j/FDV", lambda r: (fl(r.get("vol24_0")) or 0) / fl(r["fdv0"]) if fl(r.get("fdv0")) else None),
        ("Beli 1 j", lambda r: fl(r.get("beli1j_0"))), ("Pembeli unik 1 j", lambda r: fl(r.get("pembeli1j_0"))),
        ("Beli/jual 1 j", lambda r: (fl(r.get("beli1j_0")) or 0) / max(1, fl(r.get("jual1j_0")) or 0)),
        ("Umur saat terlihat (mnt)", lambda r: fl(r.get("umur0_menit")))]


def bagian_mc2(tok):
    lab = [r for r in tok.values() if r["_umur_lacak"] >= 7 * 86400 and not r.get("_label_mati")]
    for r in lab:
        r["_m10"], r["_m100"] = r["_kf"] >= 10, r["_kf"] >= 100
    n, w10, w100 = len(lab), sum(r["_m10"] for r in lab), sum(r["_m100"] for r in lab)
    out = dict(berlabel=n, menang10=w10, menang100=w100, mati=sum(r["_mati"] for r in lab), total=len(tok))
    md = ["## B. MC2 ciri awal pemenang (hanya token yang dilacak ≥ 7 hari, M2)", "",
          f"- Token bersih: {len(tok)}; sudah berlabel 7 hari: **{n}**; pemenang ≥ 10×: **{w10}**; ≥ 100×: **{w100}**; mati: {out['mati']}",
          "- Tingkat dasar (= beli acak semua token): " + (f"{w10 / n * 100:.2f}% untuk 10×" if n else "-"),
          "- Ambang menyimpulkan: ≥ 500 token berlabel dan ≥ 20 pemenang 10×: " + ("TERPENUHI" if n >= 500 and w10 >= 20 else "belum"), ""]
    if n >= 50:
        md += ["| Ciri | Q1 (terendah) | Q2 | Q3 | Q4 | Q5 (tertinggi) |", "|---|---|---|---|---|---|"]
        for nama, fn in CIRI:
            v = [(fn(r), r) for r in lab]
            v = sorted([(x, r) for x, r in v if x is not None], key=lambda z: z[0])
            if len(v) < 25:
                continue
            q = [v[i * len(v) // 5:(i + 1) * len(v) // 5] for i in range(5)]
            md.append(f"| {nama} | " + " | ".join(
                f"{sum(r['_m10'] for _, r in g)}/{len(g)} ({sum(r['_m10'] for _, r in g) / len(g) * 100:.1f}%)" for g in q) + " |")
        dex = Counter(r.get("dex") for r in lab)
        md += ["", "Per DEX (pemenang 10× / token): " + "; ".join(
            f"{d}: {sum(r['_m10'] for r in lab if r.get('dex') == d)}/{c}" for d, c in dex.most_common(6)), ""]
    else:
        md += ["Tabel kuintil ditampilkan setelah ≥ 50 token berlabel.", ""]
    return md, out, lab


# ---------------------------------------------------------------- C. MC3
def muat_trades():
    rows = []
    for p in sorted((DATA / "trades").glob("*.csv.gz")) + [DATA / "trades-aktif.csv.gz"]:
        rows += baca_csv(p)
    per = defaultdict(list)
    seen = set()
    for r in rows:
        k = (r["mint"], r.get("tx"), r.get("wallet"), r.get("jenis"))
        if k in seen:
            continue
        seen.add(k)
        per[r["mint"]].append(r)
    return per


def bagian_mc3(tok, lab, rng):
    per = muat_trades()
    md = ["## C. MC3 wallet pembeli awal pemenang", ""]
    menang = {r["mint"] for r in lab if r["_m10"]}
    lab_set = {r["mint"] for r in lab}
    beli = defaultdict(set)          # wallet -> token berlabel yang dibeli awal
    info = defaultdict(list)         # wallet -> (jeda detik, usd, bundle?)
    for m, tr in per.items():
        if m not in lab_set:
            continue
        b = [r for r in tr if r.get("jenis") == "buy" and r.get("wallet")]
        if not b:
            continue
        t_first = min(int(fl(r["ts"]) or 0) for r in tr)
        detik = Counter(int(fl(r["ts"]) or 0) for r in b)
        for r in b:
            ts = int(fl(r["ts"]) or 0)
            beli[r["wallet"]].add(m)
            info[r["wallet"]].append((ts - t_first, fl(r.get("usd")) or 0, ts == t_first, detik[ts] >= 3))
    out = dict(token_berlabel_dgn_trade=sum(1 for m in lab_set if m in per), pemenang_dgn_trade=sum(1 for m in menang if m in per),
               wallet=len(beli))
    md.append(f"- Token berlabel dengan trade awal: {out['token_berlabel_dgn_trade']}; pemenang 10× dengan trade awal: {out['pemenang_dgn_trade']}; wallet pembeli awal: {len(beli)}")
    kand = []
    for w, ms in beli.items():
        kena = len(ms & menang)
        if kena < 2:
            continue
        inf = info[w]
        bundle = sum(1 for x in inf if x[2] or x[3]) / len(inf)
        if bundle > 0.5:
            continue
        usd = [x[1] for x in inf if x[1] > 0]
        cv = statistics.pstdev(usd) / statistics.mean(usd) if len(usd) > 1 and statistics.mean(usd) > 0 else 0
        kand.append(dict(w=w, kena=kena, token=len(ms), rate=kena / len(ms), jeda=statistics.median(x[0] for x in inf), cv=cv))
    out["kandidat"] = len(kand)
    if not kand:
        md += [f"- Kandidat wallet (≥ 2 pemenang, bukan bundler): **0**", ""]
        return md, out
    base = len(menang & set(per)) / max(1, out["token_berlabel_dgn_trade"])
    semua = list(beli.items())
    for k in kand:
        # M6: wallet acak dengan jumlah token sama -> tingkat kena
        sama = [len(ms & menang) / len(ms) for _, ms in semua if len(ms) == k["token"]]
        k["p"] = (sum(1 for x in sama if x >= k["rate"]) + 1) / (len(sama) + 1) if sama else None
    kand.sort(key=lambda k: (-k["kena"], -k["rate"]))
    md += [f"- Kandidat wallet (≥ 2 pemenang, bukan bundler): **{len(kand)}**; tingkat dasar pemenang per token: {base * 100:.1f}%", "",
           "| Wallet (disingkat) | Pemenang | Token dibeli | Tingkat kena | Jeda masuk median (dtk) | CV ukuran | p vs wallet acak |",
           "|---|---|---|---|---|---|---|"]
    for k in kand[:25]:
        md.append(f"| `{k['w'][:4]}…{k['w'][-4:]}` | {k['kena']} | {k['token']} | {k['rate'] * 100:.0f}% | {k['jeda']:.0f} | {k['cv']:.2f} | "
                  + (f"{k['p']:.3f}" if k["p"] is not None else "-") + " |")
    md += ["", "Catatan: pemilihan wallet dan penilaiannya masih di data yang sama (in-sample). Uji sah = ikuti wallet terpilih di token periode sesudahnya.", ""]
    out["top"] = [{k2: v for k2, v in k.items()} for k in kand[:25]]
    return md, out


def main():
    rng = random.Random(SEED)
    tok, buang = muat_token()
    tgl = dt.datetime.now(dt.timezone(dt.timedelta(hours=7))).strftime("%Y-%m-%d")
    md = [f"# MC2/MC3 + penilaian F0 - {tgl}", "",
          f"Skenario: Claude Project memecoin/skenario-mc2-mc3.md. Dijalankan {dt.datetime.fromtimestamp(NOW, dt.timezone.utc):%Y-%m-%d %H:%M} UTC. "
          f"Token setelah pembersihan: {len(tok)}; dibuang: " + ("; ".join(f"{k} {v}" for k, v in buang.items()) or "-"), ""]
    a_md, a = bagian_f0(tok, rng)
    b_md, b, lab = bagian_mc2(tok)
    c_md, c = bagian_mc3(tok, lab, rng)
    md += a_md + b_md + c_md
    HASIL.mkdir(exist_ok=True)
    (HASIL / f"mc2-{tgl}.md").write_text("\n".join(md) + "\n")
    (HASIL / "mc2-ringkas.json").write_text(json.dumps(dict(waktu=NOW, f0=a, mc2=b, mc3={k: v for k, v in c.items() if k != "top"}), indent=1, default=str))
    print("\n".join(md))


if __name__ == "__main__":
    main()
