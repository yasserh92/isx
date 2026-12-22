# -*- coding: utf-8 -*-
"""
تحديث بيانات مؤشر الربيع RSISX  — يحتاج إنترنت مرة واحدة فقط.
بعده يعمل البرنامج (index.html) بدون إنترنت من الملفات المحفوظة محلياً.

التشغيل:   python update_data.py            تحديث كامل
           python update_data.py --offline  إعادة بناء data.js من المحفوظ فقط
           python update_data.py --force-logos  إعادة تنزيل اللوغوهات
           python update_data.py --workers 8    عدد صفحات المتصفح المتوازية (الافتراضي 5)
"""
import hashlib
import json, os, re, sys, time, html as htmlmod, csv
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
P = lambda *a: os.path.join(HERE, *a)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
      "Accept-Language": "ar,en;q=0.8"}
os.makedirs(P("logos"), exist_ok=True)
os.makedirs(P("debug"), exist_ok=True)


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def load_app_data():
    """يقرأ data.json، أو يعيد بناءه من data.js عند حذف النسخة المكررة لتخفيف حزمة التثبيت."""
    saved = load(P("data.json"), None)
    if isinstance(saved, dict) and isinstance(saved.get("rows"), list):
        return saved
    try:
        text = open(P("data.js"), encoding="utf-8").read()
        match = re.search(r"window\.ISX_DATA\s*=\s*(\{.*\})\s*;?\s*$", text, re.S)
        if match:
            data = json.loads(match.group(1))
            if isinstance(data, dict) and isinstance(data.get("rows"), list):
                return data
    except Exception as e:
        print("  ! تعذر استعادة data.json من data.js:", e)
    return {}


CFG = load(P("config.json"), {})
CFG.setdefault("constituents", [])
BASE = CFG.get("base_url", "https://iraqsm.com")
SEED_COLORS = {"TASC": "#d4202e", "IBSD": "#1d4f9c", "BIIB": "#1f7a3e", "BNOI": "#14506b",
               "BMNS": "#8a2a2e", "BBOB": "#9a1f2a", "BCOI": "#2b5b9a", "HMAN": "#7a4a1e",
               "AISP": "#4d8a2a", "IMAP": "#0f7a7a"}   # مؤقتة فقط حتى تُنزَّل اللوغوهات ويُستخرج لونها


# ---------------------------------------------------------------- أدوات عامة
def num(s):
    if s is None:
        return None
    s = str(s).replace(",", "").replace("٫", ".").replace("−", "-").strip()
    m = re.search(r"[-+]?\d+(?:\.\d+)?", s)
    return float(m.group()) if m else None


def money(s):
    """'4.1 ترليون' -> 4.1e12"""
    v = num(s)
    if v is None:
        return None
    for w, k in (("ترليون", 1e12), ("مليار", 1e9), ("مليون", 1e6), ("ألف", 1e3)):
        if w in s:
            return v * k
    return v


def to_date(x):
    if isinstance(x, (int, float)):
        if x > 1e11:
            x /= 1000
        if x > 1e8:
            return time.strftime("%Y-%m-%d", time.gmtime(x))
        return None
    if isinstance(x, str):
        m = re.match(r"(\d{4}-\d{2}-\d{2})", x)
        if m:
            return m.group(1)
        if x.isdigit():
            return to_date(int(x))
    return None


def http():
    import requests
    s = requests.Session()
    s.headers.update(UA)
    return s


import threading
_tl = threading.local()


def sess():
    """جلسة اتصال واحدة لكل خيط (إعادة استعمال الاتصال بدل فتح اتصال جديد لكل شركة)"""
    if not hasattr(_tl, "s"):
        _tl.s = http()
    return _tl.s


def set_status(state, msg="", updated=None):
    """يكتب status.js ليعرف index.html أن التحديث يجري في الخلفية ويعرض زر إعادة التحميل عند انتهائه"""
    try:
        with open(P("status.js"), "w", encoding="utf-8") as f:
            f.write("window.ISX_STATUS=" + json.dumps(dict(state=state, msg=msg, updated=updated, ts=int(time.time() * 1000)), ensure_ascii=False) + ";")
    except Exception:
        pass


# ---------------------------------------------------------------- جدول السوق
class Rows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.cur, self.cell, self.href = [], None, None, None

    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag == "tr":
            self.cur, self.href = [], None
        elif tag in ("td", "th") and self.cur is not None:
            self.cell = []
        elif tag == "a" and self.cur is not None and not self.href and "/c/" in (a.get("href") or ""):
            self.href = a["href"]

    def handle_data(self, d):
        if self.cell is not None:
            self.cell.append(d)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            self.cur.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.cur is not None:
            if self.href:
                self.rows.append((self.href.rstrip("/").split("/")[-1].upper(), self.cur))
            self.cur = None


def clean_name(n):
    """يزيل الحرف اللاتيني الملتصق بأول الاسم (مثل Bمصرف)"""
    return re.sub(r"^[A-Z](?=[\u0600-\u06FF])", "", (n or "").strip())


def parse_market(html):
    p = Rows()
    p.feed(html)
    out = {}
    for tk, c in p.rows:
        if len(c) < 8:
            continue
        # الأعمدة: الشركة | السعر | 24س | 7أيام | 30يوماً | القيمة | الصفقات | القيمة السوقية | حصة
        traded = bool(re.search(r"\d", c[2] or "")) and "لم تُتداول" not in c[2]
        m0 = re.match(r"^(.*?)\s*([A-Z]{3,5})\s*[،,]\s*(\S+)\s*$", c[0])
        out[tk] = dict(name=clean_name(m0.group(1)) if m0 else None, sector=m0.group(3) if m0 else None,
                       price=num(c[1]), c1=num(c[2]) if traded else None,
                       c7=num(c[3]) if traded else None, c30=num(c[4]) if traded else None,
                       mcap=money(c[7]), traded=traded,
                       note=None if traded else (c[2] or None))
    return out


# ---------------------------------------------------------------- صفحة الشركة
def find_series(obj, best=None):
    """يبحث داخل أي JSON عن أطول سلسلة (تاريخ، أسعار) ويعيدها كقائمة [تاريخ,o,h,l,c,v]"""
    best = best or []
    if isinstance(obj, list) and len(obj) >= 20:
        rows = []
        if all(isinstance(r, dict) for r in obj[:5]):
            for r in obj:
                k = {str(a).lower(): b for a, b in r.items()}
                d = next((to_date(k[x]) for x in ("date", "d", "t", "time", "day", "ts") if x in k), None)
                c = next((k[x] for x in ("close", "c", "price", "p", "last", "adj_close") if x in k), None)
                if d and isinstance(c, (int, float)):
                    g = lambda *n: next((k[x] for x in n if x in k and isinstance(k[x], (int, float))), None)
                    rows.append([d, g("open", "o"), g("high", "h"), g("low", "l"), c, g("volume", "v", "vol")])
        elif all(isinstance(r, list) and len(r) >= 2 for r in obj[:5]):
            for r in obj:
                d = to_date(r[0])
                if d and isinstance(r[1], (int, float)):
                    if len(r) >= 5 and all(isinstance(x, (int, float)) for x in r[1:5]):
                        rows.append([d, r[1], r[2], r[3], r[4], r[5] if len(r) > 5 else None])
                    else:
                        rows.append([d, None, None, None, r[1], None])
        if len(rows) > len(best):
            best = rows
    if isinstance(obj, dict):
        for v in obj.values():
            best = find_series(v, best)
    elif isinstance(obj, list):
        for v in obj[:400]:
            if isinstance(v, (dict, list)):
                best = find_series(v, best)
    return best


