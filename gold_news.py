"""بوت أخبار قناة الذهب: بيراقب قنوات تانية وينشر الأخبار في قناة الذهب بصياغة مختلفة.

- بيقرأ القنوات من صفحاتها العامة على الويب (t.me/s/القناة) بالاتصال العادي، من غير Telethon ولا جلسة.
- بيختار الأخبار المتعلقة بالذهب والفضة والعملات والاقتصاد بس (GOLDNEWS_FILTER=off لإلغاء الفلترة).
- بيشيل اللينكات واليوزرات والإعلانات، ويعيد ترتيب الخبر بشكل جديد، وبيمنع تكرار نفس الخبر.
- بينشر خبر كل GOLDNEWS_GAP_MIN دقيقة (افتراضي 10)، وساعات الراحة افتراضي 2-7 الصبح بتوقيت القاهرة.
المطلوب في env.sh: GOLD_BOT_TOKEN (والبوت أدمن في قناة الذهب)
اختياري: GOLD_CHANNEL, GOLDNEWS_SOURCES, GOLDNEWS_GAP_MIN, GOLDNEWS_QUIET, GOLDNEWS_FILTER, GOLDNEWS_MAX_AGE_H
"""
import os, re, time, random, sqlite3, asyncio, logging, datetime, html, hashlib

import requests

try:
    from telethon import TelegramClient, events
except Exception:  # للاختبار بدون تليثون
    TelegramClient = events = None

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("telethon").setLevel(logging.WARNING)
log = logging.getLogger("gold_news")

VERSION = "news-v5-web"
BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "bot_data.db")
TOKEN = os.environ.get("GOLD_BOT_TOKEN", "")
CHANNEL = os.environ.get("GOLD_CHANNEL", "@GoldDollaregypt")
SOURCES = [s.strip().lstrip("@") for s in os.environ.get(
    "GOLDNEWS_SOURCES", "goldprice10000,goldnews10000,goldprices10").split(",") if s.strip()]
GAP = float(os.environ.get("GOLDNEWS_GAP_MIN", "10")) * 60
QUIET = os.environ.get("GOLDNEWS_QUIET", "2-7")
FILTER_ON = os.environ.get("GOLDNEWS_FILTER", "on").lower() not in ("off", "no", "0")
SKIP_PRICES = os.environ.get("GOLDNEWS_SKIP_PRICES", "on").lower() not in ("off", "no", "0")
MAX_AGE = float(os.environ.get("GOLDNEWS_MAX_AGE_H", "3")) * 3600

KEYWORDS = [
    "ذهب", "دهب", "الذهب", "فضة", "فضه", "الفضة", "سبائك", "سبيكة", "جنيه ذهب", "عيار", "أوقية", "اوقية", "جرام",
    "دولار", "الدولار", "يورو", "ريال", "درهم", "استرليني", "الاسترليني", "عملة", "عملات", "العملات", "سعر الصرف",
    "البنك المركزي", "المركزي", "الفائدة", "الفايدة", "فائدة", "فايدة", "التضخم", "تضخم", "الفيدرالي", "الاحتياطي",
    "البورصة", "الاقتصاد", "اقتصاد", "الجنيه", "نفط", "برنت", "الصرف", "الصاغة", "الصائغ", "مصنعية", "gold", "xau",
    "silver", "dollar", "usd", "fed",
]
PROMO_WORDS = ["اشترك", "اشتراك", "انضم", "قناتنا", "قناة", "تابعنا", "تابعونا", "للاشتراك", "إعلان", "اعلان",
               "للإعلان", "للاعلان", "جروب", "واتساب", "whatsapp", "instagram", "facebook", "تيليجرام", "تليجرام",
               "telegram", "رابط", "لينك", "شارك الخبر", "ترويج"]
ENGAGE_WORDS = ["لايك", "لايكات", "تفاعل", "ساهم", "مشاركتك", "شارك", "شيّر", "شير", "فعل الاشعارات", "فعّل", "ادعمنا",
                "اضغط", "حمل التطبيق", "حمّل", "سجل الان", "ريأكشن", "رياكشن", "like", "subscribe", "share"]
NEWS_VERBS = ["ارتفع", "صعد", "انخفض", "تراجع", "هبط", "استقر", "قرر", "اعلن", "أعلن", "يقرر", "يعلن", "تثبيت", "رفع",
              "خفض", "يرفع", "يخفض", "سجل", "بلغ", "توقعات", "يتوقع", "تحذير", "قفز", "ينتظر", "يترقب", "تقرير", "بيانات",
              "اجتماع", "قرار", "يصعد", "يهبط"]
