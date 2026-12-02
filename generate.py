#!/usr/bin/env python3
"""
Meteo Map Uzbekistan - data.json generatori.

- 19x37 = 703 nuqta (kamaytirilmaydi), 4 model, 3 soatlik 24 kadr (3 kun).
- Open-Meteo bepul limiti: 600 chaqiruv/daqiqa. Skript daqiqasiga <= PER_MIN (500)
  chaqiruv yuboradi: xarita bo'laklarga bo'linadi, limit to'lsa keyingi daqiqani kutadi.
- Xato bo'lsa eski data.json saqlanib qoladi.
"""
import base64, json, math, os, sys, time
from array import array
from datetime import datetime, timezone

import requests

# ---------- SOZLAMALAR (index.html bilan bir xil bo'lishi shart) ----------
R, C, NF = 19, 37, 24
NP = R * C
LAT0, LON0, LAT1, LON1 = 36.99679506289477, 55.998613833203024, 45.596891962756125, 73.00102100883107
MISS = 65535
UPD_MIN = [140, 540, 1290]           # UTC daqiqa: 02:20, 09:00, 21:30 = Toshkent 07:20, 14:00, 02:30
MODELS = ["ecmwf_ifs025", "ecmwf_aifs025_single", "icon_global", "gfs_global"]

PER_MIN = int(os.environ.get("PER_MIN", 500))   # daqiqasiga chaqiruv (limit 600)
CHUNKS_PER_MODEL = 8                             # 703 nuqta -> 8 bo'lak (~88 nuqta)
MIN_OK = 0.95                                    # modelda kamida 95% nuqta bo'lsa qabul qilinadi
OUT = os.environ.get("OUT", "data.json")
KEY = os.environ.get("OPENMETEO_KEY")           # tijoriy kalit bo'lsa (ixtiyoriy)
API = ("https://customer-api.open-meteo.com/v1/forecast" if KEY else "https://api.open-meteo.com/v1/forecast")

S = requests.Session()
S.headers["User-Agent"] = "meteo-map-uz/1.0 (kuzatuv_meteo)"


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Quota(Exception):
    pass


class Limiter:
    def __init__(self, per_min):
        self.per, self.start, self.used = per_min, time.time(), 0

    def take(self, n):
        now = time.time()
        if now - self.start >= 60:
            self.start, self.used = now, 0
        if self.used + n > self.per:
            w = 61 - (now - self.start)
            log(f"daqiqalik limit to'ldi, {w:.0f}s kutilmoqda")
            time.sleep(max(w, 0))
            self.start, self.used = time.time(), 0
        self.used += n


def grid():
    pts = []
    for r in range(R):
        for c in range(C):
            pts.append((round(LAT0 + r * (LAT1 - LAT0) / (R - 1), 4), round(LON0 + c * (LON1 - LON0) / (C - 1), 4)))
    return pts


def last_slot(now_ms):
    d = datetime.fromtimestamp(now_ms / 1000, timezone.utc)
    day = int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)
    cand = [day + i * 86400000 + m * 60000 for i in (-1, 0, 1) for m in UPD_MIN]
    return max(x for x in cand if x <= now_ms)


def tashkent_date(now_ms):
    return datetime.fromtimestamp(now_ms / 1000 + 5 * 3600, timezone.utc).strftime("%Y-%m-%d")


def fetch_chunk(model, pts, lim):
    params = {
        "latitude": ",".join(str(p[0]) for p in pts),
        "longitude": ",".join(str(p[1]) for p in pts),
        "hourly": "precipitation,snowfall",
        "models": model,
        "forecast_days": 4,
        "timezone": "Asia/Tashkent",
    }
    if KEY:
        params["apikey"] = KEY
    for attempt in range(5):
        lim.take(len(pts))
        try:
            r = S.get(API, params=params, timeout=90)
        except requests.RequestException as e:
            log("tarmoq xatosi:", e)
            time.sleep(5 * (attempt + 1))
            continue
        if r.status_code == 200:
            j = r.json()
            return j if isinstance(j, list) else [j]
        reason = ""
        try:
            reason = str(r.json().get("reason", ""))
        except Exception:
            pass
        if r.status_code == 429:
            if "minutely" in reason.lower():
                log("429 minutely, 65s kutish")
                time.sleep(65)
                lim.start, lim.used = time.time(), 0
                continue
            raise Quota(reason or "429")
        if 400 <= r.status_code < 500:
            log(f"{model}: {r.status_code} {reason}")
            return None
        time.sleep(5 * (attempt + 1))
    return None


