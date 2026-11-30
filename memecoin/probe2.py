"""MC0b probe: bentuk data endpoint pump.fun v3 + Dexscreener tokens. Output memecoin/hasil/probe2.md"""
import json, pathlib, time, urllib.request
OUT = pathlib.Path(__file__).resolve().parent / "hasil" / "probe2.md"
H = {"User-Agent": "Mozilla/5.0 (research bot)", "Accept": "application/json"}
P = "https://frontend-api-v3.pump.fun"

def get(url):
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers=H), timeout=25)
        return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:300]
    except Exception as e:
        return "ERR", str(e).encode()

md = ["# MC0b probe endpoint pump.fun v3\n"]
def cek(nama, url, n=1500):
    st, b = get(url)
    md.append(f"## {nama}\n`{url}` → {st}, {len(b)} byte\n```\n{b[:n].decode('utf8','replace')}\n```")
    time.sleep(2)
    try:
        return json.loads(b)
    except Exception:
        return None

top = cek("coins by market_cap", f"{P}/coins?offset=0&limit=3&sort=market_cap&order=DESC&includeNsfw=false", 3000)
mint = None
if isinstance(top, list) and top:
    mint = top[0]["mint"]
elif isinstance(top, dict):
    for k in ("coins", "data"):
        if isinstance(top.get(k), list) and top[k]:
            mint = top[k][0]["mint"]
cek("coins graduated (complete)", f"{P}/coins?offset=0&limit=2&sort=last_trade_timestamp&order=DESC&complete=true")
cek("king of the hill", f"{P}/coins/king-of-the-hill?includeNsfw=false")
cek("currently live / for-you", f"{P}/coins/for-you?offset=0&limit=2&includeNsfw=false")
new = cek("coins newest", f"{P}/coins?offset=0&limit=2&sort=created_timestamp&order=DESC&includeNsfw=false")
for m in [mint] + ([new[0]["mint"]] if isinstance(new, list) and new else []):
    if not m:
        continue
    cek(f"coin detail {m}", f"{P}/coins/{m}")
    cek(f"trades all {m} offset0", f"{P}/trades/all/{m}?limit=5&offset=0&minimumSize=0")
    cek(f"trades count {m}", f"{P}/trades/count/{m}?minimumSize=0")
    cek(f"candles {m}", f"{P}/candlesticks/{m}?offset=0&limit=3&timeframe=5", 800)
    cek(f"dexscreener tokens {m}", f"https://api.dexscreener.com/tokens/v1/solana/{m}", 1500)
    cek(f"geckoterminal token pools {m}", f"https://api.geckoterminal.com/api/v2/networks/solana/tokens/{m}/pools?page=1", 800)
cek("geckoterminal ohlcv contoh (pool trending #1)", "https://api.geckoterminal.com/api/v2/networks/solana/trending_pools?page=1", 400)
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text("\n".join(md))