URL_RE = re.compile(r"(https?://\S+|www\.\S+|t\.me/\S+|\b\S+\.(?:com|net|org|me|io)\b\S*)", re.I)
USER_RE = re.compile(r"@\w+")
PHONE_RE = re.compile(r"\+?\d[\d\s\-]{8,}\d")
EMOJI_PREFIX = re.compile(r"^[\s\W_]+", re.U)

SYN = [  # بدائل آمنة المعنى
    ["ارتفع", "صعد"], ["ارتفعت", "صعدت"], ["ارتفاع", "صعود"], ["يرتفع", "يصعد"],
    ["انخفض", "تراجع", "هبط"], ["انخفضت", "تراجعت", "هبطت"], ["انخفاض", "تراجع"], ["ينخفض", "يتراجع"],
    ["استقر", "ثبت"], ["استقرت", "ثبتت"], ["استقرار", "ثبات"],
]
HEADS = ["📰 خبر جديد", "🔔 تحديث", "📌 جديد في السوق", "💡 خبر اقتصادي", "📣 آخر الأخبار", "⚡ متابعة"]
HEADS_GOLD = ["🥇 أخبار الذهب", "🥇 جديد الذهب"]
HEADS_FX = ["💱 أخبار العملات", "💵 جديد الدولار"]
_last_head = [None]


def con():
    c = sqlite3.connect(DB)
    c.execute("""CREATE TABLE IF NOT EXISTS gold_news(
        id INTEGER PRIMARY KEY AUTOINCREMENT, src TEXT, msg_id INTEGER, h TEXT, tokens TEXT, text TEXT,
        created INTEGER, status TEXT DEFAULT 'pending', posted_ts INTEGER)""")
    return c


def quiet_now():
    if QUIET.lower() in ("", "off", "no", "0"):
        return False
    try:
        a, b = [int(x) for x in QUIET.split("-")]
    except Exception:
        return False
    h = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2)).hour
    return (a <= h < b) if a < b else (h >= a or h < b)


AR_NORM = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي", "ـ": ""})
AR_DIG = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def norm(t):
    return re.sub(r"\s+", " ", (t or "").translate(AR_NORM).translate(AR_DIG).lower()).strip()


def relevant(text):
    n = norm(text)
    return any(norm(k) in n for k in KEYWORDS)


def is_price_list(text):
    lines = [l for l in text.splitlines() if re.search(r"\d", l.translate(AR_DIG))]
    pricey = [l for l in lines if re.search(r"عيار|جنيه ذهب|سبيك|اونس|أونس|اوقيه|أوقية|شراء|بيع|سعر", norm(l) and l)]
    return len(pricey) >= 3


def clean_lines(text):
    out = []
    for line in (text or "").splitlines():
        l = URL_RE.sub("", line)
        l = USER_RE.sub("", l)
        l = PHONE_RE.sub("", l)
        l = re.sub(r"[ \t]+", " ", l).strip()
        if not l:
            out.append("")
            continue
        if any(w in l.lower() for w in PROMO_WORDS) and len(l) < 80:
            continue
        if not re.search(r"\w", l):
            continue
        out.append(l)
    txt = "\n".join(out)
    return re.sub(r"\n{3,}", "\n\n", txt).strip()


def swap_synonyms(text):
    for group in SYN:
        for w in group:
            if re.search(rf"(?<![\w]){re.escape(w)}(?![\w])", text):
                alt = random.choice([x for x in group if x != w] or group)
                text = re.sub(rf"(?<![\w]){re.escape(w)}(?![\w])", alt, text, count=1)
                break
    return text


def pick_head(text):
    n = norm(text)
    pool = HEADS
    if any(k in n for k in ("ذهب", "دهب", "عيار", "سبيك", "gold", "xau")):
        pool = HEADS_GOLD + HEADS
    elif any(k in n for k in ("دولار", "يورو", "ريال", "عملات", "الصرف", "dollar", "usd")):
        pool = HEADS_FX + HEADS
    pool = [p for p in pool if p != _last_head[0]] or pool
    _last_head[0] = random.choice(pool)
    return _last_head[0]


