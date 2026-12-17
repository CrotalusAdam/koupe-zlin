#!/usr/bin/env python3
"""Sledování nabídek k prodeji (byty a domy) ve Zlínském kraji.
Stahuje nabídky, drží historii cen, dohledá vybavení, polohu a vzdálenost od centra Zlína
a chystá data pro web (docs/data.json)."""
import datetime as dt, json, math, pathlib, re, statistics, time, unicodedata
import urllib.parse as up, urllib.robotparser
from zoneinfo import ZoneInfo
import requests, yaml
from bs4 import BeautifulSoup

ROOT = pathlib.Path(__file__).resolve().parent
CFG = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
DATA, DOCS = ROOT / "data", ROOT / "docs"
DATA.mkdir(exist_ok=True); DOCS.mkdir(exist_ok=True)
NOW = dt.datetime.now(ZoneInfo("Europe/Prague"))
TODAY = NOW.date().isoformat()
PRICE_MIN, PRICE_CAP = CFG.get("price_min", 500_000), CFG.get("price_cap", 12_000_000)
PRICE_KEYS = ("price", "priceCzk", "price_czk", "priceTotal", "cena")
CENTER = CFG["center"]

S = requests.Session()
S.headers.update({"User-Agent": CFG["user_agent"], "Accept-Language": "cs-CZ,cs;q=0.9"})
_robots = {}

# ---------- pomocné funkce ----------
def load(p, default):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default

def save(p, obj):
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")

def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s.lower()).strip()

def med(xs):
    xs = [x for x in xs if x]
    return round(statistics.median(xs)) if xs else None

def haversine(a, b, c, d):
    r = math.radians
    h = math.sin(r(c - a) / 2) ** 2 + math.cos(r(a)) * math.cos(r(c)) * math.sin(r(d - b) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))

def int_price(x):
    if isinstance(x, dict):
        x = x.get("value_raw") or x.get("value") or x.get("amount")
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        v = int(x)
    else:
        m = re.search(r"\d[\d \xa0.]*", str(x or ""))
        v = int(re.sub(r"\D", "", m.group())) if m else None
    return v if v and 100_000 <= v <= 100_000_000 else None

DISP_RE = re.compile(r"(?<![\d.])(?:disp_)?([1-9])\s*(?:\+|_)\s*(kk|1)\b")
def disp_of(text):
    t = norm(text)
    m = DISP_RE.search(t)
    if m:
        return f"{m.group(1)}+{m.group(2)}"
    if "garson" in t:
        return "1+kk"
    if "atyp" in t:
        return "atyp"
    return None

def kind_of(text):
    t = norm(text)
    return "dum" if re.search(r"\b(dum|domu|domek|vila|vily|chalup|usedlost|rodinn)", t) else "byt"

# čísla před m²; "(?<![\d+,.])" brání tomu, aby se "2+1 120 m²" přečetlo jako 1120 m²
M2_RE = re.compile(r"(?<![\d+,.])(\d{1,3}(?:[ \xa0]\d{3})*(?:[.,]\d+)?)\s*m(?:2|²)", re.I)
def areas_of(text):
    """Vrátí (užitná plocha, pozemek) z textu inzerátu."""
    t, area, land = str(text or ""), None, None
    for m in M2_RE.finditer(t):
        v = float(re.sub(r"[ \xa0]", "", m.group(1)).replace(",", "."))
        before = norm(t[max(0, m.start() - 30):m.start()])
        if "pozem" in before or "zahrad" in before:
            land = land or v
        elif area is None and 10 <= v <= 1000:
            area = v
    return area, land

FLOOR_RE = re.compile(r"(?<!\d)(\d{1,2})\s*\.\s*(?:np\b|nadzemni|podlazi|patr)")
def floor_of(t):
    """Patro z normalizovaného textu (0 = přízemí)."""
    m = FLOOR_RE.search(t)
    if m:
        return int(m.group(1))
    return 0 if "prizemi" in t else None

FEATS = {"balkon": ("balkon", "lodzi", "lodgi", "teras"),
         "parking": ("parkov", "garaz"),
         "vytah": ("vytah",)}
def features_of(t):
    f = {}
    for k, words in FEATS.items():
        if any(w in t for w in words) and not any(f"bez {w}" in t for w in words):
            f[k] = True
    return f

PSC_RE = re.compile(r"\b\d{3}\s?\d{2}\b")
def clean_loc(s):
    s = PSC_RE.sub(" ", str(s or ""))
    return re.sub(r"\s+", " ", s).strip(" ,-")

