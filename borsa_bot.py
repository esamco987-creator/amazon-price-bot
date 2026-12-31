#!/usr/bin/env python3
# بوت قناة «بورصة أسعار وعروض مصر» @BorsaMasrOffers
# يفحص مجلات عروض الماركتات الجديدة كل ساعة ويحطها في طابور، وينشر
# بوست واحد كل 50 دقيقة (حد أقصى 2/ساعة، 09:30-22:30) بالأقوى أولاً،
# وما ينشرش عرض لسه ما بدأش. في الوضع اليدوي يبعت لعصام بزرين (انشر / ارفض).
# التوكن من متغير البيئة BORSA_BOT_TOKEN (في ~/env.sh) — مش مكتوب هنا أبداً.
# نسخة 2026-12-31: إصلاح 400 تليجرام (وصف الخطأ في اللوج + بديل نصي لو
# الصورة فشلت + كابشن ≤1024)، العرض اللي يفشل 3 مرات يتشال ويتبلغ عصام،
# وأسعار السلع من مصادر بديلة (مصراوي/البلد قبل مباشر) ومحاولة مرة/ساعة.
import os, json, time, urllib.request, urllib.parse, urllib.error, re, html
from datetime import datetime, timezone, timedelta, date

VERSION = "2026-12-31"
CAIRO = timezone(timedelta(hours=2))
POST_GAP_MIN = 50
MAX_PER_HOUR = 2
WINDOW_START_H = 9.5
WINDOW_END_H = 22.5
MAX_ATTEMPTS = 3          # العرض اللي يفشل كده يتشال من الطابور
FAIL_COOLDOWN_SEC = 600   # بعد أي فشل نشر، استنى 10 دقايق قبل المحاولة الجاية
PRICES_RETRY_SEC = 3600   # فشل الأسعار يتحاول مرة كل ساعة بالكتير
CAPTION_LIMIT = 1024      # حد كابشن الصورة في تليجرام
TEXT_LIMIT = 4096         # حد الرسالة النصية في تليجرام
BIG_MARKETS = ["كارفور", "هايبر وان", "فتح الله", "رنين", "بيم", "كازيون",
               "أولاد رجب", "المحلاوي", "سبينس", "لولو", "مترو"]

TOKEN = os.environ.get("BORSA_BOT_TOKEN", "")
CHANNEL = "@BorsaMasrOffers"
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


def post_text(c, limit=TEXT_LIMIT):
    """نص البوست مقصوص على الحد المطلوب (1024 للكابشن، 4096 للنص).
    القص من العنوان/اسم الماركت بس، واللينك والتذييل يفضلوا كاملين."""
    footer = ["", "شوف المجلة كاملة بالأسعار 👇", c.get("link", ""),
              "", "📊 بورصة أسعار وعروض مصر — اشترك عشان يوصلك جديد العروض أول بأول"]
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


def _send_card(chat_id, c, reply_markup=None):
    """يبعت كارت العرض صورة+كابشن، ولو تليجرام رفض الصورة (لينك صورة
    ميت/نوع غلط/حجم) يبعت نفس المحتوى نص بس بدل ما البوست يضيع."""
    if c.get("text_only"):
        params = {"chat_id": chat_id, "text": c["text"][:TEXT_LIMIT]}
        if reply_markup:
            params["reply_markup"] = reply_markup
        return api("sendMessage", **params)
    try:
        params = {"chat_id": chat_id, "photo": c["cover"],
                  "caption": post_text(c, CAPTION_LIMIT)}
        if reply_markup:
            params["reply_markup"] = reply_markup
        return api("sendPhoto", **params)
    except TelegramError as e:
        print(f"photo failed ({e}), falling back to text: {c.get('link','')}",
              flush=True)
        params = {"chat_id": chat_id, "text": post_text(c, TEXT_LIMIT)}
        if reply_markup:
            params["reply_markup"] = reply_markup
        return api("sendMessage", **params)


def send_draft(owner, c):
    kb = {"inline_keyboard": [[
        {"text": "✅ انشر في القناة", "callback_data": "pub:" + c["link"][-60:]},
        {"text": "❌ ارفض", "callback_data": "rej:" + c["link"][-60:]}]]}
    _send_card(owner, c, reply_markup=json.dumps(kb))


def publish_card(state, c):
    _send_card(CHANNEL, c)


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
            cairo = datetime.now(CAIRO)
            today = cairo.strftime("%Y-%m-%d")
            if (state.get("owner") and cairo.hour >= 9
                    and state.get("prices_day") != today
                    and time.time() - state.get("prices_last_attempt", 0)
                    >= PRICES_RETRY_SEC):
                if send_prices_draft(state):
                    state["prices_day"] = today
                    save_state(state)
        except Exception as e:
            print("prices error:", e, flush=True)