def rewrite(text):
    """بيعيد صياغة شكل الخبر: عنوان جديد + العنوان الأصلي بالبولد + باقي التفاصيل نقط + توقيع القناة."""
    body = clean_lines(text)
    if not body:
        return None
    body = swap_synonyms(body)
    lines = [EMOJI_PREFIX.sub("", l).strip() if l else "" for l in body.splitlines()]
    lines = [l for l in lines if l is not None]
    paras = [l for l in lines if l]
    if not paras or len(" ".join(paras)) < 25:
        return None
    title, rest = paras[0], paras[1:]
    out = [pick_head(text), "", f"<b>{html.escape(title)}</b>"]
    if rest:
        out.append("")
        if len(rest) >= 2:
            out += [f"▫️ {html.escape(l)}" for l in rest]
        else:
            out.append(html.escape(rest[0]))
    out += ["", f"📢 {CHANNEL}"]
    msg = "\n".join(out)
    return msg[:3500]


def tokens_of(text):
    return set(w for w in re.findall(r"\w+", norm(text)) if len(w) > 2)


def is_dup(db, text):
    h = hashlib.md5(re.sub(r"\s+", " ", re.sub(r"[^\w\s]", "", re.sub(r"\d+", "#", norm(text))))[:90].encode()).hexdigest()
    if db.execute("SELECT 1 FROM gold_news WHERE h=? AND created>?", (h, int(time.time()) - 86400)).fetchone():
        return True, h
    tk = tokens_of(text)
    if tk:
        for (t,) in db.execute("SELECT tokens FROM gold_news WHERE created>? ORDER BY id DESC LIMIT 60",
                               (int(time.time()) - 86400,)):
            o = set(t.split())
            if o and len(tk & o) / len(tk | o) >= 0.6:
                return True, h
    return False, h


PROMO = os.environ.get("GOLD_PROMO", "1") != "0"
PROMO_LINK = "https://t.me/PromoCodeOnlain"
_me = {}


def bot_username():
    if not _me.get("u"):
        try:
            r = requests.get(f"https://api.telegram.org/bot{TOKEN}/getMe", timeout=15)
            _me["u"] = r.json()["result"]["username"]
        except Exception:
            _me["u"] = os.environ.get("GOLD_BOT_USERNAME", "GoldDollarEgy_bot")
    return _me["u"]


def channel_kb():
    """نفس أزرار بوستات القناة: البوت + قناة العروض."""
    rows = [[{"text": "🤖 اسأل البوت (سعر دلوقتي وحاسبة)", "url": f"https://t.me/{bot_username()}"}]]
    if PROMO:
        rows.append([{"text": "🔥 قناة عروض وخصومات أمازون", "url": PROMO_LINK}])
    return {"inline_keyboard": rows}


def send(text):
    r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                      json={"chat_id": CHANNEL, "text": text, "parse_mode": "HTML",
                            "disable_web_page_preview": True, "reply_markup": channel_kb()}, timeout=30)
    return r.status_code == 200, (r.text[:200] if r.status_code != 200 else "")


async def worker(db):
    last = 0.0
    while True:
        await asyncio.sleep(30)
        try:
            db.execute("UPDATE gold_news SET status='expired' WHERE status='pending' AND created<?",
                       (int(time.time() - MAX_AGE),))
            db.commit()
            if quiet_now() or time.time() - last < GAP:
                continue
            row = db.execute("SELECT id,text FROM gold_news WHERE status='pending' ORDER BY id DESC LIMIT 1").fetchone()
            if not row:
                continue
            ok, err = await asyncio.to_thread(send, row[1])
            if ok:
                db.execute("UPDATE gold_news SET status='posted', posted_ts=? WHERE id=?", (int(time.time()), row[0]))
                last = time.time()
                log.info("posted news %s", row[0])
            else:
                db.execute("UPDATE gold_news SET status='failed' WHERE id=?", (row[0],))
                log.warning("post failed: %s", err)
            db.commit()
        except Exception as e:
            log.warning("worker error: %s", type(e).__name__)