LAT_RE = re.compile(r'"(?:lat|latitude|gpsLat|gps_lat)"\s*:\s*"?(\d{2}\.\d{3,})')
LON_RE = re.compile(r'"(?:lon|lng|longitude|gpsLon|gps_lon)"\s*:\s*"?(\d{2}\.\d{3,})')
def geo_from_html(html):
    a, b = LAT_RE.search(html), LON_RE.search(html)
    if a and b:
        la, lo = float(a.group(1)), float(b.group(1))
        if 48.5 < la < 51.1 and 12 < lo < 19:
            return la, lo
    return None, None

# ---------- síť ----------
def robots_ok(url):
    p = up.urlparse(url); base = f"{p.scheme}://{p.netloc}"
    if base not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = S.get(base + "/robots.txt", timeout=20)
            rp.parse(r.text.splitlines() if r.ok else [])
        except requests.RequestException:
            rp.parse([])
        _robots[base] = rp
    return _robots[base].can_fetch(S.headers["User-Agent"], url)

def fetch(url):
    time.sleep(CFG.get("delay_s", 4))
    r = S.get(url, timeout=30); r.raise_for_status()
    return r.text

def page_url(url, mode, i):
    if i == 0 or mode == "none":
        return url
    p = up.urlparse(url)
    if mode == "bazos":
        return p._replace(path=p.path.rstrip("/") + f"/{i * 20}/").geturl()
    if mode.startswith("query:"):
        q = dict(up.parse_qsl(p.query)); q[mode.split(":", 1)[1]] = str(i + 1)
        return p._replace(query=up.urlencode(q, safe="+,")).geturl()
    return url

# ---------- parsery výpisů ----------
def parse_bazos(html, src):
    out = []
    for it in BeautifulSoup(html, "html.parser").select("div.inzeraty"):
        a = it.select_one("h2.nadpis a")
        if not a:
            continue
        url = up.urljoin(src["url"], a["href"])
        m = re.search(r"/inzerat/(\d+)", url)
        pr, loc, desc = (it.select_one(c) for c in (".inzeratycena", ".inzeratylok", ".popis"))
        title = a.get_text(" ", strip=True)
        out.append(dict(uid=m.group(1) if m else url, url=url, title=title,
                        price=int_price(pr.get_text() if pr else None),
                        locality=loc.get_text(" ", strip=True) if loc else "",
                        text=title + " " + (desc.get_text(" ", strip=True) if desc else "")))
    return out

def parse_idnes(html, src):
    out = []
    for it in BeautifulSoup(html, "html.parser").select(".c-products__item"):
        a = it.select_one("a.c-products__link") or it.find("a", href=True)
        if not a:
            continue
        url = up.urljoin(src["url"], a["href"])
        m = re.search(r"/([0-9a-f]{24})/?", url)
        t, pr, loc = (it.select_one(c) for c in (".c-products__title", ".c-products__price", ".c-products__info"))
        title = (t or a).get_text(" ", strip=True)
        out.append(dict(uid=m.group(1) if m else url, url=url, title=title,
                        price=int_price(pr.get_text() if pr else None),
                        locality=loc.get_text(" ", strip=True) if loc else "", text=title))
    return out

def walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)

def flat_text(v):
    if isinstance(v, dict):
        return ", ".join(t for t in (flat_text(x) for x in v.values()) if t)
    return v if isinstance(v, str) else ""

def find_geo(d, depth=0):
    if not isinstance(d, dict) or depth > 2:
        return None, None
    for a, b in (("lat", "lng"), ("lat", "lon"), ("latitude", "longitude"), ("gps_lat", "gps_lon")):
        if isinstance(d.get(a), (int, float)) and isinstance(d.get(b), (int, float)):
            return d[a], d[b]
    for k in ("gps", "geo", "location", "coordinates", "locality", "address"):
        la, lo = find_geo(d.get(k), depth + 1)
        if la:
            return la, lo
    return None, None

def num_of(d, keys):
    return next((float(d[k]) for k in keys if isinstance(d.get(k), (int, float)) and not isinstance(d.get(k), bool)), None)

def parse_embedded(html, src):
    """Obecný parser: najde v JSON datech stránky (Next.js, JSON-LD) objekty, které vypadají jako inzerát."""
    host = up.urlparse(src["url"]).netloc
    blobs = []
    for s in BeautifulSoup(html, "html.parser").find_all("script"):
        if s.get("id") == "__NEXT_DATA__" or "json" in (s.get("type") or ""):
            try:
                blobs.append(json.loads(s.string or ""))
            except ValueError:
                pass
    out = {}
    for b in blobs:
        for d in walk(b):
            price = next((int_price(d[k]) for k in PRICE_KEYS if k in d and int_price(d[k])), None)
            link = d.get("url") or d.get("uri") or d.get("detailUrl") or d.get("absoluteUrl")
            uid = d.get("hash_id") or d.get("id") or link
            if not (price and isinstance(link, str) and uid):
                continue
            if not link.startswith(("http", "/")):
                link = src.get("link_prefix", "") + link
            link = up.urljoin(src["url"], link)
            if up.urlparse(link).netloc != host:
                continue
            text = " ".join(flat_text(d.get(k)) for k in
                            ("name", "title", "headline", "disposition", "description", "imageAltText"))
            la, lo = find_geo(d)
            out[str(uid)] = dict(uid=str(uid), url=link, title=text.strip()[:140] or link, price=price,
                                 area=num_of(d, ("surface", "usable_area", "usableArea", "floorArea", "area", "floorSize")),
                                 land=num_of(d, ("surfaceLand", "estate_area", "estateArea", "landArea")),
                                 lat=la, lon=lo, text=text,
                                 locality=flat_text(d.get("locality") or d.get("address") or d.get("areaServed")))
    return list(out.values())

