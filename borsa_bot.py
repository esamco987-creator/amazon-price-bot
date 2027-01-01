#!/usr/bin/env python3
# بوت قناة «بورصة أسعار وعروض مصر» @BorsaMasrOffers
# يفحص مجلات عروض الماركتات الجديدة كل ساعة ويحطها في طابور، وينشر
# بوست واحد كل 50 دقيقة (حد أقصى 2/ساعة، 09:30-22:30) بالأقوى أولاً،
# وما ينشرش عرض لسه ما بدأش. في الوضع اليدوي يبعت لعصام بزرين (انشر / ارفض).
# التوكن من متغير البيئة BORSA_BOT_TOKEN (في ~/env.sh) — مش مكتوب هنا أبداً.
# نسخة 2026-12-31: إصلاح 400 تليجرام (وصف الخطأ في اللوج + بديل نصي لو
# الصورة فشلت + كابشن ≤1024)، العرض اللي يفشل 3 مرات يتشال ويتبلغ عصام،
# وأسعار السلع من مصادر بديلة (مصراوي/البلد قبل مباشر).
# نسخة 2027-01-01: عروض الماركتات تنزل بالصور نفسها (كل صفحات المجلة
# ألبومات 10 صور) مش بصورة غلاف ولينك، بطلب عصام. الصور بتتنزل وتترفع
# ملفات (مش لينكات، عشان .jfif ونوع المحتوى كانوا بيوقعوا sendPhoto بـ400)،
# والكابشن من غير لينك المجلة. النص باللينك احتياطي بس لو الصور فشلت كلها.
# نسخة 2027-01-01.2: تحت كل بوست في القناة زرارين لقناة «عروض
# وخصومات» وقناة الذهب، بطلب عصام. الألبوم ما بياخدش أزرار في
# تليجرام، فبعد ألبومات العرض بتتبعت رسالة صغيرة تحتها الزرارين؛
# الصورة الواحدة والبوست النصي بياخدوا الزرارين عليهم مباشرة.
# نسخة 2027-01-01.3: الزرارين جنب بعض في صف واحد (بطلب عصام)،
# والصور بتتحاول 3 مرات (جلب المجلة وتنزيل كل صورة وإرسالها) قبل
# البديل النصي، ولو نزل البديل النصي بيتبلغ عصام خاصاً بالسبب — عشان
# بوست بيم 1/1 نزل نصي بلينك من أول فشل من غير ما يبان له سبب.
# نسخة 2026-12-31.2: بوست الأسعار ما ينزلش ناقص أبداً — لازم القسمين
# يكتملوا (دواجن ≥3 أصناف وسلع ≥8)، محاولة كل ربع ساعة من 9 صباحاً مع
# حفظ القسم اللي اكتمل، ولو ما اكتملش لحد 20:00 ما ينشرش ويبلّغ عصام
# مرة واحدة بالسبب. (سبب بوست 31/12 الناقص: الشرط القديم كان «أي قسم
# يجيب بيانات ينشر»، فنزلت الدواجن بصنف واحد 22:32 واتقفل اليوم.)
import os, json, time, urllib.request, urllib.parse, urllib.error, re, html
from datetime import datetime, timezone, timedelta, date

VERSION = "2027-01-01.3"
CAIRO = timezone(timedelta(hours=2))
POST_GAP_MIN = 50
MAX_PER_HOUR = 2
WINDOW_START_H = 9.5
WINDOW_END_H = 22.5
MAX_ATTEMPTS = 3          # العرض اللي يفشل كده يتشال من الطابور
FAIL_COOLDOWN_SEC = 600   # بعد أي فشل نشر، استنى 10 دقايق قبل المحاولة الجاية
PRICES_RETRY_SEC = 900    # الأسعار الناقصة تتحاول كل ربع ساعة لحد ما تكتمل
PRICES_START_H = 9        # بوست الأسعار من 9 صباحاً أول ما يكتمل
PRICES_CUTOFF_H = 20      # بعد 20:00 ما ينشرش أسعار اليوم خالص ويبلّغ عصام
MIN_POULTRY_ITEMS = 3     # أقل عدد أصناف دواجن/بيض عشان القسم يعتبر كامل
MIN_BASIC_ITEMS = 8       # أقل عدد سلع أساسية عشان القسم يعتبر كامل
CAPTION_LIMIT = 1024      # حد كابشن الصورة في تليجرام
ALBUM_MAX = 10           # أقصى صور في ألبوم تليجرام الواحد
PHOTO_MAX_BYTES = 10 * 1024 * 1024   # حد حجم الصورة في تليجرام
TEXT_LIMIT = 4096         # حد الرسالة النصية في تليجرام
BIG_MARKETS = ["كارفور", "هايبر وان", "فتح الله", "رنين", "بيم", "كازيون",
               "أولاد رجب", "المحلاوي", "سبينس", "لولو", "مترو"]

TOKEN = os.environ.get("BORSA_BOT_TOKEN", "")
CHANNEL = "@BorsaMasrOffers"
# زرارين تحت كل بوست في القناة (بطلب عصام 2027-01-01)
CHANNEL_BUTTONS = {"inline_keyboard": [[
    {"text": "🔥 عروض وخصومات", "url": "https://t.me/PromoCodeOnlain"},
    {"text": "🪙 الذهب والدولار", "url": "https://t.me/GoldDollaregypt"}]]}
IMAGE_ATTEMPTS = 3        # محاولات الصور قبل البديل النصي (آخر حل)


def _buttons_markup():
    return json.dumps(CHANNEL_BUTTONS)
BASE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(BASE, "borsa_state.json")
SOURCE = "https://www.wowdeals.me/ar/eg/catalogs"
API = f"https://api.telegram.org/bot{TOKEN}"


class TelegramError(Exception):
    """خطأ من تليجرام بوصفه الحقيقي (description) مش HTTPError بس."""
    def __init__(self, code, description):
        super().__init__(f"Telegram {code}: {description}")
        self.code = code
        self.description = description


