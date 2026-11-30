"""MC0 probe: cek sumber data memecoin gratis mana yang bisa diakses dari runner GitHub Actions.
Hanya membaca data publik. Tidak ada kunci, tidak ada order. Output: memecoin/hasil/probe.md
"""
import json, pathlib, time, urllib.request

OUT = pathlib.Path(__file__).resolve().parent / "hasil" / "probe.md"
UA = {"User-Agent": "Mozilla/5.0 (research bot)", "Accept": "application/json"}


def get(url, data=None):
    t = time.time()
    try:
        h = dict(UA)
        if data is not None:
            h["Content-Type"] = "application/json"
            data = json.dumps(data).encode()
        r = urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=25)
        body = r.read()
        return r.status, body, time.time() - t
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:300], time.time() - t
    except Exception as e:  # noqa
        return "ERR", str(e).encode()[:300], time.time() - t


rows, sample = [], {}
GT = "https://api.geckoterminal.com/api/v2"
tests = [
    ("geckoterminal new_pools solana", f"{GT}/networks/solana/new_pools?page=1", None),
    ("geckoterminal trending solana", f"{GT}/networks/solana/trending_pools?page=1", None),
    ("geckoterminal dexes solana", f"{GT}/networks/solana/dexes?page=1", None),
    ("dexscreener token-profiles latest", "https://api.dexscreener.com/token-profiles/latest/v1", None),
    ("dexscreener boosts top", "https://api.dexscreener.com/token-boosts/top/v1", None),
    ("pump.fun frontend coins", "https://frontend-api-v3.pump.fun/coins?offset=0&limit=5&sort=created_timestamp&order=DESC&includeNsfw=false", None),
    ("pump.fun frontend v2 coins", "https://frontend-api.pump.fun/coins?offset=0&limit=5&sort=created_timestamp&order=DESC", None),
    ("solana public rpc getSlot", "https://api.mainnet-beta.solana.com", {"jsonrpc": "2.0", "id": 1, "method": "getSlot"}),
    ("jupiter lite price", "https://lite-api.jup.ag/price/v3?ids=So11111111111111111111111111111111111111112", None),
    ("solanatracker public", "https://data.solanatracker.io/tokens/trending", None),
    ("gmgn rank", "https://gmgn.ai/defi/quotation/v1/rank/sol/swaps/1h?orderby=swaps&direction=desc", None),
]
for name, url, data in tests:
    st, body, dt = get(url, data)
    rows.append((name, st, len(body), round(dt, 2)))
    sample[name] = body[:600].decode("utf8", "replace")
    time.sleep(2.5)

# trades satu pool baru (cek apakah alamat wallet tersedia)
try:
    st, body, _ = get(f"{GT}/networks/solana/new_pools?page=1&include=dex")
    pools = json.loads(body)["data"]
    dexes = sorted({p["relationships"]["dex"]["data"]["id"] for p in pools})
    addr = pools[0]["attributes"]["address"]
    time.sleep(2.5)
    st2, b2, dt2 = get(f"{GT}/networks/solana/pools/{addr}/trades")
    tr = json.loads(b2)["data"] if st2 == 200 else []
    rows.append(("geckoterminal pool trades", st2, len(tr), round(dt2, 2)))
    sample["dex di new_pools"] = ", ".join(dexes)
    sample["contoh trade"] = json.dumps(tr[0]["attributes"])[:600] if tr else b2[:300].decode("utf8", "replace")
    # RPC: tanda tangan tertua mint (cek bisa telusuri pembeli awal)
    mint = pools[0]["relationships"]["base_token"]["data"]["id"].split("_", 1)[1]
    time.sleep(2.5)
    st3, b3, dt3 = get("https://api.mainnet-beta.solana.com", {"jsonrpc": "2.0", "id": 1, "method": "getSignaturesForAddress", "params": [mint, {"limit": 1000}]})
    n = len(json.loads(b3).get("result", [])) if st3 == 200 else 0
    rows.append(("solana rpc signatures mint", st3, n, round(dt3, 2)))
except Exception as e:  # noqa
    rows.append(("trades/rpc chain", "ERR", 0, 0))
    sample["trades/rpc chain"] = str(e)

md = ["# MC0 probe sumber data memecoin\n", f"Waktu: {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}\n",
      "| Sumber | Status | Ukuran/jumlah | Detik |", "|---|---|---|---|"]
md += [f"| {a} | {b} | {c} | {d} |" for a, b, c, d in rows]
md.append("\n## Contoh isi\n")
for k, v in sample.items():
    md.append(f"### {k}\n```\n{v}\n```")
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text("\n".join(md))
print("\n".join(md[:20]))