PARSERS = {"bazos": parse_bazos, "idnes": parse_idnes, "embedded": parse_embedded}

def run_source(src):
    if not robots_ok(src["url"]):
        return [], "skipped", "robots.txt nepovoluje automatický přístup – použijte hlídání přímo na portálu"
    host, found = up.urlparse(src["url"]).netloc, {}
    for i in range(src.get("max_pages", 8)):
        url = page_url(src["url"], src.get("paging", "none"), i)
        if not robots_ok(url):
            break
        try:
            items = PARSERS[src["parser"]](fetch(url), src)
        except requests.RequestException:
            if i == 0:
                raise
            break
        new = 0
        for x in items:
            x["id"] = f"{host}:{x.pop('uid')}"
            if x["id"] not in found:
                found[x["id"]] = x; new += 1
        if not new:
            break
    return list(found.values()), "ok", f"{len(found)} nabídek"

# ---------- obohacení ----------
def enrich(l, src):
    text = l.pop("text", "") or ""
    blob = " ".join(str(x or "") for x in (l.get("title"), text, l.get("locality")))
    t = norm(blob)
    area, land = areas_of(blob)
    l.update(kind=src.get("kind") or kind_of(blob), disp=l.get("disp") or disp_of(blob),
             area=l.get("area") or area, land=l.get("land") or land, floor=floor_of(t),
             feat=features_of(t), locality=clean_loc(l.get("locality")))
    return l

def detail_info(url):
    html = fetch(url)
    la, lo = geo_from_html(html)
    soup = BeautifulSoup(html, "html.parser")
    for s in soup(["script", "style", "noscript", "header", "footer", "nav"]):
        s.decompose()
    return soup.get_text(" ", strip=True)[:30000], la, lo

def add_details(db):
    """Otevře detail nových inzerátů (s limitem na běh) a doplní vybavení, patro, plochu a polohu."""
    todo = sorted((r for r in db.values() if r.get("active") and not r.get("detail")),
                  key=lambda r: r["first_seen"], reverse=True)
    for r in todo[:CFG.get("detail_limit", 60)]:
        if not robots_ok(r["url"]):
            r["detail"] = "robots"; continue
        try:
            text, la, lo = detail_info(r["url"])
        except Exception:
            r["detail"] = "error"; continue
        t = norm(text)
        area, land = areas_of(text)
        r["feat"] = {**r.get("feat", {}), **features_of(t)}
        r["area"] = r.get("area") or area
        r["land"] = r.get("land") or land
        r["disp"] = r.get("disp") or disp_of(text)
        if r.get("floor") is None:
            r["floor"] = floor_of(t)
        if la and not r.get("lat"):
            r.update(lat=la, lon=lo, geo="presne")
        r["detail"] = "ok"

def geo_candidates(loc):
    loc = re.sub(r",?\s*okres\s+[^,]+", "", loc, flags=re.I).strip(" ,")
    parts = [p.strip() for p in re.split(r",| - | – ", loc) if p.strip()]
    out = []
    for c in [", ".join(parts)] + parts[::-1]:
        if c and c not in out:
            out.append(c)
    return out[:3]

def geocode(q, cache):
    if q in cache:
        return cache[q]
    time.sleep(1.1)  # pravidla Nominatim: max. 1 dotaz za sekundu
    try:
        r = S.get("https://nominatim.openstreetmap.org/search", timeout=20,
                  params={"q": q, "format": "json", "limit": 1, "countrycodes": "cz",
                          "viewbox": "17.0,49.6,18.6,48.8"})
        hit = r.json()
    except Exception:
        return None  # nezapisuje se do cache, zkusí se příště
    cache[q] = [float(hit[0]["lat"]), float(hit[0]["lon"])] if hit else None
    return cache[q]