def api(method, **params):
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(f"{API}/{method}", data=data)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            res = json.load(r)
    except urllib.error.HTTPError as e:
        # اقرأ جسم الرد: فيه description بيقول سبب الرفض بالظبط
        # (مثلاً: wrong type of the web page content / chat not found /
        #  caption is too long) بدل «HTTP Error 400» العمياء.
        try:
            body = json.loads(e.read().decode("utf-8", "ignore"))
        except Exception:
            body = {}
        raise TelegramError(body.get("error_code", e.code),
                            body.get("description") or str(e)) from None
    if not res.get("ok", True):
        raise TelegramError(res.get("error_code"), res.get("description", ""))
    return res


def api_upload(method, fields, files):
    """رفع ملفات لتليجرام (multipart). files: قائمة
    (اسم الحقل, اسم الملف, البايتات, نوع المحتوى). الرفع كملف بيعدي
    مشاكل إرسال لينك الصورة (تليجرام كان بيرفض .jfif/نوع المحتوى بـ400)."""
    boundary = "borsa" + str(int(time.time() * 1000))
    body = b""
    for k, v in fields.items():
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f'name="{k}"\r\n\r\n{v}\r\n').encode()
    for field, filename, data, ctype in files:
        body += (f"--{boundary}\r\nContent-Disposition: form-data; "
                 f'name="{field}"; filename="{filename}"\r\n'
                 f"Content-Type: {ctype}\r\n\r\n").encode() + data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        f"{API}/{method}", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            res = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode("utf-8", "ignore"))
        except Exception:
            err = {}
        raise TelegramError(err.get("error_code", e.code),
                            err.get("description") or str(e)) from None
    if not res.get("ok", True):
        raise TelegramError(res.get("error_code"), res.get("description", ""))
    return res


def fetch(url, browser=False):
    # Bing RSS بيرد HTML لو الـUser-Agent متصفح كامل، فالبحث بالبسيط،
    # ومواقع الأخبار (مصراوي مثلاً) بتقفل 403 على البسيط فالمقال بالمتصفح.
    ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
          if browser else "Mozilla/5.0")
    req = urllib.request.Request(url, headers={
        "User-Agent": ua,
        "Accept-Language": "ar-EG,ar;q=0.9,en;q=0.8",
    })
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")


def parse(page):
    cards = []
    parts = re.split(r'(https://cdn\.wowdeals\.me/uploads/catalogues/[^"]+\.jpg)', page)
    for i in range(1, len(parts), 2):
        cover, chunk = parts[i], (parts[i + 1] if i + 1 < len(parts) else "")
        link_m = re.search(r'href="(https://www\.wowdeals\.me/ar/eg/[^"]+/catalogs/[^"]+)"', chunk)
        if not link_m:
            continue
        link = html.unescape(link_m.group(1))
        alt_m = re.search(r'alt="([^"]+)"', chunk[:500])
        title = html.unescape(alt_m.group(1)).strip() if alt_m else ""
        text = html.unescape(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', chunk[:4000]))).strip()
        mk = re.search(r'بواسطة\s+(.+?)\s+' + re.escape(title), text)
        market = mk.group(1).strip() if mk else ""
        per = re.search(r'([\d٠-٩]+\s+\S+\s*-\s*[\d٠-٩]+\s+\S+|[\d٠-٩]+\s*-\s*[\d٠-٩]+\s+\S+)\s+بواسطة', text)
        period = per.group(1).strip() if per else ""
        cards.append({"title": title, "period": period, "market": market,
                      "link": link, "cover": cover})
    seen, out = set(), []
    for c in cards:
        if c["link"] not in seen:
            seen.add(c["link"]); out.append(c)
    return out


def post_text(c, limit=TEXT_LIMIT, include_link=False, pages=0):
    """نص البوست مقصوص على الحد المطلوب (1024 للكابشن، 4096 للنص).
    الكابشن من غير لينك المجلة (الصور نفسها هي البوست، بطلب عصام)؛
    اللينك بيظهر بس في البديل النصي لو الصور فشلت. القص من
    العنوان/اسم الماركت بس، والتذييل يفضل كامل."""
    footer = [""]
    if include_link:
        footer += ["شوف المجلة كاملة بالأسعار 👇", c.get("link", ""), ""]
    elif pages > 1:
        footer += [f"📄 المجلة كاملة {pages} صورة في البوست 👇", ""]
    footer += ["📊 بورصة أسعار وعروض مصر — اشترك عشان يوصلك جديد العروض أول بأول"]
    period_line = f"📅 العرض ساري: {c['period']}" if c.get("period") else None
    fixed = "\n".join(([period_line] if period_line else []) + footer)
    head_budget = limit - len(fixed) - 2  # سطرين: الماركت + العنوان
    market = (c.get("market") or "").strip()
    title = (c.get("title") or "").strip()
    head = f"🛒 عروض {market}\n📢 {title}"
    if len(head) > head_budget:
        # قص العنوان الأول، ولو لسه طويل قص اسم الماركت
        overflow = len(head) - head_budget
        title = title[:max(0, len(title) - overflow - 1)].rstrip() + "…"
        head = f"🛒 عروض {market}\n📢 {title}"
    if len(head) > head_budget:
        market = market[:max(0, head_budget - 20)].rstrip() + "…"
        head = f"🛒 عروض {market}\n📢 {title[:50]}…"
    text = head + "\n" + fixed
    return text[:limit]


MONTHS = {"يناير":1,"فبراير":2,"مارس":3,"أبريل":4,"ابريل":4,"مايو":5,"يونيو":6,
          "يوليو":7,"أغسطس":8,"اغسطس":8,"سبتمبر":9,"أكتوبر":10,"اكتوبر":10,
          "نوفمبر":11,"ديسمبر":12}
AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def parse_period(period, today=None):
    """يرجع (تاريخ البداية، تاريخ النهاية) من نص زي «20 - 27 ديسمبر»
    أو «28 ديسمبر - 5 يناير». لو معرفش يقراه يرجع (None, None)."""
    today = today or datetime.now(CAIRO).date()
    p = (period or "").translate(AR_DIGITS)
    m = re.search(r'(\d{1,2})\s+(\S+)\s*-\s*(\d{1,2})\s+(\S+)', p)
    if m and m.group(2) in MONTHS and m.group(4) in MONTHS:
        d1, mo1, d2, mo2 = int(m.group(1)), MONTHS[m.group(2)], int(m.group(3)), MONTHS[m.group(4)]
    else:
        m = re.search(r'(\d{1,2})\s*-\s*(\d{1,2})\s+(\S+)', p)
        if not (m and m.group(3) in MONTHS):
            return None, None
        d1, d2, mo1 = int(m.group(1)), int(m.group(2)), MONTHS[m.group(3)]
        mo2 = mo1
    try:
        start = date(today.year, mo1, d1)
        end = date(today.year, mo2, d2)
    except ValueError:
        return None, None
    if end < start:            # عبور سنة: 28 ديسمبر - 5 يناير
        end = date(today.year + 1, mo2, d2)
    if end < today and (today - end).days > 180:   # فترة السنة الجاية
        start = date(today.year + 1, mo1, d1)
        end = date(end.year + 1, mo2, d2)
    return start, end


def priority(c, today=None):
    """الأقوى الأول: اللي بيخلص قريب، وبعده الماركتات الكبيرة."""
    today = today or datetime.now(CAIRO).date()
    _s, end = parse_period(c.get("period", ""), today)
    days_left = (end - today).days if end else 30
    big = 0 if any(b in (c.get("market") or "") for b in BIG_MARKETS) else 1
    return (days_left, big)


def load_state():
    if os.path.exists(STATE):
        s = json.load(open(STATE, encoding="utf-8"))
    else:
        s = {"owner": None, "seen": [], "pending": {}, "offset": 0}
    s.setdefault("seen", []); s.setdefault("pending", {})
    s.setdefault("queue", []); s.setdefault("offset", 0)
    return s


def save_state(s):
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE)