def texts_from_html(html):
    """كل النصوص التي قد تحمل JSON: وسوم script + حزم Next.js (self.__next_f)"""
    out = []
    for m in re.finditer(r"<script[^>]*>(.*?)</script>", html, re.S):
        s = m.group(1)
        for f in re.findall(r'self\.__next_f\.push\(\[\d+,"(.*)"\]\)', s):
            try:
                out.append(json.loads('"' + f + '"'))
            except Exception:
                pass
        out.append(s)
    return out


def extract_history(html):
    dec = json.JSONDecoder()
    best = []
    for t in texts_from_html(html):
        for m in re.finditer(r"\[\s*[\[{]", t):
            seg = t[m.start(): m.start() + 600]
            if not re.search(r"\d{4}-\d{2}-\d{2}|\b1[5-9]\d{8,11}\b", seg):
                continue
            try:
                obj, _ = dec.raw_decode(t[m.start():])
            except Exception:
                continue
            best = find_series(obj, best)
    best.sort(key=lambda r: r[0])
    seen, out = set(), []
    for r in best:
        if r[0] not in seen:
            seen.add(r[0]); out.append(r)
    return out


def page_text(html):
    h = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S)
    h = re.sub(r"</(p|div|li|h\d|tr|td|span|a)>", "\n", h)
    return htmlmod.unescape(re.sub(r"<[^>]+>", "", h))


def extract_actions(html):
    t = page_text(html)
    i = t.find("إجراءات الشركة")
    t = t[i:i + 4000] if i >= 0 else ""
    acts = []
    for m in re.finditer(r"(\d{1,2}\s+[^\d\s]{3,10}\s+20\d\d)\s*\n+\s*([^\n]{3,40})", t):
        acts.append([m.group(1), m.group(2).strip(" *")])
    return acts[:20]


def extract_details(html):
    """تفاصيل الشركة من نص صفحة iraqsm: كل حقل اختياري، وما لا يوجد يُترك"""
    t = page_text(html)
    t1 = re.sub(r"[ \t]+", " ", t)
    d = {}
    g = lambda pat, flags=re.S: (lambda m: m.group(1).strip() if m else None)(re.search(pat, t1, flags))
    U = r"([\d.,]+\s*(?:ترليون|مليار|مليون|ألف|[KMB])?)"
    d["isin"] = g(r"ISIN\s*(IQ[A-Z0-9]{10})")
    for k, w in (("open", "افتتاح"), ("high", "أعلى"), ("low", "أدنى"), ("close", "إغلاق")):
        v = g(w + r"\s*([\d.,]+)")
        d[k] = num(v) if v else None
    d["vol"] = g(r"الحجم\s*([\d.,]+\s*[KMB]?)")
    d["mcap_txt"] = g(r"القيمة السوقية\s*" + U)
    d["shares"] = g(r"الأسهم المصدرة،?\s*" + U)
    d["value"] = g(r"قيمة التداول\s*" + U)
    d["trades"] = g(r"عدد الصفقات،?\s*([\d,]+)")
    d["pe"] = g(r"مكرر الربحية\s*([\d.,]+)")
    d["eps"] = g(r"ربحية السهم،?\s*(-?[\d.,]+)")
    m = re.search(r"أدنى سعر\s*([\d.,]+)\s*أعلى سعر\s*([\d.,]+)", t1)
    if m:
        d["lo52"], d["hi52"] = num(m.group(1)), num(m.group(2))
    m = re.search(r"الأجانب (باعوا|اشتروا) صافي\s*" + U, t1)
    if m:
        d["flow"] = ("بيع صافٍ " if m.group(1) == "باعوا" else "شراء صافٍ ") + m.group(2).strip()
        sec = t1[m.end(): m.end() + 400]
        b, sl = re.search(r"شراء\s*" + U, sec), re.search(r"بيع\s*" + U, sec)
        d["flow_buy"], d["flow_sell"] = (b.group(1).strip() if b else None), (sl.group(1).strip() if sl else None)
    d["foreign_pct"] = g(r"الأجانب يملكون\s*([\d.]+)%")
    i, j = t1.find("الأجانب يملكون"), t1.find("إجراءات الشركة")
    if i >= 0:
        sec = t1[i: j if j > i else i + 900]
        d["holders"] = [[a.strip(" -*\n"), b] for a, b in re.findall(r"\n\s*-?\s*([^\n%\d][^\n%]{2,70}?)\s*(\d{1,3}\.\d+)%", sec)][:6]
    i = t1.find("ربح 20")
    if i >= 0:
        sec = t1[i: i + 700]
        d["profits"] = [[y, v.strip()] for y, v in re.findall(r"(20\d\d)\s*" + U, sec)][:6]
    d["founded"] = g(r"تأسست\s*(\d{4})\s*\n")
    d["hq"] = g(r"المقر\s*([^\n]+)")
    d["listed"] = g(r"تاريخ الإدراج\s*([^\n]+)")
    d["strategic"] = g(r"المساهم الاستراتيجي\s*([^\n]+)")
    i = t1.find("نبذة عن")
    if i >= 0:
        para = [p.strip() for p in t1[i:i + 1600].split("\n") if len(p.strip()) > 80]
        d["about"] = para[0] if para else None
    return {k: v for k, v in d.items() if v not in (None, "", [])}


def parse_company(html):
    r = {}
    m = re.search(r'name="description"\s+content="([^"]+)"', html) or re.search(r'content="([^"]+)"\s+name="description"', html)
    if m:
        d = htmlmod.unescape(m.group(1))
        p = re.search(r"اليوم\s*([\d.,]+)\s*دينار", d)
        r["price"] = num(p.group(1)) if p else None
        g = re.search(r"(بارتفاع|بانخفاض)\s*([\d.]+)%", d)
        if g:
            r["c1"] = float(g.group(2)) * (1 if g.group(1) == "بارتفاع" else -1)
    r["history"] = extract_history(html)
    r["actions"] = extract_actions(html)
    r["det"] = extract_details(html)
    return r


# ---------------------------------------------------------------- لوغوهات هيئة الأوراق المالية (المصدر الرسمي)
ISC = "https://isc.gov.iq"


