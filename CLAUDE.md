# Aturan proyek memecoin-desk (subproject 2 "agentic trading")

Repo publik milik Chris: riset dan paper trading memecoin Solana (spot; LP diparkir). Terpisah dari desk Hyperliquid (repo privat xiaowen90/trading-desk). Dipindah ke sini 30 Nov 2026 supaya menit GitHub Actions tidak terbatas. Repo ini PUBLIK: jangan pernah menaruh kunci, alamat wallet pribadi Chris, atau data pribadi apa pun di sini.

## Aturan keras (disetujui Chris di chat 26 Nov 2026; hanya boleh diubah dengan persetujuan eksplisit Chris di chat, Claude/agent tidak boleh merge sendiri perubahan bagian ini)
- M1. Paper saja sampai Chris menyetujui live secara eksplisit di chat. Tidak ada private key / seed phrase di repo, bot, log, atau Telegram. Tidak memakai bot trading pihak ketiga yang memegang dana.
- M2. Tanpa look-ahead: keputusan hanya memakai snapshot saat itu. Label "pemenang" baru dihitung setelah token dilacak 7 hari sejak pertama terlihat.
- M3. Biaya realistis: 3% per sisi (fee DEX/pump.fun + slippage + priority fee); dinaikkan bila data slippage nyata lebih buruk.
- M4. Bebas survivorship bias: token yang mati/rug tetap tercatat; tidak boleh hanya mempelajari token yang sudah sukses.
- M5. Ukuran keberhasilan: expectancy per taruhan setelah biaya, plus persentase pemenang 100x+ yang tertangkap dan total biaya taruhan yang kalah; dinilai minimal setelah 50–100 taruhan.
- M6. Uji melawan versi palsu: filter atau wallet yang lolos harus mengalahkan pembelian acak pada token dengan umur/ukuran sama.
- Setiap angka berasal dari script yang dijalankan; setup harus punya alasan dulu; percobaan gagal/diparkir wajib dicatat (kuburan); Python menghitung, LLM hanya menilai; kunci hanya lewat GitHub Secrets; kalau ragu katakan ragu.

## Cara kerja
- Chris bukan programmer; Bahasa Indonesia; panduan langkah demi langkah.
- Perubahan kode lewat branch + PR; Claude boleh merge PR sendiri dan menjalankan workflow sendiri, kecuali perubahan bagian Aturan keras.
- Piagam dan dokumen riset ada di Claude Project "agentic trading" (`memecoin/00-piagam.md`).

## Peta repo
- `memecoin/mc1_rekam.py` + `memecoin/config/mc1.json`, workflow `mc1-rekam.yml` tiap 15 menit: token baru/trending Solana (GeckoTerminal), trade awal + alamat wallet, harga sampai 7 hari sejak pertama terlihat (Dexscreener), paper F0 (filter arsip #35, modal virtual Rp5 juta).
- Sejak 3 Des 2026 (v2): satu run mengulang perekam tiap 15 menit selama ±110 menit (cron publik tertunda ±2 jam). Saringan v2: suplai tersirat (FDV/harga) tiap snapshot harus cocok < 2× dengan median snapshot sebelumnya; token dengan FDV awal > $50 jt pada umur < 60 menit tidak dilacak; label = `kelipatan_fdv` (FDV puncak / FDV awal Dexscreener) dan hanya dipakai bila `label_cocok` = 1 (rasio harga dan rasio FDV selisih < 2×). Sejak 5 Des 2026 (v4): snapshot dengan likuiditas < $500 (pool mati/LP ditarik) tidak dipakai untuk harga maks, checkpoint (dicatat 0), label, maupun paper (posisi di pool mati 3× berturut = nilai 0); token lama yang puncaknya jatuh di snapshot mati diberi `maks_mati` = 1 dan labelnya tidak dipakai; MC2 menilai buku bayangan ulang sejak 4 Des 21:00 UTC.
- Ekspor tiap 12 jam (atau input `ekspor_aktif=1`): `memecoin/data/aktif.csv.gz` (token yang masih dilacak), `memecoin/data/trades-aktif.csv.gz` (trade awal token aktif), `memecoin/hasil/paper-f0-posisi.csv` dan `paper-f0-log.csv` (jurnal paper F0).
- `memecoin/mc2_studi.py` (workflow `mc2-mc3.yml`, harian): MC2 ciri awal pemenang vs mati + uji beli acak, MC3 wallet pembeli awal pemenang, penilaian F0 vs beli acak. Hasil `memecoin/hasil/mc2-*.md`.
- State di cache Actions (`memecoin/state/`, tidak di-commit). `memecoin/state_seed/`: salinan state dari repo lama, hanya dipakai bila cache kosong.
- Token final → `memecoin/data/token-<bulan>.csv`, trade awal → `memecoin/data/trades/<hari>.csv.gz`. Baris lama (sebelum saringan kewajaran 30 Nov) dengan kelipatan > 1.000 harus dibuang saat analisis.
- Status tiap run: `memecoin/hasil/mc1-status.md/.json`. Ringkasan Telegram 08:00 WIB dikirim oleh repo trading-desk (workflow 76) yang membaca status.json publik ini; repo ini tidak menyimpan secret.
- `memecoin/probe.py`, `probe2.py`: cek sumber data (dijalankan manual).
