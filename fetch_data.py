#!/usr/bin/env python3
"""Open-Meteo'dan prognozni yuklab, data.json ga yozadi (GitHub Actions kuniga 2 marta ishga tushiradi).
R, C, NF qiymatlari index.html dagi bilan BIR XIL bo'lishi shart."""
import json, base64, time, sys, array, urllib.request, urllib.parse, urllib.error, os

MODELS = ['ecmwf_ifs025', 'ecmwf_aifs025_single', 'icon_global', 'gfs_global']
R, C, NF = 19, 37, 24
LAT0, LON0, LAT1, LON1 = 36.99679506289477, 55.998613833203024, 45.596891962756125, 73.00102100883107
BASE = 'https://api.open-meteo.com/v1/forecast'
B, PAUSE, MISS = 40, 8, 65535
UPD_UTC = [9.5, 21.5]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data.json')


def fetch_json(url):
    for a in range(6):
        try:
            with urllib.request.urlopen(url, timeout=90) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            wait = 65 if e.code == 429 else 10 * (a + 1)
            print(f'HTTP {e.code}, {wait}s kutiladi', file=sys.stderr)
            if e.code == 400:
                raise
            time.sleep(wait)
        except Exception as e:
            print('Xato:', e, file=sys.stderr)
            time.sleep(10 * (a + 1))
    raise RuntimeError('So\'rov bajarilmadi')


def b64(arr):
    a = array.array('H', arr)
    if sys.byteorder == 'big':
        a.byteswap()
    return base64.b64encode(a.tobytes()).decode()


def last_slot(now_ms):
    day = now_ms - now_ms % 86400000
    s = [day + i * 86400000 + int(h * 3600000) for i in (-1, 0, 1) for h in UPD_UTC]
    return max(x for x in sorted(s) if x <= now_ms)


def main():
    NP = R * C
    la = [round(LAT0 + r * (LAT1 - LAT0) / (R - 1), 3) for r in range(R) for c in range(C)]
    lo = [round(LON0 + c * (LON1 - LON0) / (C - 1), 3) for r in range(R) for c in range(C)]
    M = len(MODELS)
    out = [[MISS] * (NP * NF) for _ in range(M)]
    t0 = None
    for s in range(0, NP, B):
        idx = list(range(s, min(NP, s + B)))
        q = urllib.parse.urlencode({
            'latitude': ','.join(str(la[i]) for i in idx), 'longitude': ','.join(str(lo[i]) for i in idx),
            'hourly': 'precipitation', 'models': ','.join(MODELS), 'forecast_days': '4',
            'timezone': 'Asia/Tashkent', 'precipitation_unit': 'mm'})
        j = fetch_json(BASE + '?' + q)
        arr = j if isinstance(j, list) else [j]
        if len(arr) != len(idx):
            raise RuntimeError('Javob nuqtalari soni mos emas')
        for n, o in enumerate(arr):
            h = o['hourly']
            t0 = t0 or h['time'][0]
            p = idx[n]
            for mi, m in enumerate(MODELS):
                a = h.get('precipitation_' + m)
                if not a:
                    continue
                for k in range(NF):
                    v = a[3 * k + 1:3 * k + 4]
                    if len(v) == 3 and None not in v:
                        out[mi][p * NF + k] = min(MISS - 1, round(sum(v) * 100))
        print(f'{idx[-1] + 1}/{NP}')
        time.sleep(PAUSE)
    ids, data = [], []
    for m, d in zip(MODELS, out):
        miss = sum(1 for x in d if x == MISS) / len(d)
        print(m, 'yetishmayotgan:', f'{miss:.1%}')
        if miss < 0.05:
            ids.append(m)
            data.append(d)
    if len(ids) < 2:
        raise RuntimeError('Kamida 2 ta model kerak; data.json o\'zgartirilmadi')
    now = int(time.time() * 1000)
    obj = {'slot': last_slot(now), 't0': t0, 'ids': ids, 'R': R, 'C': C, 'NF': NF, 'saved': now, 'd': [b64(d) for d in data]}
    tmp = OUT + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(obj, f, separators=(',', ':'))
    os.replace(tmp, OUT)
    print('data.json yozildi:', ids)


if __name__ == '__main__':
    main()