def catalog_images(c):
    """كل صور صفحات المجلة من صفحة العرض على wowdeals
    (JSON اسمه catalog-sources جوّه الصفحة). الجلب بيتحاول 3 مرات،
    ولو الـJSON مش موجود بنلقط لينكات صور الـCDN من الصفحة نفسها،
    وآخر حل صورة الغلاف لوحدها بدل ما البوست يضيع."""
    urls, page = [], ""
    for attempt in range(IMAGE_ATTEMPTS):
        try:
            page = fetch(c["link"], browser=True)
            m = re.search(r'id="catalog-sources">(.*?)</script>', page, re.S)
            urls = json.loads(m.group(1)) if m else []
            if urls:
                break
            urls = re.findall(
                r'https://cdn\.wowdeals\.me/uploads/catalogues/[^"\' ]+'
                r'\.(?:jpe?g|jfif|png|webp)', page, re.I)
            if urls:
                break
            print(f"catalog images empty (attempt {attempt + 1}): "
                  f"{c.get('link','')}", flush=True)
        except Exception as e:
            print(f"catalog images fetch failed attempt {attempt + 1} "
                  f"({e}): {c.get('link','')}", flush=True)
        if attempt + 1 < IMAGE_ATTEMPTS:
            time.sleep(2)
    out, seen = [], set()
    for u in urls:
        u = html.unescape(str(u)).strip()
        if u and u not in seen and re.search(
                r'\.(jpe?g|jfif|png|webp)(\?|$)', u, re.I):
            seen.add(u); out.append(u)
    if not out and c.get("cover"):
        out = [c["cover"]]
    return out


def _image_kind(data):
    """نوع الصورة الحقيقي من بايتاتها (الامتداد مش مضمون: .jfif مثلاً
    بايتاته JPEG وتليجرام بيرفضه كلينك). يرجع (امتداد, نوع) أو None."""
    if data[:3] == b"\xff\xd8\xff":
        return "jpg", "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None


def _image_size(data, ext):
    """(العرض, الارتفاع) من هيدر JPEG/PNG، أو (0, 0) لو مش مقروء.
    تليجرام بيرفض صورة مجموع أبعادها >10000 أو نسبتها >20:1."""
    try:
        if ext == "png":
            return (int.from_bytes(data[16:20], "big"),
                    int.from_bytes(data[20:24], "big"))
        if ext == "jpg":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1; continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2):
                    return (int.from_bytes(data[i + 7:i + 9], "big"),
                            int.from_bytes(data[i + 5:i + 7], "big"))
                if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                    i += 2; continue
                i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
    except Exception:
        pass
    return 0, 0


