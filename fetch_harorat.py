#!/usr/bin/env python3
"""HARORAT uchun (yog‘in fetch fayliga aloqasi yo‘q). temp.json yaratadi: 4 modelning 3 soatlik o'rtacha harorati (19x37 to'r, 3 kun).
Brauzer APIga umuman murojaat qilmaydi — faqat shu skript, kuniga 2 marta (04:00 va 15:00 Toshkent).
Ishlatish:  OPENMETEO_KEY=xxxx python3 harorat/fetch_harorat.py [--only-if-missing] [--force]
"""
import os, sys, json, time, base64, array, urllib.request, urllib.parse, urllib.error
import datetime as dt

LAT0, LAT1 = 36.99679506289477, 45.596891962756125
LON0, LON1 = 55.998613833203024, 73.00102100883107
R, C, NF = 19, 37, 24
MODELS = ['ecmwf_ifs025', 'ecmwf_aifs025_single', 'icon_global', 'gfs_global']
UPD_UTC_MIN = [600, 1380]          # 10:00 va 23:00 UTC = 15:00 va 04:00 Toshkent
OFF = 80                            # saqlash: (T+80)*100 -> Uint16
MISS = 65535
OUT = os.environ.get('TEMP_OUT', 'temp.json')
KEY = os.environ.get('OPENMETEO_KEY', '').strip()
CHUNK = int(os.environ.get('CHUNK', '90'))             # bir so'rovdagi nuqtalar
BUDGET_PER_MIN = int(os.environ.get('BUDGET_PER_MIN', '380'))  # daqiqasiga so'rov birligi (nuqta × model); limit 400–500 dan past
URL = ('https://customer-api.open-meteo.com/v1/forecast' if KEY
       else 'https://api.open-meteo.com/v1/forecast')


def last_slot(now_ms):
    day = now_ms // 86400000 * 86400000
    cand = [day + i * 86400000 + m * 60000 for i in (-1, 0, 1) for m in UPD_UTC_MIN]
    return max(x for x in cand if x <= now_ms)


def grid():
    pts = []
    for r in range(R):
        la = LAT0 + r * (LAT1 - LAT0) / (R - 1)
        for c in range(C):
            lo = LON0 + c * (LON1 - LON0) / (C - 1)
            pts.append((round(la, 4), round(lo, 4)))
    return pts


def call(chunk):
    global KEY, URL
    q = {
        'latitude': ','.join(str(p[0]) for p in chunk),
        'longitude': ','.join(str(p[1]) for p in chunk),
        'hourly': 'temperature_2m',
        'models': ','.join(MODELS),
        'timezone': 'Asia/Tashkent',
        'forecast_days': 3,
    }
    if KEY:
        q['apikey'] = KEY
    url = URL + '?' + urllib.parse.urlencode(q, safe=',')
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=90) as r:
                j = json.load(r)
            return j if isinstance(j, list) else [j]
        except urllib.error.HTTPError as e:
            body = ''
            try:
                body = e.read().decode('utf-8', 'replace')[:300]
            except Exception:
                pass
            print('HTTP %s: %s' % (e.code, body), file=sys.stderr)
            if KEY and e.code in (400, 401, 403):  # kalit hali faollashmagan bo'lishi mumkin (2 soatgacha)
                print('API kalit qabul qilinmadi — bepul API ga o‘tilmoqda', file=sys.stderr)
                KEY = ''
                URL = 'https://api.open-meteo.com/v1/forecast'
                q.pop('apikey', None)
                url = URL + '?' + urllib.parse.urlencode(q, safe=',')
                continue
            if e.code == 429 and attempt < 3:      # daqiqalik limit: kutib, qayta uriniladi
                print('429 — 65 s kutiladi', file=sys.stderr)
                time.sleep(65)
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt < 3:
                time.sleep(10)
                continue
            raise


def three_hour_mean(h):
    out = []
    for k in range(NF):
        v = [x for x in h[3 * k:3 * k + 3] if x is not None]
        out.append(sum(v) / len(v) if v else None)
    return out


def enc(vals):
    a = array.array('H')
    for v in vals:
        a.append(MISS if v is None else max(0, min(65534, int(round((v + OFF) * 100)))))
    if sys.byteorder == 'big':
        a.byteswap()
    return base64.b64encode(a.tobytes()).decode()


def main():
    now = int(time.time() * 1000)
    slot = last_slot(now)
    if os.path.exists(OUT) and '--force' not in sys.argv:
        try:
            old = json.load(open(OUT))
            if '--only-if-missing' in sys.argv:
                print('temp.json bor — 17:30 boshlang‘ich yurish kerak emas'); return 0
            if old.get('slot') == slot:
                print('Bu slot uchun ma’lumot bor — API ga murojaat qilinmadi (limit tejaldi)'); return 0
        except Exception:
            pass
    pts = grid()
    per_model = {m: [] for m in MODELS}      # har model: NP * NF
    for i in range(0, len(pts), CHUNK):
        chunk = pts[i:i + CHUNK]
        res = call(chunk)
        if len(res) != len(chunk):
            raise RuntimeError('Javob uzunligi mos emas')
        for loc in res:
            h = loc['hourly']
            for m in MODELS:
                arr = h.get('temperature_2m_' + m) or (h.get('temperature_2m') if len(MODELS) == 1 else None)
                per_model[m].extend(three_hour_mean(arr[:3 * NF]) if arr else [None] * NF)
        print('olindi: %d/%d' % (min(i + CHUNK, len(pts)), len(pts)))
        if i + CHUNK < len(pts):
            time.sleep(len(chunk) * len(MODELS) / BUDGET_PER_MIN * 60)     # daqiqalik limitdan oshmaslik uchun sekin
    today = (dt.datetime.utcnow() + dt.timedelta(hours=5)).date()
    ids = [m for m in MODELS if any(v is not None for v in per_model[m])]
    if not ids:
        raise RuntimeError('Hech bir model ma’lumot bermadi — eski temp.json saqlandi')
    out = {'v': 1, 'R': R, 'C': C, 'NF': NF, 't0': today.isoformat() + 'T00:00',
           'ids': ids, 'd': [enc(per_model[m]) for m in ids],
           'saved': now, 'slot': slot}
    tmp = OUT + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(out, f, separators=(',', ':'))
    os.replace(tmp, OUT)                      # xato bo'lsa eski fayl buzilmaydi
    print('Saqlandi:', OUT, ids)
    return 0


if __name__ == '__main__':
    sys.exit(main())