def ar_norm(t):
    t = re.sub(r"[\u064b-\u0652\u0640]", "", clean_name(t))
    t = re.sub("[أإآ]", "ا", t).replace("ى", "ي").replace("ة", "ه")
    t = re.sub(r"^(شركه|شركة)\s+", "", t.strip())
    return re.sub(r"\s+", " ", t)


class IscList(HTMLParser):
    """يقرأ بطاقات الشركات: <a href=/companies/ID><img src=...></a> و <h3><a>الاسم</a></h3>"""
    def __init__(self):
        super().__init__()
        self.items, self.cid, self.txt = {}, None, []

    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag == "a":
            m = re.search(r"/companies/(\d+)", a.get("href") or "")
            self.cid, self.txt = (m.group(1) if m else None), []
        elif tag == "img" and self.cid and a.get("src"):
            self.items.setdefault(self.cid, {})["img"] = a["src"]

    def handle_data(self, d):
        if self.cid:
            self.txt.append(d)

    def handle_endtag(self, tag):
        if tag == "a" and self.cid:
            n = " ".join("".join(self.txt).split())
            if n:
                self.items.setdefault(self.cid, {})["name"] = n
            self.cid = None


def isc_logo_urls(s):
    """يمرّ على صفحات قائمة الشركات المدرجة ويعيد {اسم_مطبَّع: رابط_اللوغو}"""
    found = {}
    for market in (1, 2, 3):
        for page in range(1, 12):
            try:
                r = s.get(f"{ISC}/companies", params=dict(market=market, category="all", page=page), timeout=30)
                r.raise_for_status()
            except Exception as e:
                print("  ISC: تعذّر", market, page, e)
                break
            p = IscList()
            p.feed(r.text)
            new = 0
            for cid, it in p.items.items():
                if it.get("name") and it.get("img") and "placeholder" not in it["img"]:
                    k = ar_norm(it["name"])
                    if k not in found:
                        found[k] = it["img"]; new += 1
            if not p.items or not new:
                break
    print(f"ISC: {len(found)} لوغو")
    return found


def isc_match(c, found):
    import difflib
    names = [ar_norm(n) for n in [c["name_ar"]] + c.get("isc_names", [])]
    for n in names:
        for k, u in found.items():
            if n == k or (min(len(n), len(k)) > 8 and (n in k or k in n)):
                return u
    best = max(((difflib.SequenceMatcher(None, n, k).ratio(), u) for n in names for k, u in found.items()),
               default=(0, None))
    if best[0] >= 0.82:
        return best[1]
    # مطابقة بالكلمات المميزة (بلا "ال" التعريف والكلمات العامة)، وبشرط وجود مرشح واحد متقدم
    def words(t):
        w = (re.sub(r"^(وال|لل|ال|و|ل)(?=.{3})", "", x) for x in t.split())
        return {x for x in w if x not in ("شركه", "عراقيه", "عراقي", "مساهمه", "خاصه", "مختلطه", "عامه", "محدوده")}
    sc = {}
    for n in names:
        a = words(n)
        for k, u in found.items():
            b = words(k)
            if len(a & b) >= 2:
                sc[u] = max(sc.get(u, 0), len(a & b) / len(a | b))
    top = sorted(((v, u) for u, v in sc.items()), reverse=True)[:2]
    if top and top[0][0] >= 0.6 and (len(top) == 1 or top[0][0] - top[1][0] >= 0.15):
        return top[0][1]
    return None

# ================================================================ اللوغوهات: تنزيل ← إزالة الخلفية ← تكبير ← لون متناسق
RAW = P("logos", "raw")
os.makedirs(RAW, exist_ok=True)
EXTS = ("png", "jpg", "jpeg", "webp", "svg")


def raw_logo(tk):
    for e in EXTS:
        if os.path.exists(os.path.join(RAW, f"{tk}.{e}")):
            return os.path.join(RAW, f"{tk}.{e}")
    return None


def have_logo(tk):
    for e in ("png", "svg"):
        if os.path.exists(P("logos", f"{tk}.{e}")):
            return f"logos/{tk}.{e}"
    return None


def _img_ok(r):
    return r.ok and r.headers.get("content-type", "").startswith("image") and len(r.content) > 600


def save_raw(tk, data, ctype=""):
    ext = "svg" if "svg" in ctype else "jpg" if "jpeg" in ctype else "webp" if "webp" in ctype else "png"
    for e in EXTS:
        old = os.path.join(RAW, f"{tk}.{e}")
        if os.path.exists(old):
            os.remove(old)
    with open(os.path.join(RAW, f"{tk}.{ext}"), "wb") as f:
        f.write(data)


def fetch_raw(s, c, force, isc=None):
    """الأولوية (حسب طلبك): 1) هيئة الأوراق المالية  2) ويكيميديا  3) iraqsm كاحتياط أخير"""
    tk = c["ticker"]
    if raw_logo(tk) and not force:
        return "محلي"
    u = isc_match(c, isc or {})
    if u:
        try:
            r = s.get(u, timeout=25)
            if _img_ok(r):
                save_raw(tk, r.content, r.headers["content-type"]); return "هيئة الأوراق المالية"
        except Exception:
            pass
    try:
        if c.get("name_en"):
            j = s.get("https://commons.wikimedia.org/w/api.php", timeout=20, params=dict(
                action="query", list="search", srsearch=c["name_en"] + " logo", srnamespace=6, format="json", srlimit=5)).json()
            for hit in j["query"]["search"]:
                if "logo" not in hit["title"].lower():
                    continue
                info = s.get("https://commons.wikimedia.org/w/api.php", timeout=20, params=dict(
                    action="query", titles=hit["title"], prop="imageinfo", iiprop="url", iiurlwidth=900, format="json")).json()
                pg = next(iter(info["query"]["pages"].values()))["imageinfo"][0]
                r = s.get(pg.get("thumburl") or pg["url"], timeout=25)
                if _img_ok(r):
                    save_raw(tk, r.content, r.headers["content-type"]); return "ويكيميديا"
    except Exception:
        pass
    try:
        r = s.get(f"{BASE}/logos/{tk}.png", timeout=20)
        if _img_ok(r):
            save_raw(tk, r.content, r.headers["content-type"]); return "iraqsm (احتياطي)"
    except Exception:
        pass
    return None


def lum(r, g, b):
    return (0.299 * r + 0.587 * g + 0.114 * b) / 255