# ===== بورصة الأسعار: بوست أسعار السلع اليومي =====
# ملحوظة 2026-12-31: موقع مباشر بقى يرد 403 على جلب المقال، وكان فشله
# بيوقع بوست الأسعار كله وبيتكرر كل دورة. دلوقتي: مصادر بديلة بنفس
# بيانات بوابة أسعار السلع (مصراوي/البلد)، وكل قسم لوحده، والمحاولة
# مرة كل ساعة بالكتير.
import urllib.parse as _up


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
    """أسعار السلع الأساسية من أول مصدر شغال. فشل مصدر ما يوقعش الباقي."""
    for query, domain in BASIC_SOURCES:
        try:
            links = _news_links(query, domain)
        except Exception as e:
            print(f"basic prices search failed ({domain}): {e}", flush=True)
            continue
        for _t, url, _d in links[:3]:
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
            if len(items) >= 3:
                return items
    return []


def poultry_prices():
    """أسعار الدواجن والبيض من المال نيوز (بورصة الدواجن)."""
    links = []
    for query in ("أسعار الدواجن اليوم بورصة الدواجن المال",
                  "أسعار الفراخ في بورصة الدواجن اليوم"):
        try:
            links = _news_links(query, "almalnews.com")
        except Exception as e:
            print(f"poultry search failed: {e}", flush=True)
            links = []
        if links:
            break
    best = []
    for _t, url, _d in links[:4]:
        try:
            text = _article_text(url)
        except Exception:
            continue
        pats = [
            ("كيلو الفراخ البيضاء بالمزرعة", r'الفراخ[^.]{0,60}?بين\s*(\d+)\s*و\s*(\d+)\s*جنيه'),
            ("كرتونة البيض الأبيض", r'البيض الأبيض[^0-9]{0,40}(\d+)'),
            ("كرتونة البيض الأحمر", r'البيض الأحمر[^0-9]{0,40}(\d+)'),
            ("كيلو الفراخ البلدي", r'الفراخ البلدي[^0-9]{0,50}(\d+)\s*جنيه'),
            ("كيلو الفراخ الساسو", r'الساسو[^0-9]{0,50}(\d+)\s*جنيه'),
        ]
        out = []
        for name, pat in pats:
            m = re.search(pat, text)
            if m:
                val = f"{m.group(1)}-{m.group(2)}" if m.lastindex and m.lastindex > 1 else m.group(1)
                out.append((name, val))
        if len(out) > len(best):
            best = out
    return best


def prices_post():
    """بوست الأسعار، أو None لو مفيش ولا قسم جاب بيانات.
    فشل قسم (دواجن/سلع) ما يوقعش القسم التاني."""
    cairo = datetime.now(CAIRO)
    days = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
    lines = [f"📊 بورصة الأسعار — {days[cairo.weekday()]} {cairo.day}/{cairo.month}/{cairo.year}", ""]
    got = False
    try:
        pol = poultry_prices()
    except Exception as e:
        print("poultry prices failed:", e, flush=True)
        pol = []
    if pol:
        got = True
        lines.append("🍗 الدواجن والبيض:")
        lines += [f"• {n}: {p} جنيه" for n, p in pol]
        lines.append("")
    try:
        bas = basic_prices()
    except Exception as e:
        print("basic prices failed:", e, flush=True)
        bas = []
    if bas:
        got = True
        lines.append("🍚 السلع الأساسية:")
        lines += [f"• {n}: {p} جنيه" for n, p in bas]
        lines.append("")
    if not got:
        return None
    lines += ["المصدر: بوابة أسعار السلع (مركز معلومات مجلس الوزراء) وبورصة الدواجن",
              "الأسعار متوسطات استرشادية وبتختلف من منطقة لمنطقة",
              "", "📊 بورصة أسعار وعروض مصر — اشترك عشان يوصلك سعر كل يوم"]
    return "\n".join(lines)[:TEXT_LIMIT]


def send_prices_draft(state, force=False):
    """يبعت بوست أسعار اليوم. المحاولة التلقائية مرة كل ساعة بالكتير
    (force=True لأمر /prices اليدوي). يرجع True لو اتبعت فعلاً."""
    now = time.time()
    if not force and now - state.get("prices_last_attempt", 0) < PRICES_RETRY_SEC:
        return False
    state["prices_last_attempt"] = now
    save_state(state)
    try:
        text = prices_post()
    except Exception as e:
        print("prices failed:", e, flush=True)
        return False
    if not text:
        print("prices failed: no data from any source, retry in 1h", flush=True)
        return False
    try:
        if state.get("auto", True):
            api("sendMessage", chat_id=CHANNEL, text=text)
            _notify_owner(state, "نزل لوحده ✅ بوست الأسعار")
            return True
        key = "prices-" + datetime.now(CAIRO).strftime("%Y%m%d%H%M")
        state["pending"][key] = {"text_only": True, "text": text, "market": ""}
        save_state(state)
        kb = {"inline_keyboard": [[
            {"text": "✅ انشر في القناة", "callback_data": "pub:" + key},
            {"text": "❌ ارفض", "callback_data": "rej:" + key}]]}
        api("sendMessage", chat_id=state["owner"], text=text,
            reply_markup=json.dumps(kb))
        return True
    except Exception as e:
        print("prices publish failed:", e, flush=True)
        return False


if __name__ == "__main__":
    main()