def handle_text(db, src, msg_id, raw):
    """بيرجع سبب التجاهل أو None لو اتحط في الطابور."""
    if not raw or len(raw) < 25:
        return "قصير"
    n = norm(raw)
    if any(norm(w) in n for w in ENGAGE_WORDS):
        return "بوست ترويجي (لايك/شارك/تفاعل)"
    cleaned = clean_lines(raw)
    if len(cleaned) < 25:
        return "فاضي بعد التنضيف"
    if FILTER_ON and not relevant(cleaned):
        return "مش متعلق بالذهب والعملات"
    nc = norm(cleaned)
    if FILTER_ON and not (re.search(r"\d", nc) or any(norm(v) in nc for v in NEWS_VERBS)):
        return "مفيش خبر فعلي (مجرد كلام عام)"
    if SKIP_PRICES and is_price_list(raw):
        return "قايمة أسعار (البوت بينشر الأسعار بنفسه)"
    msg = rewrite(raw)
    if not msg:
        return "فاضي بعد التنضيف"
    dup, h = is_dup(db, raw)
    if dup:
        return "مكرر"
    db.execute("INSERT INTO gold_news(src,msg_id,h,tokens,text,created) VALUES(?,?,?,?,?,?)",
               (src, msg_id, h, " ".join(tokens_of(raw)), msg, int(time.time())))
    db.commit()
    return None


WEB_UA = {"User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"}
POLL_SEC = int(os.environ.get("GOLDNEWS_POLL_SEC", "60"))
POST_RE = re.compile(r'data-post="([^"/]+)/(\d+)"')
TEXT_RE = re.compile(r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', re.S)


def html_to_text(frag):
    t = re.sub(r"<a [^>]*>.*?</a>", "", frag, flags=re.S)  # نص اللينكات غالباً ترويج
    t = re.sub(r"<br\s*/?>", "\n", t)
    t = re.sub(r"<[^>]+>", "", t)
    return html.unescape(t).strip()


def parse_channel_page(page):
    """بيرجع [(msg_id, text)] من صفحة t.me/s/القناة (الأقدم الأول)."""
    out = []
    parts = page.split("tgme_widget_message_wrap")[1:]
    for part in parts:
        m = POST_RE.search(part)
        if not m:
            continue
        tm = TEXT_RE.search(part)
        out.append((int(m.group(2)), html_to_text(tm.group(1)) if tm else ""))
    out.sort(key=lambda x: x[0])
    return out


def fetch_channel(src):
    r = requests.get(f"https://t.me/s/{src}", headers=WEB_UA, timeout=30)
    r.raise_for_status()
    return parse_channel_page(r.text)


def get_last(db, src):
    row = db.execute("SELECT last_id FROM gold_news_seen WHERE src=?", (src,)).fetchone()
    return row[0] if row else None


def set_last(db, src, mid):
    db.execute("INSERT OR REPLACE INTO gold_news_seen(src,last_id) VALUES(?,?)", (src, mid))
    db.commit()


async def poller(db):
    first = True
    while True:
        for src in SOURCES:
            try:
                msgs = await asyncio.to_thread(fetch_channel, src)
            except Exception as e:
                log.warning("fetch %s failed: %s", src, type(e).__name__)
                continue
            if not msgs:
                continue
            last = get_last(db, src)
            top = msgs[-1][0]
            if last is None:  # أول تشغيل: نبدأ من آخر رسالة بدون ما نغرق القناة بأخبار قديمة
                set_last(db, src, top)
                log.info("%s: start from msg %s", src, top)
                continue
            for mid, txt in msgs:
                if mid <= last:
                    continue
                why = handle_text(db, src, mid, txt)
                log.info("%s msg %s: %s", src, mid, why or "queued")
            if top > last:
                set_last(db, src, top)
        await asyncio.sleep(POLL_SEC)


async def main():
    if not TOKEN:
        print("ناقص GOLD_BOT_TOKEN في ~/env.sh")
        return
    db = con()
    db.execute("CREATE TABLE IF NOT EXISTS gold_news_seen(src TEXT PRIMARY KEY, last_id INTEGER)")
    db.commit()
    log.info("gold news %s on: sources=%s gap=%smin quiet=%s filter=%s poll=%ss",
             VERSION, SOURCES, GAP / 60, QUIET, FILTER_ON, POLL_SEC)
    await asyncio.gather(worker(db), poller(db))


if __name__ == "__main__":
    if "--test" in os.sys.argv:
        print("OK", VERSION)
        raise SystemExit
    while True:
        try:
            asyncio.run(main())
        except KeyboardInterrupt:
            break
        except Exception as e:
            log.warning("gold news stopped (%s). restart in 30s", type(e).__name__)
            time.sleep(30)