def add_geo(db, cache):
    left = CFG.get("geocode_limit", 80)
    for r in db.values():
        if r.get("lat") or not r.get("active") or not r.get("locality"):
            continue
        for q in geo_candidates(r["locality"]):
            if q not in cache:
                if left <= 0:
                    return
                left -= 1
            hit = geocode(q, cache)
            if hit:
                r.update(lat=hit[0], lon=hit[1], geo="obec"); break

def rent_info():
    rc = CFG.get("rent", {})
    fb = rc.get("fallback_ppm", 280)
    out = dict(small=fb, mid=fb, large_factor=rc.get("large_factor", 0.9),
               source="výchozí hodnota z config.yaml", d=None)
    try:
        last = S.get(rc["url"], timeout=20).json()["market"][-1]
        s = (last.get("1+kk / 1+1") or {}).get("ppm")
        m = (last.get("2+kk / 2+1") or {}).get("ppm")
        if s or m:
            out.update(small=s or m, mid=m or s, source="medián nabídek ze stránky najem-zlin", d=last["d"])
    except Exception:
        pass
    return out

# ---------- běh ----------
def main():
    db = load(DATA / "listings.json", {})
    market = load(DATA / "market.json", [])
    geo = load(DATA / "geo.json", {})
    status = []

    for src in CFG["sources"]:
        try:
            items, st, msg = run_source(src)
        except Exception as e:
            items, st, msg = [], "error", f"{type(e).__name__}: {e}"[:200]
        kept = set()
        for l in items:
            if not l.get("price") or not PRICE_MIN <= l["price"] <= PRICE_CAP:
                continue
            l = enrich(l, src)
            kept.add(l["id"])
            rec = db.get(l["id"])
            if rec is None:
                rec = {**l, "source": src["name"], "first_seen": TODAY,
                       "history": [{"d": TODAY, "p": l["price"]}]}
            else:
                if rec["history"][-1]["p"] != l["price"]:
                    rec["history"].append({"d": TODAY, "p": l["price"]})
                feat = {**rec.get("feat", {}), **l.pop("feat")}
                rec.update({k: v for k, v in l.items() if v is not None}, feat=feat)
            rec.update(last_seen=TODAY, active=True)
            db[l["id"]] = rec
        if st == "ok":  # stažené nabídky označ jen u zdroje, který dnes proběhl v pořádku
            for k, rec in db.items():
                if rec.get("source") == src["name"] and k not in kept:
                    rec["active"] = False
        status.append(dict(name=src["name"], status=st, msg=msg, kept=len(kept), url=src["url"]))
        print(f"[{st}] {src['name']}: {msg}; po filtru {len(kept)}")

    add_details(db)
    add_geo(db, geo)

    for r in db.values():
        r["km"] = round(haversine(r["lat"], r["lon"], CENTER["lat"], CENTER["lon"]), 1) if r.get("lat") else None
        r["ppm"] = round(r["price"] / r["area"]) if r.get("area") else None

    # Kč/m² ve srovnání s okolím: medián stejného typu do 3 km, případně do 8 km (aspoň 5 nabídek)
    active = [r for r in db.values() if r.get("active")]
    pts = [r for r in active if r.get("ppm") and r.get("lat")]
    for r in db.values():
        r["loc_ppm"] = r["loc_r"] = None
        if not (r.get("ppm") and r.get("lat")):
            continue
        for radius in (3, 8):
            near = [o["ppm"] for o in pts if o["kind"] == r["kind"]
                    and haversine(r["lat"], r["lon"], o["lat"], o["lon"]) <= radius]
            if len(near) >= 5:
                r["loc_ppm"], r["loc_r"] = med(near), radius
                break

    # stejná nabídka na více portálech
    keyed = {}
    for k, r in db.items():
        r["dups"] = []
        if r.get("active") and r.get("area"):
            keyed.setdefault((r.get("kind"), round(r["area"]), r["price"]), []).append(k)
    for ks in keyed.values():
        for k in ks:
            db[k]["dups"] = [db[o]["url"] for o in ks if o != k]

    snap = {"d": TODAY}
    for kind in ("byt", "dum"):
        rows = [r for r in active if r.get("kind") == kind]
        snap[kind] = dict(n=len(rows), median=med(r["price"] for r in rows), ppm=med(r.get("ppm") for r in rows))
    market = [m for m in market if m["d"] != TODAY] + [snap]

    cutoff = (NOW.date() - dt.timedelta(days=90)).isoformat()
    save(DATA / "listings.json", db)
    save(DATA / "market.json", market)
    save(DATA / "geo.json", geo)
    save(DOCS / "data.json", dict(
        generated=NOW.isoformat(timespec="minutes"), center=CENTER, budget=CFG["budget"],
        max_km=CFG["max_km"], rent=rent_info(), sources=status, market=market,
        listings=[r for r in db.values() if r.get("active") or r["last_seen"] >= cutoff]))

if __name__ == "__main__":
    main()