def pick(h, name, model):
    return h.get(name) or h.get(f"{name}_{model}")


def fetch_model(model, pts, lim):
    tot, rain, snow = (array("H", [MISS]) * (NP * NF) for _ in range(3))
    n = math.ceil(NP / CHUNKS_PER_MODEL)
    ok = 0
    for s in range(0, NP, n):
        sub = pts[s:s + n]
        res = fetch_chunk(model, sub, lim)
        if not res or len(res) != len(sub):
            log(f"{model}: bo'lak {s}-{s + len(sub)} olinmadi")
            continue
        for i, loc in enumerate(res):
            h = loc.get("hourly", {})
            pr, sf = pick(h, "precipitation", model), pick(h, "snowfall", model)
            if not pr or len(pr) < 3 * NF + 1:
                continue
            p, good = s + i, True
            row = []
            for k in range(NF):
                a = pr[3 * k + 1:3 * k + 4]
                b = (sf[3 * k + 1:3 * k + 4] if sf else [0, 0, 0])
                if any(x is None for x in a) or any(x is None for x in b):
                    row.append(None)
                    continue
                t = sum(a)
                sn = min(t, sum(b) / 0.7)          # snowfall sm -> mm suv ekvivalenti
                row.append((t, t - sn, sn))
            if all(x is None for x in row):
                continue
            ok += 1
            for k, x in enumerate(row):
                if x is None:
                    continue
                for arr, v in zip((tot, rain, snow), x):
                    arr[p * NF + k] = max(0, min(65534, int(round(v * 100))))
        log(f"{model}: {min(s + n, NP)}/{NP} nuqta")
    return ok / NP, tot, rain, snow


def b64(a):
    if sys.byteorder == "big":
        a = array("H", a)
        a.byteswap()
    return base64.b64encode(a.tobytes()).decode()


def main():
    now_ms = int(time.time() * 1000)
    t0 = tashkent_date(now_ms)
    pts, lim = grid(), Limiter(PER_MIN)
    old = None
    try:
        with open(OUT, encoding="utf-8") as f:
            old = json.load(f)
    except Exception:
        pass
    keep = old if old and old.get("t0") == t0 and old.get("R") == R and old.get("C") == C and old.get("NF") == NF else None

    ids, d, r, s = [], [], [], []
    try:
        for m in MODELS:
            frac, tot, rain, snow = fetch_model(m, pts, lim)
            if frac >= MIN_OK:
                ids.append(m); d.append(b64(tot)); r.append(b64(rain)); s.append(b64(snow))
                log(f"{m}: OK ({frac:.0%})")
            elif keep and m in keep.get("ids", []) and keep.get("r"):
                i = keep["ids"].index(m)
                ids.append(m); d.append(keep["d"][i]); r.append(keep["r"][i]); s.append(keep["s"][i])
                log(f"{m}: yangi ma'lumot yetarli emas ({frac:.0%}), eskisi qoldirildi")
            else:
                log(f"{m}: tashlab ketildi ({frac:.0%})")
    except Quota as e:
        log("LIMIT TUGADI:", e)
        sys.exit(1)

    if not ids:
        log("Hech qaysi model olinmadi, data.json o'zgartirilmadi")
        sys.exit(1)

    out = {"R": R, "C": C, "NF": NF, "t0": t0, "ids": ids, "d": d, "r": r, "s": s,
           "saved": now_ms, "slot": last_slot(now_ms)}
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    os.replace(tmp, OUT)
    log(f"Tayyor: {len(ids)} model, {os.path.getsize(OUT) // 1024} KB")


if __name__ == "__main__":
    main()