def _download_image_once(url):
    """ينزّل صورة ويتحقق إنها صورة حقيقية في حدود تليجرام.
    يرجع (اسم ملف, بايتات, نوع) أو يرمي استثناء بالسبب."""
    req = urllib.request.Request(url, headers={
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/120.0.0.0 Safari/537.36"),
        "Accept-Language": "ar-EG,ar;q=0.9,en;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read(PHOTO_MAX_BYTES + 1)
    if len(data) > PHOTO_MAX_BYTES:
        raise ValueError(f"الصورة أكبر من 10MB ({len(data)} بايت)")
    kind = _image_kind(data)
    if not kind:
        raise ValueError("الملف اللي نزل مش صورة JPEG/PNG/WebP")
    ext, ctype = kind
    w, h = _image_size(data, ext)
    if w and h and (w + h > 10000 or max(w, h) > 20 * min(w, h)):
        raise ValueError(f"أبعاد الصورة بره حدود تليجرام ({w}x{h})")
    return f"page.{ext}", data, ctype


def _download_image(url):
    """تنزيل الصورة بيتحاول 3 مرات قبل ما تتخطى (فشل شبكة لحظي على
    الموبايل كان بيوقع البوست كله للبديل النصي)."""
    last = None
    for attempt in range(IMAGE_ATTEMPTS):
        try:
            return _download_image_once(url)
        except Exception as e:
            last = e
            print(f"image download attempt {attempt + 1} failed ({e}): {url}",
                  flush=True)
            if attempt + 1 < IMAGE_ATTEMPTS:
                time.sleep(2)
    raise last


def _send_images(chat_id, c, urls, start, caption, preview=False,
                 reply_markup=None):
    """يبعت صور المجلة من أول start، ألبوم كل 10 صور والكابشن على أول
    ألبوم. يرجع عدد الصور اللي اتبعتت. في المعاينة (preview) بيبعت أول
    ألبوم بس. لو وقف في النص، c['sent_pages'] بيقول وصلنا لفين عشان
    المحاولة الجاية تكمل من غير تكرار اللي نزل. reply_markup بيتركب
    بس لو اللي هيتبعت صورة واحدة (sendPhoto بياخد أزرار، الألبوم لا)."""
    sent = 0
    chunks = [urls[i:i + ALBUM_MAX]
              for i in range(start, len(urls), ALBUM_MAX)]
    if preview:
        chunks = chunks[:1]
    for ci, chunk in enumerate(chunks):
        files, media = [], []
        for url in chunk:
            try:
                filename, data, ctype = _download_image(url)
            except Exception as e:
                print(f"image download failed ({e}): {url}", flush=True)
                continue
            field = f"file{len(files)}"
            files.append((field, filename, data, ctype))
            item = {"type": "photo", "media": f"attach://{field}"}
            if ci == 0 and not media:
                item["caption"] = caption
            media.append(item)
        if not files:
            if sent == 0 and ci == 0:
                raise ValueError("ولا صورة من صور المجلة نزلت")
            print(f"album {ci + 1}: كل صوره فشلت، بنكمل اللي بعده",
                  flush=True)
            if not preview:
                c["sent_pages"] = start + (ci + 1) * ALBUM_MAX
            continue
        if len(files) == 1:
            fields = {"chat_id": chat_id, "caption": caption if ci == 0
                      else f"تكملة عروض {c.get('market') or ''} 👇"}
            if reply_markup and len(chunks) == 1:
                fields["reply_markup"] = reply_markup
            api_upload("sendPhoto", fields,
                       [("photo", files[0][1], files[0][2], files[0][3])])
        else:
            if ci > 0:
                media[0]["caption"] = f"تكملة عروض {c.get('market') or ''} 👇"
            api_upload("sendMediaGroup",
                       {"chat_id": chat_id, "media": json.dumps(media)},
                       files)
        sent += len(files)
        if not preview:
            c["sent_pages"] = min(len(urls), start + (ci + 1) * ALBUM_MAX)
        if ci + 1 < len(chunks):
            time.sleep(1)
    return sent


def _send_card(chat_id, c, reply_markup=None, preview=False,
               channel_buttons=False, on_text_fallback=None):
    """يبعت العرض بالصور نفسها: كل صفحات المجلة ألبومات والكابشن من
    غير لينك. الصور بتتحاول IMAGE_ATTEMPTS مرات (جلب المجلة من أول
    وجديد كل محاولة) قبل ما نلجأ للبديل النصي باللينك كآخر حل،
    وساعتها السبب بيتسجل وon_text_fallback بيبلغ عصام خاصاً. لو فشل
    بعد ما جزء نزل، بيرمي الخطأ عشان المحاولة الجاية تكمل من
    c['sent_pages'] من غير تكرار.
    channel_buttons=True (النشر في القناة بس، مش المعاينة): زرارين
    قناة العروض وقناة الذهب جنب بعض تحت البوست. النصي والصورة
    الواحدة بياخدوهم عليهم مباشرة، والألبومات بتتبعها رسالة صغيرة
    بالزرارين لأن sendMediaGroup ما بياخدش أزرار."""
    buttons = _buttons_markup() if channel_buttons else None
    markup = reply_markup or buttons
    if c.get("text_only"):
        params = {"chat_id": chat_id, "text": c["text"][:TEXT_LIMIT]}
        if markup:
            params["reply_markup"] = markup
        return api("sendMessage", **params)
    start = 0 if preview else int(c.get("sent_pages") or 0)
    attempts = 1 if preview else IMAGE_ATTEMPTS
    urls, remaining, last_err = [], 0, None
    for attempt in range(attempts):
        urls = catalog_images(c)
        if buttons and urls and start >= len(urls):
            # الصور نزلت كلها في محاولة قبل كده ووقفنا عند رسالة
            # الزرارين: نبعتها هي بس، من غير إعادة أي صورة
            return api("sendMessage", chat_id=chat_id,
                       text="👇 تابع قنواتنا التانية:", reply_markup=buttons)
        caption = (f"تكملة عروض {c.get('market') or ''} 👇" if start
                   else post_text(c, CAPTION_LIMIT, pages=len(urls)))
        remaining = len(urls) - start
        try:
            sent = _send_images(chat_id, c, urls, start, caption,
                                preview=preview,
                                reply_markup=buttons if remaining == 1 else None)
            if sent == 0:
                raise ValueError("ولا صورة اتبعتت")
            last_err = None
            break
        except Exception as e:
            if start or int(c.get("sent_pages") or 0) > start:
                raise   # جزء نزل خلاص: نكمل بعدين، مش بوست نصي مكرر
            last_err = e
            print(f"images attempt {attempt + 1}/{attempts} failed ({e}): "
                  f"{c.get('link','')}", flush=True)
            if attempt + 1 < attempts:
                time.sleep(3)
    if last_err is not None:
        print(f"images failed after {attempts} attempts ({last_err}), "
              f"falling back to text: {c.get('link','')}", flush=True)
        params = {"chat_id": chat_id,
                  "text": post_text(c, TEXT_LIMIT, include_link=True),
                  "disable_web_page_preview": "true"}
        if markup:
            params["reply_markup"] = markup
        res = api("sendMessage", **params)
        if on_text_fallback:
            on_text_fallback(last_err)
        return res
    if reply_markup:
        # الألبوم ما بياخدش أزرار، فالأزرار في رسالة لوحدها بعده
        note = (f"👆 معاينة أول {min(ALBUM_MAX, len(urls))} صورة من "
                f"{len(urls)} — النشر هينزّل المجلة كاملة بالصور")
        return api("sendMessage", chat_id=chat_id, text=note,
                   reply_markup=reply_markup)
    if buttons and remaining != 1:
        # الألبومات نزلت، والزرارين في رسالة صغيرة تحتها على طول.
        # لو الرسالة دي فشلت، sent_pages واصل للآخر والمحاولة الجاية
        # هتبعت الزرارين بس (الفرع اللي فوق) من غير تكرار الصور.
        return api("sendMessage", chat_id=chat_id,
                   text="👇 تابع قنواتنا التانية:", reply_markup=buttons)
    return None


def send_draft(owner, c):
    kb = {"inline_keyboard": [[
        {"text": "✅ انشر في القناة", "callback_data": "pub:" + c["link"][-60:]},
        {"text": "❌ ارفض", "callback_data": "rej:" + c["link"][-60:]}]]}
    _send_card(owner, c, reply_markup=json.dumps(kb), preview=True)


def publish_card(state, c):
    def _fallback_notify(err):
        if state.get("owner"):
            _notify_owner(
                state,
                f"⚠️ عروض {c.get('market') or ''} نزلت نصي بلينك من غير "
                f"صور بعد {IMAGE_ATTEMPTS} محاولات.\nالسبب: {err}\n"
                f"{c.get('link') or ''}")
    _send_card(CHANNEL, c, channel_buttons=True,
               on_text_fallback=_fallback_notify)


def check_new(state):
    """يجمع المجلات الجديدة في طابور نشر بدل نشرها كلها مرة واحدة."""
    if not state["owner"]:
        return
    today = datetime.now(CAIRO).date()
    queue = state.setdefault("queue", [])
    queued = {c["link"] for c in queue}
    added = 0
    for c in parse(fetch(SOURCE)):
        if c["link"] in state["seen"] or c["link"] in queued:
            continue
        start, end = parse_period(c.get("period", ""), today)
        if end and end < today:
            state["seen"].append(c["link"])      # عرض خلص، ما ينزلش
            continue
        c["not_before"] = start.isoformat() if start else ""
        c["attempts"] = 0
        queue.append(c)
        queued.add(c["link"])
        added += 1
    if added:
        queue.sort(key=lambda c: priority(c, today))
        save_state(state)
        print(f"queued {added} offers, queue={len(queue)}", flush=True)


def _notify_owner(state, text):
    try:
        api("sendMessage", chat_id=state["owner"], text=text[:TEXT_LIMIT])
    except Exception as e:
        print("owner notify failed:", e, flush=True)


def publish_tick(state, now=None):
    """ينشر بوست عروض واحد من الطابور لو جه ميعاده وجه دوره.
    يرجع True لو نشر فعلاً. العرض اللي يفشل يرجع آخر الطابور (مش أوله
    عشان ما يسدش اللي وراه)، وبعد 3 محاولات يتشال ويتبلغ عصام مرة واحدة."""
    if not state.get("owner"):
        return False
    now = now or datetime.now(CAIRO)
    hour = now.hour + now.minute / 60
    if not (WINDOW_START_H <= hour < WINDOW_END_H):
        return False
    queue = state.setdefault("queue", [])
    today = now.date()
    # شيل اللي خلص قبل ما ييجي دوره
    alive = []
    for c in queue:
        _s, end = parse_period(c.get("period", ""), today)
        if end and end < today:
            state["seen"].append(c["link"])
        else:
            alive.append(c)
    if len(alive) != len(queue):
        state["queue"] = queue = alive
        save_state(state)
    ready = [c for c in queue
             if not c.get("not_before") or c["not_before"] <= today.isoformat()]
    if not ready:
        return False
    if now.timestamp() - state.get("last_offer_post", 0) < POST_GAP_MIN * 60:
        return False
    if now.timestamp() - state.get("last_offer_fail", 0) < FAIL_COOLDOWN_SEC:
        return False
    sent = [t for t in state.get("offer_post_times", [])
            if now.timestamp() - t < 3600]
    if len(sent) >= MAX_PER_HOUR:
        return False
    ready.sort(key=lambda c: priority(c, today))
    c = ready[0]
    queue.remove(c)                               # احجز قبل الإرسال ضد التكرار
    state["seen"].append(c["link"])
    save_state(state)
    try:
        if state.get("auto", True):
            publish_card(state, c)
            _notify_owner(state, f"نزل لوحده ✅ عروض {c['market']}")
        else:
            state["pending"][c["link"][-60:]] = c
            save_state(state)
            send_draft(state["owner"], c)
    except Exception as e:
        state["seen"].remove(c["link"])
        state["pending"].pop(c["link"][-60:], None)
        c["attempts"] = c.get("attempts", 0) + 1
        state["last_offer_fail"] = now.timestamp()
        print(f"offer publish failed (attempt {c['attempts']}/{MAX_ATTEMPTS}): {e}",
              flush=True)
        if c["attempts"] >= MAX_ATTEMPTS:
            state["seen"].append(c["link"])       # يتشال نهائياً من الطابور
            save_state(state)
            _notify_owner(
                state,
                f"شلت عرض من الطابور بعد {MAX_ATTEMPTS} محاولات فاشلة ❌\n"
                f"عروض {c.get('market') or ''} — {c.get('title') or ''}\n"
                f"{c.get('link') or ''}\nالسبب: {e}")
        else:
            queue.append(c)                       # آخر الطابور، مش أوله
            save_state(state)
        return False
    state["last_offer_post"] = now.timestamp()
    state["offer_post_times"] = sent + [now.timestamp()]
    save_state(state)
    return True


def handle_updates(state):
    res = api("getUpdates", offset=state["offset"], timeout=30)
    for u in res.get("result", []):
        state["offset"] = u["update_id"] + 1
        msg = u.get("message") or {}
        text = msg.get("text", "")
        if text.startswith("/start"):
            if state["owner"] and msg["chat"]["id"] != state["owner"]:
                continue  # المالك اتسجل خلاص، محدش تاني ياخد مكانه
            state["owner"] = msg["chat"]["id"]
            api("sendMessage", chat_id=state["owner"],
                text="تمام يا عصام ✅ أنا بوت بورصة أسعار وعروض مصر.\n"
                     "هبعتلك كل مجلة عروض جديدة هنا، واللي تدوس عليه «انشر» بس هو اللي هينزل القناة.")
            save_state(state)
            check_new(state)
        if text.startswith("/auto") and state.get("owner"):
            state["auto"] = True; save_state(state)
            api("sendMessage", chat_id=state["owner"], text="النشر التلقائي اشتغل ✅ هنشر العروض والأسعار لوحدي")
        if text.startswith("/manual") and state.get("owner"):
            state["auto"] = False; save_state(state)
            api("sendMessage", chat_id=state["owner"], text="رجعنا للموافقة اليدوية ✅ هبعتلك كل بوست توافق عليه الأول")
        if text.startswith("/prices") and state.get("owner"):
            send_prices_draft(state, force=True)
        cb = u.get("callback_query")
        if cb:
            action, key = cb["data"].split(":", 1)
            c = state["pending"].pop(key, None)
            api("answerCallbackQuery", callback_query_id=cb["id"])
            if c and action == "pub":
                try:
                    publish_card(state, c)
                    label = "بوست الأسعار" if c.get("text_only") else f"عروض {c.get('market')}"
                    api("sendMessage", chat_id=state["owner"], text=f"اتنشر ✅ {label}")
                except Exception as e:
                    state["pending"][key] = c  # يفضل موجود عشان يقدر يدوس تاني
                    api("sendMessage", chat_id=state["owner"],
                        text=f"معرفتش أنشر {c.get('market') or 'بوست الأسعار'} ❌ اتأكد إني مشرف في القناة وعندي صلاحية النشر، وبعدين دوس «انشر» تاني.\n({e})")
            elif c:
                api("sendMessage", chat_id=state["owner"], text="اترفض ❌ " + (c.get("market") or "بوست الأسعار"))
            save_state(state)


def main():
    if not TOKEN:
        print("BORSA_BOT_TOKEN مش موجود في البيئة — حطه في ~/env.sh الأول")
        return
    state = load_state()
    print(f"borsa_bot started v{VERSION}, queue={len(state.get('queue', []))}",
          flush=True)
    last_check = 0
    while True:
        # كل مهمة لوحدها: فشل الأسعار ما يوقفش العروض والعكس
        try:
            handle_updates(state)
        except Exception as e:
            print("updates error:", e, flush=True)
            time.sleep(15)
        try:
            if time.time() - last_check > 3600:
                last_check = time.time()
                check_new(state)
        except Exception as e:
            print("check_new error:", e, flush=True)
        try:
            publish_tick(state)
        except Exception as e:
            print("publish_tick error:", e, flush=True)
        try:
            prices_tick(state)
        except Exception as e:
            print("prices error:", e, flush=True)


# ===== بورصة الأسعار: بوست أسعار السلع اليومي =====
# قاعدة ثابتة (2026-12-31.2): البوست ما ينزلش ناقص أبداً. لازم قسم
# الدواجن والبيض (≥3 أصناف) وقسم السلع الأساسية (≥8 أصناف) يكتملوا
# مع بعض. المحاولة من 9 صباحاً وكل ربع ساعة، والقسم اللي اكتمل بيتحفظ
# في الحالة فالمحاولة الجاية بتجيب الناقص بس. لو وصلنا 20:00 ولسه
# ناقص، ما ينشرش أسعار اليوم خالص ويبلّغ عصام على الخاص مرة واحدة.
# ملحوظة: موقع مباشر بيرد 403 على جلب المقال، فمصادر السلع مصراوي/البلد
# قبله. وبحث الدواجن كان بيقف عند أول استعلام حتى لو نتايجه قديمة،
# فدلوقتي الاستعلامين بيتجمعوا والأحدث الأول.
import urllib.parse as _up
from email.utils import parsedate_to_datetime


def _news_links(query, domain):
    q = _up.quote(query)
    rss = fetch(f"https://www.bing.com/news/search?q={q}&format=rss")
    out = []
    for item in re.findall(r'<item>(.*?)</item>', rss, re.S):
        t = re.search(r'<title>(.*?)</title>', item, re.S)
        l = re.search(r'<link>(.*?)</link>', item, re.S)
        d = re.search(r'<pubDate>(.*?)</pubDate>', item, re.S)
        if not (t and l):
            continue
        url = html.unescape(l.group(1))
        m = re.search(r'[?&]url=([^&]+)', url)
        if m:
            url = _up.unquote(m.group(1))
        if domain in url:
            out.append((html.unescape(t.group(1)), url, d.group(1) if d else ""))
    return out


def _pub_ts(pubdate):
    """تاريخ نشر الخبر كـtimestamp، أو 0 لو مش مقروء (الأحدث الأول)."""
    try:
        return parsedate_to_datetime(pubdate).timestamp()
    except Exception:
        return 0


def _article_text(url):
    p = fetch(url, browser=True)
    return html.unescape(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', p)))


# مصادر أسعار السلع الأساسية بالترتيب: اللي يرد الأول ويطلع أسعار يكفي.
# كلها بتنقل نفس بيانات بوابة أسعار السلع المحلية (مجلس الوزراء).
BASIC_SOURCES = [
    ("أسعار السلع الأساسية اليوم مصراوي", "masrawy.com"),
    ("أسعار السلع الغذائية اليوم البلد", "elbalad.news"),
    ("أسعار السلع الأساسية في مصر اليوم مباشر", "mubasher.info"),
]


def basic_prices():
    """أسعار السلع الأساسية من أول مصدر يطلع قسم كامل (≥8 أصناف)،
    والأحدث الأول جوّه كل مصدر. لو ولا مصدر كمّل، يرجع أحسن اللي لقاه
    (أقل من الحد) عشان الحالة تتسجل، والنشر بيتمنع فوق."""
    best = []
    for query, domain in BASIC_SOURCES:
        try:
            links = _news_links(query, domain)
        except Exception as e:
            print(f"basic prices search failed ({domain}): {e}", flush=True)
            continue
        links.sort(key=lambda x: _pub_ts(x[2]), reverse=True)
        print(f"basic prices: {domain} links={len(links)}", flush=True)
        for _t, url, _d in links[:5]:
            try:
                text = _article_text(url)
            except Exception as e:
                print(f"basic prices article failed ({domain}): {e}", flush=True)
                continue
            items, seen = [], set()
            for name, price in re.findall(
                    r'((?:كيلو|لتر)[^:]{2,30}):\s*([\d.]+)\s*جنيه', text):
                name = re.sub(r'\s+', ' ', name.replace(".", " ")).strip()
                if name and name not in seen:
                    seen.add(name); items.append((name, price))
            print(f"basic prices: {domain} items={len(items)} {_d}",
                  flush=True)
            if len(items) >= MIN_BASIC_ITEMS:
                return items
            if len(items) > len(best):
                best = items
    return best


# أنماط الدواجن بصيغ المال نيوز المختلفة (اتفحصت على مقالات 29-31/12):
# «الدواجن البيضاء من 80 إلى 85»، «الساسو 105 جنيه»، «البلدى حول 110»،
# «الأمهات البيضاء 50 جنيهًا»، «بورصة الدواجن محمد عادل 70 جنيها»،
# «منير السقا 73 جنيها للدواجن البيضاء».
POULTRY_PATTERNS = [
    ("كيلو الفراخ البيضاء",
     r'(?:الدواجن|الفراخ) البيضاء[^0-9]{0,30}من\s*(\d+)\s*إلى\s*(\d+)'),
    ("كيلو الفراخ البيضاء بالمزرعة",
     r'الفراخ[^.]{0,60}?بين\s*(\d+)\s*و\s*(\d+)\s*جنيه'),
    ("كيلو الفراخ الساسو", r'الساسو[^0-9]{0,30}(\d+)\s*جنيه'),
    # «الدواجن البلدى حول 110 و110 جنيهات» — و(?!ة) بيمنع «البلدية نحو
    # 360 مليون طائر» (رقم إنتاج مش سعر) اللي ظهر في مقال 31/12
    ("كيلو الفراخ البلدي",
     r'(?:الدواجن|الفراخ) البلد[يى](?!ة)[^0-9]{0,20}(\d+)\s*(?:و\s*\d+\s*)?جنيه'),
    ("كرتونة البيض الأبيض", r'البيض الأبيض[^0-9]{0,40}(\d+)'),
    ("كرتونة البيض الأحمر", r'البيض الأحمر[^0-9]{0,40}(\d+)'),
    ("كيلو الأمهات البيضاء", r'الأمهات البيضاء[^0-9]{0,20}(\d+)\s*جنيه'),
    ("كيلو البيضاء بورصة محمد عادل",
     r'بورصة الدواجن\s*[«"]?محمد عادل[»"]?\s*(\d+)\s*جنيه'),
    ("كيلو البيضاء بورصة منير السقا",
     r'منير السقا\s*(\d+)\s*جنيه'),
]


def poultry_prices():
    """أسعار الدواجن والبيض من المال نيوز (بورصة الدواجن). الاستعلامين
    بيتجمعوا والأحدث الأول، وأول مقال يطلع قسم كامل (≥3) يكفي؛ لو ولا
    مقال كمّل يرجع اللي طلع من أحدث مقال (النشر بيتمنع فوق)."""
    links, seen_urls = [], set()
    for query in ("أسعار الدواجن اليوم بورصة الدواجن المال",
                  "أسعار الفراخ في بورصة الدواجن اليوم"):
        try:
            found = _news_links(query, "almalnews.com")
        except Exception as e:
            print(f"poultry search failed: {e}", flush=True)
            found = []
        for item in found:
            if item[1] not in seen_urls:
                seen_urls.add(item[1]); links.append(item)
    links.sort(key=lambda x: _pub_ts(x[2]), reverse=True)
    print(f"poultry prices: links={len(links)}", flush=True)
    newest_items = []
    for i, (_t, url, _d) in enumerate(links[:5]):
        try:
            text = _article_text(url)
        except Exception as e:
            print(f"poultry article failed: {e}", flush=True)
            continue
        out, seen_names = [], set()
        for name, pat in POULTRY_PATTERNS:
            m = re.search(pat, text)
            if m and name not in seen_names:
                nums = [int(g) for g in m.groups() if g]
                if not all(20 <= n <= 500 for n in nums):
                    continue      # رقم بره نطاق أسعار الدواجن/البيض
                seen_names.add(name)
                val = (f"{m.group(1)}-{m.group(2)}"
                       if m.lastindex and m.lastindex > 1 else m.group(1))
                out.append((name, val))
        print(f"poultry prices: items={len(out)} {_d}", flush=True)
        if i == 0:
            newest_items = out
        if len(out) >= MIN_POULTRY_ITEMS:
            return out
    return newest_items


def collect_prices(state, now=None):
    """يجمّع قسمي الأسعار مع حفظ اللي اكتمل في حالة اليوم، فالمحاولة
    الجاية بتجيب الناقص بس ومش بتعيد اللي نجح. يرجع
    (دواجن, سلع, كامل؟, وصف الناقص)."""
    now = now or datetime.now(CAIRO)
    today = now.strftime("%Y-%m-%d")
    cache = state.get("prices_cache") or {}
    if cache.get("day") != today:
        cache = {"day": today, "poultry": [], "basic": []}
    pol = [tuple(x) for x in cache.get("poultry", [])]
    bas = [tuple(x) for x in cache.get("basic", [])]
    if len(pol) < MIN_POULTRY_ITEMS:
        try:
            got = poultry_prices()
        except Exception as e:
            print("poultry prices failed:", e, flush=True)
            got = []
        if len(got) > len(pol):
            pol = got
    if len(bas) < MIN_BASIC_ITEMS:
        try:
            got = basic_prices()
        except Exception as e:
            print("basic prices failed:", e, flush=True)
            got = []
        if len(got) > len(bas):
            bas = got
    cache["poultry"] = [list(x) for x in pol]
    cache["basic"] = [list(x) for x in bas]
    state["prices_cache"] = cache
    missing = []
    if len(pol) < MIN_POULTRY_ITEMS:
        missing.append(f"الدواجن والبيض {len(pol)} صنف بس "
                       f"(المطلوب {MIN_POULTRY_ITEMS} على الأقل)")
    if len(bas) < MIN_BASIC_ITEMS:
        missing.append(f"السلع الأساسية {len(bas)} صنف بس "
                       f"(المطلوب {MIN_BASIC_ITEMS} على الأقل)")
    save_state(state)
    return pol, bas, not missing, "، ".join(missing)


def build_prices_text(pol, bas, now=None):
    cairo = now or datetime.now(CAIRO)
    days = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
    lines = [f"📊 بورصة الأسعار — {days[cairo.weekday()]} {cairo.day}/{cairo.month}/{cairo.year}", "",
             "🍗 الدواجن والبيض:"]
    lines += [f"• {n}: {p} جنيه" for n, p in pol]
    lines += ["", "🍚 السلع الأساسية:"]
    lines += [f"• {n}: {p} جنيه" for n, p in bas]
    lines += ["", "المصدر: بوابة أسعار السلع (مركز معلومات مجلس الوزراء) وبورصة الدواجن",
              "الأسعار متوسطات استرشادية وبتختلف من منطقة لمنطقة",
              "", "📊 بورصة أسعار وعروض مصر — اشترك عشان يوصلك سعر كل يوم"]
    return "\n".join(lines)[:TEXT_LIMIT]


def prices_post(state=None, now=None):
    """نص بوست الأسعار لو القسمين كاملين، أو None لو ناقص أي قسم.
    مفيش نشر جزئي أبداً."""
    state = state if state is not None else {}
    pol, bas, complete, _missing = collect_prices(state, now)
    if not complete:
        return None
    return build_prices_text(pol, bas, now)


def send_prices_draft(state, force=False, now=None):
    """يبعت بوست أسعار اليوم بس لو كامل. المحاولة التلقائية كل ربع ساعة
    بالكتير ومن 9 لـ20:00؛ force=True لأمر /prices اليدوي (بيعدّي التوقيت
    بس مش بيعدّي الاكتمال أبداً). يرجع True لو اتبعت فعلاً."""
    now = now or datetime.now(CAIRO)
    if force and state.get("prices_day") == now.strftime("%Y-%m-%d"):
        _notify_owner(state, "بوست أسعار النهاردة نزل خلاص ✅ مش هنشره تاني")
        return False
    if not force and time.time() - state.get("prices_last_attempt", 0) \
            < PRICES_RETRY_SEC:
        return False
    state["prices_last_attempt"] = time.time()
    save_state(state)
    pol, bas, complete, missing = collect_prices(state, now)
    if not complete:
        state["prices_last_status"] = missing
        save_state(state)
        print(f"prices incomplete, not publishing: {missing}", flush=True)
        if force:
            _notify_owner(
                state,
                f"بوست الأسعار لسه ناقص وما نشرتش حاجة ❌\nالناقص: {missing}\n"
                f"هحاول لوحدي كل ربع ساعة لحد الساعة {PRICES_CUTOFF_H}:00، "
                "وأول ما يكتمل هينزل.")
        return False
    text = build_prices_text(pol, bas, now)
    try:
        if state.get("auto", True):
            api("sendMessage", chat_id=CHANNEL, text=text,
                reply_markup=_buttons_markup())
            _notify_owner(state, "نزل لوحده ✅ بوست الأسعار (كامل: دواجن وسلع)")
        else:
            key = "prices-" + now.strftime("%Y%m%d%H%M")
            state["pending"][key] = {"text_only": True, "text": text,
                                     "market": ""}
            save_state(state)
            kb = {"inline_keyboard": [[
                {"text": "✅ انشر في القناة", "callback_data": "pub:" + key},
                {"text": "❌ ارفض", "callback_data": "rej:" + key}]]}
            api("sendMessage", chat_id=state["owner"], text=text,
                reply_markup=json.dumps(kb))
    except Exception as e:
        print("prices publish failed:", e, flush=True)
        return False
    state["prices_day"] = now.strftime("%Y-%m-%d")
    save_state(state)
    return True


def prices_tick(state, now=None):
    """دورة أسعار اليوم: من 9 صباحاً محاولة كل ربع ساعة لحد الاكتمال
    والنشر، وبعد 20:00 ممنوع النشر ويتبلّغ عصام مرة واحدة بالسبب."""
    if not state.get("owner"):
        return False
    now = now or datetime.now(CAIRO)
    today = now.strftime("%Y-%m-%d")
    if state.get("prices_day") == today or now.hour < PRICES_START_H:
        return False
    if now.hour >= PRICES_CUTOFF_H:
        if state.get("prices_notified_day") != today:
            state["prices_notified_day"] = today
            save_state(state)
            reason = state.get("prices_last_status") or \
                "المصادر ما جابتش بيانات كاملة"
            _notify_owner(
                state,
                f"بوست أسعار النهاردة ما نزلش ❌\n"
                f"حاولت من الساعة {PRICES_START_H} الصبح لحد "
                f"{PRICES_CUTOFF_H}:00 والبيانات ما اكتملتش: {reason}.\n"
                "ما نشرتوش ناقص، وهحاول بكرة من 9 الصبح.")
            print(f"prices cutoff {today}: {reason}", flush=True)
        return False
    return send_prices_draft(state, now=now)


if __name__ == "__main__":
    main()