def strip_bg(im):
    """يزيل الخلفية الموحدة المحيطة بالشعار (المتصلة بالحواف فقط) ليظهر الشعار نفسه بلا مربع"""
    from PIL import Image, ImageDraw, ImageFilter
    a = im.getchannel("A")
    if a.getextrema()[0] < 200:           # شفاف أصلاً
        return im
    w, h = im.size
    k = min(1.0, 700 / max(w, h))
    if k < 1:
        im = im.resize((int(w * k), int(h * k)), Image.LANCZOS)
        w, h = im.size
    rgb = im.convert("RGB")
    pts = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)]
    cols = [rgb.getpixel(p) for p in pts]
    from collections import Counter
    bg = Counter([tuple(x // 8 * 8 for x in c) for c in cols]).most_common(1)[0][0]
    if sum(1 for c in cols if max(abs(c[i] - bg[i]) for i in range(3)) < 40) < 5:
        return im                          # لا خلفية موحدة واضحة
    MARK = (1, 254, 3)
    work = rgb.copy()
    for p in pts:
        if max(abs(work.getpixel(p)[i] - bg[i]) for i in range(3)) < 40 and work.getpixel(p) != MARK:
            ImageDraw.floodfill(work, p, MARK, thresh=42)
    mask = Image.new("L", (w, h), 255)
    mp = work.load(); mk = mask.load()
    for y in range(h):
        for x in range(w):
            if mp[x, y] == MARK:
                mk[x, y] = 0
    mask = mask.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(0.9)).point(lambda v: 0 if v < 70 else min(255, int((v - 70) * 1.45)))
    out = im.copy()
    out.putalpha(mask)
    return out


_SR = None


def sr_model():
    """تكبير بالذكاء الاصطناعي (ESPCN x4 عبر OpenCV) إن توفرت المكتبة؛ وإلا يُستعمل Lanczos"""
    global _SR
    if _SR is not None:
        return _SR or None
    try:
        import cv2
        sr = cv2.dnn_superres.DnnSuperResImpl_create()
        path = P("models", "ESPCN_x4.pb")
        if not os.path.exists(path):
            os.makedirs(P("models"), exist_ok=True)
            r = http().get("https://github.com/fannymonori/TF-ESPCN/raw/master/export/ESPCN_x4.pb", timeout=60)
            r.raise_for_status()
            open(path, "wb").write(r.content)
        sr.readModel(path); sr.setModel("espcn", 4)
        _SR = sr
        print("  تكبير الشعارات: ذكاء اصطناعي (ESPCN x4)")
    except Exception as e:
        _SR = False
        print("  تكبير الشعارات: Lanczos + توضيح (الذكاء الاصطناعي غير متاح:", type(e).__name__, ")")
    return _SR or None


def upscale(im, target=720):
    from PIL import Image, ImageFilter
    w, h = im.size
    if max(w, h) < 360:
        sr = sr_model()
        if sr is not None:
            try:
                import numpy as np, cv2
                rgb = cv2.cvtColor(np.array(im.convert("RGB")), cv2.COLOR_RGB2BGR)
                up = cv2.cvtColor(sr.upsample(rgb), cv2.COLOR_BGR2RGB)
                big = Image.fromarray(up).convert("RGBA")
                big.putalpha(im.getchannel("A").resize(big.size, Image.LANCZOS))
                im = big
            except Exception:
                pass
    w, h = im.size
    k = target / max(w, h)
    if abs(k - 1) > 0.02:
        im = im.resize((max(1, int(w * k)), max(1, int(h * k))), Image.LANCZOS)
    rgb = im.convert("RGB").filter(ImageFilter.UnsharpMask(radius=1.3, percent=70, threshold=2))
    rgb = rgb.convert("RGBA")
    rgb.putalpha(im.getchannel("A"))
    return rgb


def brand_color(im):
    """لون العلامة: الأكثر حضوراً بين الألوان المشبعة، ثم ضبط الإضاءة والتشبع ليتناسق مع بقية المربعات"""
    import colorsys
    t = im.copy(); t.thumbnail((96, 96))
    cnt, tot, sl = {}, 0, 0.0
    for r, g, b, a in t.getdata():
        if a < 140:
            continue
        tot += 1; sl += lum(r, g, b)
        h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
        if s < 0.28 or l > 0.92 or l < 0.06:
            continue
        k = (r // 24, g // 24, b // 24)
        cnt[k] = cnt.get(k, 0) + 1
    mean = sl / tot if tot else 0.5
    if not cnt:
        return "#3b4656", mean
    k = max(cnt, key=cnt.get)
    r, g, b = [min(255, x * 24 + 12) for x in k]
    h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    l = min(0.40, max(0.25, l)); s = min(0.72, max(0.38, s))
    r, g, b = [int(v * 255) for v in colorsys.hls_to_rgb(h, l, s)]
    return "#%02x%02x%02x" % (r, g, b), mean


def white_variant(im):
    """نسخة بيضاء تحافظ على التفاصيل: الأجزاء الداكنة تصير بيضاء كاملة والفاتحة شبه شفافة"""
    from PIL import Image
    L = im.convert("L")
    a = im.getchannel("A")
    alpha = Image.eval(L, lambda v: int(255 * (0.40 + 0.60 * (1 - v / 255) ** 0.6)))
    from PIL import ImageChops
    alpha = ImageChops.multiply(alpha, a)
    out = Image.new("RGBA", im.size, (255, 255, 255, 0))
    out.putalpha(alpha)
    return out


def process_logo(tk, force=False):
    src = raw_logo(tk)
    if not src:
        return None
    dst, dstw = P("logos", f"{tk}.png"), P("logos", f"{tk}_w.png")
    meta_path = P("logos", f"{tk}.meta.json")
    if not force and os.path.exists(dst) and os.path.exists(meta_path):
        return load(meta_path, None)
    from PIL import Image
    if src.endswith(".svg"):
        try:
            import cairosvg
            cairosvg.svg2png(url=src, write_to=os.path.join(RAW, f"{tk}.__svg.png"), output_width=800)
            src = os.path.join(RAW, f"{tk}.__svg.png")
        except Exception:
            import shutil
            shutil.copy(src, P("logos", f"{tk}.svg"))
            return dict(logo=f"logos/{tk}.svg", logo_w=None, color=None, mode="color")
    try:
        im = Image.open(src).convert("RGBA")
        im = strip_bg(im)
        bb = im.getchannel("A").point(lambda v: 255 if v > 20 else 0).getbbox()
        if bb:
            pad = int(max(im.size) * 0.01)
            im = im.crop((max(0, bb[0] - pad), max(0, bb[1] - pad), min(im.width, bb[2] + pad), min(im.height, bb[3] + pad)))
        im = upscale(im)
        color, mean = brand_color(im)
        tl = lum(int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16))
        mode = "white" if abs(mean - tl) < 0.26 else "color"
        im.save(dst, optimize=True)
        white_variant(im).save(dstw, optimize=True)
        meta = dict(logo=f"logos/{tk}.png", logo_w=f"logos/{tk}_w.png", color=color, mode=mode)
        json.dump(meta, open(meta_path, "w"))
        return meta
    except Exception as e:
        print(f"  ! معالجة لوغو {tk}: {e}")
        return None


# ================================================================ التاريخ السعري: ملفات الأمر اليدوي + أتمتته بالمتصفح
HIST = P("history")
JS_EXTRACT = r"""
(() => {
  const found = [], seen = new WeakSet();
  function scan(obj, path, depth = 0) {
    if (!obj || typeof obj !== "object" || depth > 18) return;
    if (seen.has(obj)) return; seen.add(obj);
    if (Array.isArray(obj)) {
      if (obj.length && obj.slice(0, Math.min(obj.length, 20)).filter(x => x && typeof x === "object" &&
          ["date","open","high","low","close","volume"].every(k => k in x)).length >= Math.min(obj.length, 20) * 0.8)
        found.push({path, data: obj, score: obj.length + (path.toLowerCase().includes("bars") ? 1000000 : 0)});
      obj.forEach((v, i) => scan(v, `${path}[${i}]`, depth + 1)); return;
    }
    for (const [k, v] of Object.entries(obj)) scan(v, `${path}.${k}`, depth + 1);
  }
  for (const el of document.querySelectorAll("*")) for (const key of Object.keys(el)) {
    if (key.startsWith("__reactProps$")) scan(el[key], "ReactProps");
    if (key.startsWith("__reactFiber$")) { let f = el[key]; const fs = new Set();
      while (f && !fs.has(f)) { fs.add(f); scan(f.memoizedProps, "Fiber.props"); scan(f.memoizedState, "Fiber.state"); f = f.return; } }
  }
  found.sort((a, b) => b.score - a.score);
  return found.length ? {path: found[0].path, data: found[0].data} : null;
})()
"""


def read_hist_file(path):
    """يقرأ ملف الأمر اليدوي: {metadata, data:[{date,open,high,low,close,volume}]} أو مصفوفة مباشرة"""
    j = json.load(open(path, encoding="utf-8"))
    data = j.get("data") if isinstance(j, dict) else j
    tk = (j.get("metadata", {}).get("ticker") if isinstance(j, dict) else None) or os.path.basename(path).split("-")[0].split(".")[0]
    rows = []
    for r in data or []:
        k = {str(a).lower(): b for a, b in r.items()}
        d = to_date(k.get("date") or k.get("time") or k.get("t"))
        c = k.get("close", k.get("c"))
        if d and isinstance(c, (int, float)):
            g = lambda *n: next((k[x] for x in n if isinstance(k.get(x), (int, float))), None)
            rows.append([d, g("open", "o"), g("high", "h"), g("low", "l"), c, g("volume", "v")])
    rows.sort(key=lambda r: r[0])
    dedup = {r[0]: r for r in rows}
    return tk.upper(), list(dedup.values())


def import_histories():
    out = {}
    for fn in sorted(os.listdir(HIST)):
        if fn.lower().endswith(".json"):
            try:
                tk, rows = read_hist_file(os.path.join(HIST, fn))
                if len(rows) > 5:
                    out[tk] = rows
            except Exception as e:
                print(f"  ! ملف تاريخ غير صالح {fn}: {e}")
    return out



def expand_compact_history(series):
    """يحوّل سجل الواجهة المختصر [date, close, volume] إلى بنية داخلية موحدة."""
    out = []
    for r in series or []:
        if not isinstance(r, (list, tuple)) or len(r) < 2:
            continue
        d = to_date(r[0])
        if not d:
            continue
        if len(r) >= 5:
            row = list(r[:6])
            while len(row) < 6: row.append(None)
        else:
            row = [d, None, None, None, r[1], r[2] if len(r) > 2 else None]
        try:
            close = float(row[4]) if row[4] is not None else None
        except Exception:
            close = None
        # الصفر/السالب ليس سعراً قابلاً للرسم أو لحساب العوائد؛ تبقى القيمة الأصلية في CSV المصدر.
        if close is not None and close > 0:
            row[0] = d
            out.append(row)
    return out


def merge_price_history(*sources):
    """دمج غير هدّام حسب التاريخ: المصدر الأسبق يحافظ على قيمه، والمصادر اللاحقة تملأ النواقص فقط."""
    by_date = {}
    for source in sources:
        for r in source or []:
            if not isinstance(r, (list, tuple)) or len(r) < 5:
                continue
            d = to_date(r[0])
            try: close = float(r[4]) if r[4] is not None else None
            except Exception: close = None
            if not d or close is None or close <= 0:
                continue
            row = [d] + list(r[1:6])
            while len(row) < 6: row.append(None)
            if d not in by_date:
                by_date[d] = row
            else:
                # لا نستبدل أية قيمة موجودة؛ نملأ الحقول الفارغة فقط من المصدر الاحتياطي.
                old = by_date[d]
                by_date[d] = [old[i] if old[i] is not None else row[i] for i in range(6)]
    return [by_date[d] for d in sorted(by_date)]


def merge_index_history(*sources):
    """دمج RSIndex منفصلاً عن سعر السهم، مع الاحتفاظ بقيم السجل السابق."""
    by_date = {}
    for source in sources:
        for r in source or []:
            if not isinstance(r, (list, tuple)) or len(r) < 2:
                continue
            d = to_date(r[0])
            try: value = float(r[1]) if r[1] is not None else None
            except Exception: value = None
            if not d or value is None:
                continue
            by_date.setdefault(d, [d, value])
    return [by_date[d] for d in sorted(by_date)]


def import_rs_iq_histories():
    """استيراد ملفات RS.iq الأصلية: ISXDate أولاً، ClosingPrice للأسعار وRSIndex كمؤشر منفصل."""
    price, index = {}, {}
    base = os.path.join(HIST, "rs_iq")
    if not os.path.isdir(base):
        return price, index
    for fn in sorted(os.listdir(base)):
        if not fn.lower().endswith(".csv") or fn.lower() == "source_index.json":
            continue
        ticker = os.path.splitext(fn)[0].upper()
        hp, hi = {}, {}
        try:
            with open(os.path.join(base, fn), encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    # ISXDate هو المفتاح القياسي ISO، وDate احتياطي فقط.
                    d = to_date(row.get("ISXDate") or row.get("Date"))
                    if not d:
                        continue
                    close = num(row.get("ClosingPrice"))
                    rsidx = num(row.get("RSIndex"))
                    if close is not None and close > 0:
                        hp.setdefault(d, [d, None, None, None, close, None])
                    if rsidx is not None:
                        hi.setdefault(d, [d, rsidx])
        except Exception as e:
            print(f"  ! ملف RS.iq التاريخي {fn}: {e}")
            continue
        if hp: price[ticker] = [hp[d] for d in sorted(hp)]
        if hi: index[ticker] = [hi[d] for d in sorted(hi)]
    return price, index


STATE = P("update_state.json")
FAILED = set()


def need_history(last, traded, latest, previous, force=False):
    """'fetch' تحتاج جلب، 'mark' لا جديد (لم تتداول)، None محدّثة"""
    if force or not last:
        return "fetch"
    if last >= latest:
        return None
    if previous and last >= previous and traded is False:
        return "mark"
    return "fetch"


def browser_extract(tickers, force=False, workers=5, rows=None, stored=None):
    """نفس الأمر اليدوي لكن داخل متصفح مخفي وبالتوازي: يفتح الصفحة، يختار «الكل»، يمسح React ويحفظ الملف.
    التسريع: عدة صفحات معاً + حجب الصور والخطوط + انتظار ذكي (يتوقف فور جاهزية البيانات بدل الانتظار الثابت)."""
    try:
        from playwright.async_api import async_playwright
    except Exception:
        print("المتصفح الآلي غير مثبت (playwright) — سيُستعمل ما في مجلد history فقط.")
        return
    import asyncio
    rows, stored = rows or {}, stored or {}
    state = load(STATE, {})
    if not tickers:
        return set()
    ref = "TASC" if "TASC" in tickers else tickers[0]
    total, done, fetched = 1, [0], set()

    async def grab(pg, tk):
        await pg.goto(f"{BASE}/c/{tk}", wait_until="domcontentloaded", timeout=45000)
        sels = (lambda: pg.get_by_role("button", name="الكل", exact=True).first,
                lambda: pg.get_by_text("الكل", exact=True).first)
        btn = None
        for sel in sels:                       # ينتظر ظهور زر «الكل» فعلياً بدل انتظار ثابت
            try:
                await sel().wait_for(state="visible", timeout=15000)
                btn = sel(); break
            except Exception:
                continue
        before = 0
        if btn is not None:
            try:
                r0 = await pg.evaluate(JS_EXTRACT)
                before = len(r0["data"]) if r0 else 0
            except Exception:
                pass
            try:
                await btn.click(timeout=3500)
            except Exception:
                pass
        res, last, stable, waited = None, -1, 0, 0.0
        while waited < 14:                      # يفحص كل نصف ثانية ويتوقف عندما يستقر العدد
            await pg.wait_for_timeout(500); waited += 0.5
            try:
                cur = await pg.evaluate(JS_EXTRACT)
            except Exception:
                continue
            n = len(cur["data"]) if cur else 0
            if cur:
                res = cur
            stable = stable + 1 if (n == last and n > 0) else 0
            last = n
            if n >= 20 and stable >= 3 and (n > before or waited >= 4.5):
                break
        return res

    async def one(ctx, sem, i, tk):
        async with sem:
            res, err = None, ""
            for attempt in (1, 2):
                pg = await ctx.new_page()
                try:
                    res = await grab(pg, tk)
                    if res:
                        break
                except Exception as e:
                    err = type(e).__name__
                finally:
                    try:
                        await pg.close()
                    except Exception:
                        pass
            done[0] += 1
            set_status("running", f"{done[0]}/{total}")
            if not res:
                FAILED.add(tk)
                print(f"  [{done[0]}/{total}] {tk}: " + (f"فشل ({err})" if err else "لم أجد مصفوفة OHLCV"))
                return
            data = res["data"]
            payload = dict(metadata=dict(ticker=tk, source=f"{BASE}/c/{tk}", extracted_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
                           extraction_method="Playwright + React Props/Fiber", source_array=res["path"],
                           record_count=len(data), first_date=str(data[0].get("date")), last_date=str(data[-1].get("date")),
                           fields=list(data[0].keys())), data=data)
            hist_path = os.path.join(HIST, f"{tk}-historical-data.json")
            # احتفظ بالسجلات القديمة حرفياً عند تكرار التاريخ، وأضف فقط التواريخ التي لم تكن موجودة.
            previous = load(hist_path, {}) if os.path.exists(hist_path) else {}
            previous_data = previous.get("data", []) if isinstance(previous, dict) else (previous if isinstance(previous, list) else [])
            merged_by_date = {}
            for rec in previous_data or []:
                if isinstance(rec, dict):
                    dt = to_date(rec.get("date") or rec.get("time") or rec.get("t"))
                    if dt: merged_by_date.setdefault(dt, rec)
            for rec in data:
                if isinstance(rec, dict):
                    dt = to_date(rec.get("date") or rec.get("time") or rec.get("t"))
                    if dt: merged_by_date.setdefault(dt, rec)
            merged_data = [merged_by_date[k] for k in sorted(merged_by_date)]
            if merged_data:
                payload["data"] = merged_data
                payload["metadata"]["record_count"] = len(merged_data)
                payload["metadata"]["first_date"] = to_date(merged_data[0].get("date") or merged_data[0].get("time") or merged_data[0].get("t"))
                payload["metadata"]["last_date"] = to_date(merged_data[-1].get("date") or merged_data[-1].get("time") or merged_data[-1].get("t"))
            with open(hist_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            fetched.add(tk)
            state[tk] = str(payload["metadata"]["last_date"])[:10]
            print(f"  [{done[0]}/{total}] {tk}: {len(payload['data'])} سجل ({payload['metadata']['first_date']} → {payload['metadata']['last_date']})")

    async def run():
        async with async_playwright() as pw:
            br = await pw.chromium.launch()
            ctx = await br.new_context(viewport={"width": 1400, "height": 900}, locale="ar")

            async def block(route):             # الصور والخطوط لا تلزم لاستخراج البيانات
                try:
                    if route.request.resource_type in ("image", "font", "media"):
                        await route.abort()
                    else:
                        await route.continue_()
                except Exception:
                    pass
            await ctx.route("**/*", block)
            sem = asyncio.Semaphore(max(1, workers))
            # شركة مرجعية واحدة تحدد تاريخ آخر جلسة، ثم لا نجلب إلا ما ينقصه جديد
            nonlocal total
            await one(ctx, sem, 0, ref)
            _, h = read_hist_file(os.path.join(HIST, f"{ref}-historical-data.json")) if ref in fetched else (None, [])
            latest = h[-1][0] if h else time.strftime("%Y-%m-%d")
            previous = h[-2][0] if len(h) > 1 else None
            todo = []
            for tk in tickers:
                if tk == ref:
                    continue
                last = max(state.get(tk) or "", stored.get(tk) or "")
                what = need_history(last, rows.get(tk, {}).get("traded"), latest, previous, force)
                if what == "fetch":
                    todo.append(tk)
                elif what == "mark":
                    state[tk] = latest
            total, done[0] = len(todo), 0
            print(f"آخر جلسة {latest}: تحتاج تحديثاً {len(todo)} شركة فقط")
            await asyncio.gather(*(one(ctx, sem, i, tk) for i, tk in enumerate(todo, 1)))
            # الشركة التي جُلبت ولا جلسة أحدث لها تُعلَّم بآخر جلسة حتى لا تُعاد
            for tk in (fetched if h else ()):
                state[tk] = latest
            await br.close()
    asyncio.run(run())
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f)
    return fetched


# ================================================================ الإحصاءات والبناء
from concurrent.futures import ThreadPoolExecutor
import math


def pct(a, b):
    return None if not a or not b else (a / b - 1) * 100


def _back(h, days):
    y, mo, dd = map(int, h[-1][0].split("-"))
    t0 = time.strftime("%Y-%m-%d", time.gmtime(time.mktime((y, mo, dd, 12, 0, 0, 0, 0, 0)) - days * 86400))
    prev = [x for x in h if x[0] <= t0]
    return prev[-1][4] if prev else None


def reliable(h):
    """يتجاوز الفترة القديمة ذات الأسعار المضطربة (3 قفزات فوق 30% خلال 40 جلسة) دون حذفها من السجل"""
    j = [i for i in range(1, len(h)) if h[i - 1][4] > 0 and abs(h[i][4] / h[i - 1][4] - 1) > 0.3]
    cut = max((j[k] for k in range(2, len(j)) if j[k] - j[k - 2] <= 40), default=0)
    return h[cut:]


def perf_from(h):
    if len(h) < 3:
        return {}
    last, y = h[-1][4], int(h[-1][0][:4])
    ytd = [x for x in h if x[0] < f"{y}-01-01"]
    P_ = lambda d: pct(last, _back(h, d))
    return dict(m1=P_(30), m3=P_(91), m6=P_(182), ytd=pct(last, ytd[-1][4]) if ytd else None,
                y1=P_(365), y3=P_(1095), y5=P_(1826), all=pct(last, h[0][4]), first=h[0][0])


def stats_from(h):
    """أرقام الاستثمار طويل المدى محسوبة من السجل الكامل"""
    if len(h) < 60:
        return {}
    closes = [r[4] for r in h]
    yrs = (time.mktime(time.strptime(h[-1][0], "%Y-%m-%d")) - time.mktime(time.strptime(h[0][0], "%Y-%m-%d"))) / 31557600
    cg = lambda a, b, n: ((a / b) ** (1 / n) - 1) * 100 if a and b and n > 0.5 and a > 0 and b > 0 else None
    out = dict(years=round(yrs, 2), sessions=len(h))
    for n, key in ((1, "cagr1"), (3, "cagr3"), (5, "cagr5")):
        b = _back(h, int(365.25 * n)) if yrs >= n else None
        out[key] = cg(closes[-1], b, n)
    out["cagr_all"] = cg(closes[-1], closes[0], yrs)
    peak, dd = closes[0], 0.0
    for c in closes:
        peak = max(peak, c); dd = min(dd, c / peak - 1)
    out["maxdd"] = dd * 100
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes)) if closes[i - 1] > 0 and closes[i] > 0]
    if len(rets) > 100:
        m = sum(rets) / len(rets)
        out["vol"] = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1)) * math.sqrt(250) * 100
    by = {}
    for r in h:
        by.setdefault(r[0][:4], []).append(r[4])
    ys = [(y, v[0], v[-1]) for y, v in sorted(by.items()) if len(v) >= 60]
    if ys:
        out["up_years"] = sum(1 for _, a, b in ys if b > a) / len(ys)
        out["n_years"] = len(ys)
    return out


def compact(h):
    """يحفظ كل الجلسات اليومية دون أخذ عينة أسبوعية: [تاريخ، إغلاق، حجم]."""
    return [[r[0], r[4], r[5]] for r in h]


def work(tk):
    try:
        s = sess()
        r = s.get(f"{BASE}/c/{tk}", timeout=30)
        r.raise_for_status()
        return tk, parse_company(r.text)
    except Exception as e:
        print(f"  ! {tk}: {e}")
        return tk, None


def ensure_brand_tiles():
    """لوغو المربع الملون: إن كان ملف _tile ناقصاً يُنشأ من اللوغو الأصلي دون تغييره"""
    import shutil
    for tk in CFG.get("brand", {}):
        src, dst = P("logos", "brand", f"{tk}.png"), P("logos", "brand", f"{tk}_tile.png")
        if os.path.exists(src) and not os.path.exists(dst):
            shutil.copy(src, dst)


def build(offline=False, force_logos=False, force_hist=False, no_browser=False, only=None, workers=5):
    old = load_app_data()
    old_by_ticker = {r.get("ticker"): r for r in old.get("rows", []) if r.get("ticker")}
    snap = load(P("snapshot.json"), {})
    rows = {r["ticker"]: dict(r) for r in snap.get("rows", [])}
    for r in old.get("rows", []):
        keep = {k: v for k, v in r.items() if v not in (None, [], {}) and k not in ("hist", "perf", "stats")}
        rows.setdefault(r["ticker"], {}).update(keep)
    asof, src = old.get("asof") or snap.get("asof"), old.get("source") or snap.get("source")
    s, isc, fresh_hist = None, {}, {}
    sig, unchanged, fetched = None, False, None
    FAILED.clear()
    if not offline:
        try:
            s = http()
            r = s.get(f"{BASE}/market", timeout=30)
            r.raise_for_status()
            mk = parse_market(r.text)
            for tk, v in mk.items():
                d = rows.setdefault(tk, {"ticker": tk})
                # الاسم والقطاع المحفوظان لا يعاد تغييرهما
                v = {k: x for k, x in v.items() if not (k in ("name", "name_en", "sector") and d.get(k))}
                d.update({k: x for k, x in v.items() if x is not None or k in ("c1", "c7", "c30")})
            m = re.search(r"آخر تحديث للبيانات:\s*([^·<\n]+)", r.text)
            asof, src = (m.group(1).strip() if m else time.strftime("%Y-%m-%d")), "iraqsm.com"
            print(f"جدول السوق: {len(mk)} شركة")
            sig = mk and hashlib.md5(json.dumps(sorted((t, v.get("price"), v.get("traded"), v.get("c1")) for t, v in mk.items())).encode()).hexdigest()
            unchanged = (bool(mk) and not force_hist and not force_logos and load(STATE, {}).get("_sig") == sig
                         and all(old_by_ticker.get(t, {}).get("hist") for t in mk))
            if unchanged:
                print("لا توجد جلسة أو بيانات جديدة: لن يعاد تنزيل السجل أو الصفحات أو اللوغوهات.")
        except Exception as e:
            print("تعذّر الاتصال بالموقع — سيُستعمل المحفوظ:", e)
            s = None
    tickers = [t for t in rows if not only or t in only]
    if s and not unchanged:
        members = [m["ticker"] for ix in CFG.get("indices", []) for m in ix.get("members", [])]
        order = list(dict.fromkeys([t for t in members if t in tickers] + tickers))
        fetched = None
        if not no_browser:
            stored = {t: r["hist"][-1][0] for t, r in old_by_ticker.items() if r.get("hist")}
            fetched = browser_extract(order, force_hist, workers, rows, stored)
        now = time.time()
        for tk in tickers:
            if rows[tk].get("det"):
                rows[tk].setdefault("det_ts", now)
        pages = [t for t in tickers if fetched is None or t in fetched or now - rows[t].get("det_ts", 0) > 30 * 86400]
        print(f"جلب صفحات {len(pages)} شركة (الأرباح والتفاصيل)...")
        with ThreadPoolExecutor(12) as ex:
            for tk, info in ex.map(work, pages):
                if not info:
                    FAILED.add(tk)
                    continue
                d = rows[tk]
                d["det_ts"] = now
                for k in ("det", "actions"):
                    if info.get(k):
                        d[k] = info[k]
                if info["history"] and len(info["history"]) > 30:
                    fresh_hist[tk] = info["history"]
                if d.get("price") is None and info.get("price"):
                    d["price"] = info["price"]
        # اللوغوهات: لا نمسح موقع الهيئة (حتى 22 صفحة) إلا إذا ينقص لوغو فعلاً؛
        # والشركات التي لم يوجد لها لوغو لا نعيد البحث عنها قبل مرور 7 أيام
        miss_path = P("logos", "missing_v2.json")   # يعيد البحث مرة بالمطابقة المحسّنة
        miss, now = load(miss_path, {}), time.time()
        need = [tk for tk in tickers if force_logos or (not raw_logo(tk) and not have_logo(tk)
                and tk not in CFG.get("brand", {}) and tk not in miss)]  # ما بُحث عنه سابقاً لا يعاد (إلا مع --force-logos)
        if need:
            isc = isc_logo_urls(s)
            for tk in need:
                d = rows[tk]
                how = fetch_raw(s, dict(ticker=tk, name_ar=d.get("name", ""), name_en=d.get("name_en")), force_logos, isc)
                if how:
                    miss.pop(tk, None)
                    print(f"  لوغو {tk}: {how}")
                else:
                    miss[tk] = now
            with open(miss_path, "w", encoding="utf-8") as f:
                json.dump(miss, f)
    if sig and not unchanged and not only and not no_browser and fetched is not None and not FAILED:
        st = load(STATE, {})
        st["_sig"] = sig
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(st, f)
    hist_files = import_histories()
    rs_price, rs_index = import_rs_iq_histories()
    # دمج تاريخي غير هدّام:
    # 1) السجل السابق داخل data.json (أولوية مطلقة لقيمه)، 2) ملف OHLCV لملء الحقول الناقصة،
    # 3) الاستخراج الحي الجديد، 4) إغلاق RS.iq لسد التواريخ الناقصة فقط.
    for tk in rows:
        old_row = old_by_ticker.get(tk, {})
        prior = expand_compact_history(old_row.get("hist") or [])
        h = merge_price_history(prior, hist_files.get(tk), fresh_hist.get(tk), rs_price.get(tk))
        prior_idx = old_row.get("rsindex_hist") or []
        ri = merge_index_history(prior_idx, rs_index.get(tk))
        rows[tk]["_h"] = h
        rows[tk]["_ri"] = ri
        rows[tk]["_old_perf"] = old_row.get("perf") or {}
        rows[tk]["_old_stats"] = old_row.get("stats") or {}
        rows[tk]["_old_meta"] = old_row.get("history_meta") or {}
        rows[tk]["_history_sources"] = [name for name, arr in (
            ("iraqsm_ohlcv", hist_files.get(tk)),
            ("previous_data", prior),
            ("live_page_ohlcv", fresh_hist.get(tk)),
            ("rs_iq_closing_price", rs_price.get(tk))
        ) if arr]
    ensure_brand_tiles()
    out = []
    for tk, d in rows.items():
        d["name"] = clean_name(d.get("name"))
        h = d.pop("_h", [])
        ri = d.pop("_ri", [])
        old_perf = d.pop("_old_perf", {}) or {}
        old_stats = d.pop("_old_stats", {}) or {}
        old_meta = d.pop("_old_meta", {}) or {}
        sources_used = d.pop("_history_sources", [])
        good = reliable(h) if h else []
        d["rel_from"] = good[0][0] if good else None
        computed_perf = perf_from(good) if good else {}
        # نحافظ على أداء الشهر الموجود أصلاً في لقطة السوق، ونحسب بقية الفترات من السجل الممتد.
        for k, v in old_perf.items():
            if k == "m1" or k not in computed_perf:
                computed_perf[k] = v
        d["perf"] = computed_perf
        computed_stats = stats_from(good) if good else {}
        if h and len(good) < len(h):
            old_stats, computed_perf["m1"] = {}, perf_from(good).get("m1")  # لا نبقي أرقاماً محسوبة من أسعار خاطئة
        old_stats.update(computed_stats)
        d["stats"] = old_stats
        d["hist"] = compact(h) if h else []
        if ri:
            d["rsindex_hist"] = ri
        elif "rsindex_hist" not in d:
            d["rsindex_hist"] = []
        if h:
            new_meta = {
                "start": h[0][0], "end": h[-1][0], "records": len(h),
                "rsindex_start": ri[0][0] if ri else None,
                "rsindex_end": ri[-1][0] if ri else None,
                "rsindex_records": len(ri), "sources": sources_used
            }
            old_meta.update(new_meta)
            d["history_meta"] = old_meta
        meta = process_logo(tk, force_logos)
        if meta:
            d["logo"], d["logo_w"], d["logo_mode"] = meta["logo"], meta["logo_w"], meta["mode"]
            if meta.get("color"):
                d["color"] = meta["color"]
        else:
            d["logo"] = have_logo(tk)
        cfgc = next((m.get("color") for ix in CFG.get("indices", []) for m in ix.get("members", []) if m["ticker"] == tk and m.get("color")), None)
        if cfgc:
            d["color"] = cfgc
        b = CFG.get("brand", {}).get(tk)
        if b:  # لوغو وألوان يدوية ثابتة لا يغيّرها التحديث
            d.update(logo=f"logos/brand/{tk}.png", logo_w=f"logos/brand/{tk}_tile.png", logo_mode="white", color=b["color"], ink=b["ink"])
        pr = d.get("profits") or [[int(y), money(v)] for y, v in (d.get("det") or {}).get("profits", [])]
        pr = sorted([p for p in pr if p[1] is not None])
        d["profits"] = pr
        if pr:
            d["profit"], d["profit_year"] = pr[-1][1], pr[-1][0]
            d["growth"] = pct(pr[-1][1], pr[-2][1]) if len(pr) > 1 and pr[-2][1] and pr[-2][1] > 0 else None
        out.append(d)
    return dict(asof=asof, source=src, updated=time.strftime("%Y-%m-%d %H:%M"), rows=out, indices=CFG.get("indices", []))


def main():
    a = sys.argv
    only = None
    if "--only" in a:
        only = set(a[a.index("--only") + 1].upper().split(","))
    workers = int(a[a.index("--workers") + 1]) if "--workers" in a else 5
    prev = (load_app_data() or {}).get("updated")
    set_status("running", "")
    try:
        out = build(offline="--offline" in a, force_logos="--force-logos" in a, force_hist="--force-history" in a,
                    no_browser="--no-browser" in a, only=only, workers=workers)
        json.dump(out, open(P("data.json"), "w", encoding="utf-8"), ensure_ascii=False)
        open(P("data.js"), "w", encoding="utf-8").write("window.ISX_DATA=" + json.dumps(out, ensure_ascii=False) + ";")
    except BaseException:
        set_status("done", "", prev)
        raise
    set_status("done", "", out.get("updated"))
    print("تم التحديث. اضغط الزر أعلى صفحة البرنامج (أو F5) لعرض البيانات الجديدة.")


if __name__ == "__main__":
    main()
