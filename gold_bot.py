#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""بوت أسعار الذهب والفضة والعملات - قناة @GoldDollaregypt
المصدر: Daleelak (https://getdaleelak.com/api/v1/feed.json) - بدون مفتاح.

الإعدادات في ~/env.sh (مش جوه الملف، عشان التوكن ما يتنشرش على GitHub):
  export GOLD_BOT_TOKEN=...        (إجباري)
  export GOLD_CHANNEL=@GoldDollaregypt
  export GOLD_SLOTS=9,13,18,22     ساعات الملخصات اليومية (بتوقيت الموبايل)
  export GOLD_CHECK_MIN=15         كل كام دقيقة يفحص حركة السعر
  export GOLD_ALERT_GOLD=50        تنبيه لو عيار 21 اتحرك كده جنيه
  export GOLD_ALERT_USD=0.25       تنبيه لو الدولار اتحرك كده جنيه
  export GOLD_REQUIRE_SUB=1        (0 يلغي شرط الاشتراك في القناة)
  export GOLD_PROMO=1              (0 يشيل سطر قناة العروض من الملخصات)

أوامر للتجربة:
  python gold_bot.py --test      يطبع الرسالة من غير ما يبعت
  python gold_bot.py --assets    يطبع كل الأصول المتاحة في الفيد
"""
import os
import sys
import json
import time
import threading
import sqlite3
import traceback
from datetime import datetime

import requests

VERSION = "v8-raw"
TOKEN = os.environ.get("GOLD_BOT_TOKEN", "")
CHANNEL = os.environ.get("GOLD_CHANNEL", "@GoldDollaregypt")
SLOTS = sorted({int(x) for x in os.environ.get("GOLD_SLOTS", "9,13,18,22").replace(" ", "").split(",") if x.isdigit()})
CHECK_MIN = float(os.environ.get("GOLD_CHECK_MIN", "15"))
ALERT_GOLD = float(os.environ.get("GOLD_ALERT_GOLD", "50"))
ALERT_USD = float(os.environ.get("GOLD_ALERT_USD", "0.25"))
PROMO = os.environ.get("GOLD_PROMO", "1") != "0"
REQUIRE_SUB = os.environ.get("GOLD_REQUIRE_SUB", "1") != "0"
try:
    OWNER_ID = int(os.environ.get("OWNER_ID", "0") or 0)
except ValueError:
    OWNER_ID = 0
PROMO_LINK = "https://t.me/PromoCodeOnlain"

BASE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE, "gold_dollar_state.json")
FEED_URL = "https://getdaleelak.com/api/v1/feed.json"
HEADERS = {"User-Agent": "Mozilla/5.0 (GoldDollarBot/1.0)"}
API = f"https://api.telegram.org/bot{TOKEN}"
_lock = threading.Lock()
_cache = {"ts": 0, "data": None}

GOLD = [("GOLD24K-EGP", "عيار 24"), ("GOLD21K-EGP", "عيار 21"),
        ("GOLD18K-EGP", "عيار 18"), ("GOLDPOUND-EGP", "الجنيه الذهب")]
CURRENCIES = [("USD-EGP", "الدولار", "💵", ("usd", "dollar", "دولار")),
              ("EUR-EGP", "اليورو", "💶", ("eur", "euro", "يورو")),
              ("SAR-EGP", "الريال السعودي", "🇸🇦", ("sar", "riyal", "ريال")),
              ("AED-EGP", "الدرهم الإماراتي", "🇦🇪", ("aed", "dirham", "درهم")),
              ("GBP-EGP", "الجنيه الإسترليني", "💷", ("gbp", "pound", "استرليني")),
              ("KWD-EGP", "الدينار الكويتي", "🇰🇼", ("kwd", "dinar", "دينار"))]
SILVER = [("SILVER999-EGP", "فضة عيار 999"), ("SILVER925-EGP", "فضة عيار 925"),
          ("SILVER800-EGP", "فضة عيار 800"), ("SILVERPOUND-EGP", "جنيه الفضة")]
EXTRA = [("QAR-EGP", "الريال القطري", ("qar", "قطري")), ("OMR-EGP", "الريال العماني", ("omr", "عماني")),
         ("BHD-EGP", "الدينار البحريني", ("bhd", "بحريني")), ("JOD-EGP", "الدينار الأردني", ("jod", "اردني", "أردني")),
         ("CAD-EGP", "الدولار الكندي", ("cad", "كندي")), ("AUD-EGP", "الدولار الأسترالي", ("aud", "استرالي")),
         ("CNY-EGP", "اليوان الصيني", ("cny", "yuan", "يوان"))]
DAYS = ["الإثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر",
          "أكتوبر", "نوفمبر", "ديسمبر"]


# ---------------------------------------------------------------- البيانات
def fetch_feed():
    """الأصول من Daleelak (بنحتفظ بالنتيجة دقيقة عشان ما نكررش الطلب)."""
    if _cache["data"] and time.time() - _cache["ts"] < 60:
        return _cache["data"]
    r = requests.get(FEED_URL, headers=HEADERS, timeout=20)
    r.raise_for_status()
    assets = {a["id"]: a for a in r.json().get("assets", []) if a.get("id")}
    _cache.update(ts=time.time(), data=assets)
    return assets


def best(asset, side):
    d = ((asset or {}).get("directions") or {}).get(side) or {}
    b = d.get("best") or {}
    return b.get("value"), (b.get("sellerAr") or b.get("seller") or "")


def get_prices():
    assets = fetch_feed()
    out = {}
    for aid, label in GOLD:
        a = assets.get(aid)
        if a:
            out[aid] = {"label": label, "buy": best(a, "buy")[0], "sell": best(a, "sell")[0]}
    for aid, label, emoji, _ in CURRENCIES:
        a = assets.get(aid)
        if a:
            bv, bb = best(a, "buy")
            sv, sb = best(a, "sell")
            out[aid] = {"label": label, "emoji": emoji, "buy": bv, "buy_by": bb, "sell": sv, "sell_by": sb}
    for aid, label in SILVER:
        a = assets.get(aid)
        if a:
            out[aid] = {"label": label, "buy": best(a, "buy")[0], "sell": best(a, "sell")[0], "silver": True}
    for aid, label, _ in EXTRA:
        a = assets.get(aid)
        if a:
            out[aid] = {"label": label, "buy": best(a, "buy")[0], "sell": best(a, "sell")[0], "extra": True}
    return out


def silver_label(aid):
    digits = "".join(c for c in aid if c.isdigit())
    return f"فضة عيار {digits}" if digits else "الفضة"


def fmt(n):
    if n is None:
        return "—"
    try:
        return f"{float(n):,.2f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(n)


def now_ar():
    n = datetime.now()
    return f"{DAYS[n.weekday()]} {n.day} {MONTHS[n.month - 1]} {n.year}"


def gold_lines(p):
    rows = []
    for aid, _ in GOLD:
        x = p.get(aid)
        if not x or x["buy"] is None:
            continue
        s = f"{x['label']} ← {fmt(x['buy'])} جنيه"
        if x.get("sell") is not None and aid != "GOLD24K-EGP":
            s += f" (شراء) / {fmt(x['sell'])} (بيع)"
        rows.append(s)
    return rows


def silver_lines(p):
    return [f"{x['label']}: {fmt(x['buy'])} جنيه" + (f" (شراء) / {fmt(x['sell'])} (بيع)" if x.get("sell") is not None else "")
            for x in p.values() if x.get("silver") and x["buy"] is not None]


def currency_lines(p, ids=None):
    rows = []
    for aid, _, _, _ in CURRENCIES:
        if ids and aid not in ids:
            continue
        x = p.get(aid)
        if not x or x["buy"] is None:
            continue
        rows.append(f"{x['emoji']} {x['label']} ← شراء {fmt(x['buy'])} / بيع {fmt(x['sell'])} جنيه")
    return rows


def _v(p, aid, side="buy"):
    return (p.get(aid) or {}).get(side)


def build_message(p, title="📅 أسعار النهاردة"):
    rows = [f"{title} - {now_ar()}", ""]
    g = gold_lines(p)
    if g:
        rows += ["🥇 الذهب (بدون مصنعية):"] + g
    b21, s21 = _v(p, "GOLD21K-EGP"), _v(p, "GOLD21K-EGP", "sell")
    if b21 is not None and s21 is not None:
        rows += ["", f"🔹 فرق البيع والشراء لعيار 21 ← {fmt(abs(float(b21) - float(s21)))} جنيه"]
    sv = []
    if _v(p, "SILVER999-EGP") is not None:
        sv.append(f"🥈 فضة ← {fmt(_v(p, 'SILVER999-EGP'))} جنيه")
    if _v(p, "SILVERPOUND-EGP") is not None:
        sv.append(f"🥈 جنيه الفضة ← {fmt(_v(p, 'SILVERPOUND-EGP'))} جنيه")
    if sv:
        rows += [""] + sv
    c = currency_lines(p, {"USD-EGP", "EUR-EGP", "SAR-EGP"})
    if c:
        rows += ["", "💱 العملات:"] + c
    rows += ["", "ℹ️ الأسعار بتتغير خلال اليوم وبتختلف من تاجر للتاني. المصدر: Daleelak"]
    if PROMO:
        rows += ["", f"🔥 عروض أمازون كل يوم: {PROMO_LINK}"]
    return "\n".join(rows)


# ---------------------------------------------------------------- تليجرام
_me = {}


def bot_username():
    if not _me.get("u"):
        try:
            r = requests.get(f"{API}/getMe", timeout=15)
            _me["u"] = r.json()["result"]["username"]
        except Exception:
            _me["u"] = os.environ.get("GOLD_BOT_USERNAME", "GoldDollarEgy_bot")
    return _me["u"]


def channel_kb():
    """أزرار تحت كل بوست في القناة: البوت + قناة العروض."""
    rows = [[{"text": "🤖 اسأل البوت (سعر دلوقتي وحاسبة)", "url": f"https://t.me/{bot_username()}"}]]
    if PROMO:
        rows.append([{"text": "🔥 قناة عروض وخصومات أمازون", "url": PROMO_LINK}])
    return {"inline_keyboard": rows}


def send(chat_id, text, markup=None):
    payload = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if markup:
        payload["reply_markup"] = markup
    elif str(chat_id) == str(CHANNEL):
        payload["reply_markup"] = channel_kb()
    r = requests.post(f"{API}/sendMessage", json=payload, timeout=20)
    r.raise_for_status()


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(s):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False)


# ---------------------------------------------------------------- النشر والتنبيهات
def snapshot(p):
    return {"gold21": (p.get("GOLD21K-EGP") or {}).get("buy"), "usd": (p.get("USD-EGP") or {}).get("sell")}


def post_slot(p, slot, title):
    with _lock:
        st = load_state()
        key = f"posted_{datetime.now().date().isoformat()}_{slot}"
        if st.get(key):
            return
        send(CHANNEL, build_message(p, title))
        st[key] = True
        st["last"] = snapshot(p)
        st["last_alert_check"] = time.time()
        save_state(st)
    print(f"[{datetime.now():%H:%M}] posted {slot}", flush=True)


def check_alert(p):
    with _lock:
        st = load_state()
        cur = snapshot(p)
        last = st.get("last")
        st["last_alert_check"] = time.time()
        if not last:
            st["last"] = cur
            save_state(st)
            return
        try:
            dg = float(cur["gold21"]) - float(last["gold21"])
            du = float(cur["usd"]) - float(last["usd"])
        except (TypeError, ValueError):
            save_state(st)
            return
        if abs(dg) >= ALERT_GOLD or abs(du) >= ALERT_USD:
            ag = "📈" if dg > 0 else "📉"
            au = "📈" if du > 0 else "📉"
            send(CHANNEL, "🚨 تنبيه حركة كبيرة\n\n"
                 f"{ag} عيار 21: {fmt(cur['gold21'])} جنيه ({dg:+,.0f} عن آخر سعر)\n"
                 f"{au} الدولار (بيع): {fmt(cur['usd'])} جنيه ({du:+.2f} عن آخر سعر)")
            st["last"] = cur
            print(f"[{datetime.now():%H:%M}] alert sent", flush=True)
        save_state(st)


def slot_title(h):
    if h < 12:
        return "☀️ أسعار الصبح"
    if h < 17:
        return "🕐 أسعار الظهر"
    if h < 21:
        return "🌙 أسعار المساء"
    return "🌃 أسعار آخر اليوم"


def scheduler():
    while True:
        try:
            h = datetime.now().hour
            st = load_state()
            today = datetime.now().date().isoformat()
            due = None
            for slot in SLOTS:
                # الملخص بينزل في ساعته أو في الساعتين بعدها (لو الموبايل كان مقفول)، ومرة واحدة بس
                if slot <= h < slot + 2 and not st.get(f"posted_{today}_{slot}"):
                    due = (str(slot), slot_title(slot))
            if due:
                post_slot(get_prices(), *due)
            elif time.time() - st.get("last_alert_check", 0) >= CHECK_MIN * 60:
                check_alert(get_prices())
        except Exception:
            traceback.print_exc()
        time.sleep(60)


# ---------------------------------------------------------------- المستخدمين والاشتراك والإحصائيات
DB = os.path.join(BASE, "bot_data.db")
_mem = {}
_warned = {"member": False}


def db():
    c = sqlite3.connect(DB, timeout=20)
    c.execute("""CREATE TABLE IF NOT EXISTS gold_users(uid INTEGER PRIMARY KEY, username TEXT, name TEXT,
                 first_ts INTEGER, last_ts INTEGER, n INTEGER DEFAULT 0)""")
    c.execute("CREATE TABLE IF NOT EXISTS gold_cmds(ts INTEGER, uid INTEGER, cmd TEXT)")
    return c


def record_user(user, cmd):
    uid = user.get("id")
    if not uid:
        return
    name = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x) or ""
    now = int(time.time())
    try:
        c = db()
        c.execute("""INSERT INTO gold_users(uid,username,name,first_ts,last_ts,n) VALUES(?,?,?,?,?,1)
                     ON CONFLICT(uid) DO UPDATE SET username=excluded.username, name=excluded.name,
                     last_ts=excluded.last_ts, n=n+1""", (uid, user.get("username") or "", name, now, now))
        c.execute("INSERT INTO gold_cmds VALUES(?,?,?)", (now, uid, cmd))
        c.commit()
        c.close()
    except Exception as e:
        print("record_user error:", e, flush=True)


def is_member(uid):
    """مشترك في القناة؟ لو البوت مش أدمن فيها (مايقدرش يتأكد) بنسمح بدل ما نوقّف البوت."""
    if not REQUIRE_SUB or uid == OWNER_ID:
        return True
    hit = _mem.get(uid)
    if hit and time.time() - hit < 600:
        return True
    try:
        r = requests.get(f"{API}/getChatMember", params={"chat_id": CHANNEL, "user_id": uid}, timeout=15).json()
        if not r.get("ok"):
            if not _warned["member"]:
                _warned["member"] = True
                print("membership check failed:", r.get("description"), "- خلي البوت أدمن في القناة", flush=True)
            return True
        res = r["result"]
        ok = res.get("status") in ("member", "administrator", "creator") or (
            res.get("status") == "restricted" and res.get("is_member", True))
        if ok:
            _mem[uid] = time.time()
        return ok
    except Exception:
        return True


def join_markup():
    return {"inline_keyboard": [[{"text": "📢 اشترك في القناة", "url": "https://t.me/" + CHANNEL.lstrip("@")}]]}


JOIN_MSG = ("🔒 البوت للمشتركين في القناة بس.\n"
            "اشترك في القناة من الزرار اللي تحت، وبعدها ابعت الأمر تاني 👇")


def stats_text():
    now = time.time()
    today0 = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    c = db()
    q = lambda sql, *a: c.execute(sql, a).fetchone()[0]
    total = q("SELECT COUNT(*) FROM gold_users")
    new_today = q("SELECT COUNT(*) FROM gold_users WHERE first_ts>=?", today0)
    new_week = q("SELECT COUNT(*) FROM gold_users WHERE first_ts>=?", now - 7 * 86400)
    active_week = q("SELECT COUNT(*) FROM gold_users WHERE last_ts>=?", now - 7 * 86400)
    cmds_today = q("SELECT COUNT(*) FROM gold_cmds WHERE ts>=?", today0)
    cmds_week = q("SELECT COUNT(*) FROM gold_cmds WHERE ts>=?", now - 7 * 86400)
    top = c.execute("SELECT cmd, COUNT(*) n FROM gold_cmds WHERE ts>=? GROUP BY cmd ORDER BY n DESC LIMIT 6",
                    (now - 7 * 86400,)).fetchall()
    last = c.execute("SELECT username,name,uid,first_ts FROM gold_users ORDER BY first_ts DESC LIMIT 8").fetchall()
    c.close()
    members = None
    try:
        r = requests.get(f"{API}/getChatMemberCount", params={"chat_id": CHANNEL}, timeout=15).json()
        if r.get("ok"):
            members = r["result"]
    except Exception:
        pass
    rows = ["📊 إحصائيات بوت الذهب", ""]
    if members is not None:
        rows.append(f"📢 مشتركين القناة: {members:,}")
    rows += [f"👥 مستخدمين البوت: {total:,}",
             f"   جداد النهارده: {new_today} | آخر 7 أيام: {new_week} | نشطين آخر 7 أيام: {active_week}",
             "", f"💬 أوامر اتبعتت: النهارده {cmds_today} | آخر 7 أيام {cmds_week}"]
    if top:
        rows += ["", "🔥 أكتر الأوامر استخداماً (آخر 7 أيام):"] + [f"{cmd} — {n} مرة" for cmd, n in top]
    if last:
        rows += ["", "🆕 آخر الداخلين:"]
        for un, name, uid, ts in last:
            who = (f"@{un}" if un else (name or str(uid)))
            rows.append(f"{who} — {datetime.fromtimestamp(ts):%d/%m %H:%M}")
    return "\n".join(rows)


# ---------------------------------------------------------------- أوامر المستخدمين
HELP = ("أهلاً بيك في بوت أسعار الذهب والعملات 🇪🇬\n\n"
        "/gold - الذهب\n/silver - الفضة\n/dollar - الدولار\n/rates - كل الأسعار\n/more - عملات تانية (قطري، أردني، كندي، يوان...)\n"
        "/calc 10 21 - سعر 10 جرام عيار 21 (أو 24 أو 18)\n"
        "/calc 100 usd - تحويل 100 دولار لجنيه (usd eur sar aed gbp kwd)\n\n"
        f"قناتنا: {CHANNEL}")


def answer(text):
    t = text.strip()
    cmd = t.split()[0].split("@")[0].lower() if t else ""
    if cmd in ("/start", "/help"):
        return HELP
    p = get_prices()
    if cmd == "/gold":
        return "🥇 الذهب دلوقتي:\n" + "\n".join(gold_lines(p) or ["مش متاح دلوقتي"])
    if cmd == "/silver":
        return "🥈 الفضة دلوقتي:\n" + "\n".join(silver_lines(p) or ["مش متاحة دلوقتي"])
    if cmd in ("/dollar", "/usd"):
        return "💵 الدولار دلوقتي:\n" + "\n".join(currency_lines(p, {"USD-EGP"}) or ["مش متاح دلوقتي"])
    if cmd in ("/rates", "/all"):
        return build_message(p, "📅 الأسعار دلوقتي")
    if cmd == "/calc":
        parts = t.split()
        try:
            amount = float(parts[1])
            what = parts[2].lower()
        except (IndexError, ValueError):
            return "اكتب كده:\n/calc 10 21\nأو\n/calc 100 usd"
        karat = {"24": "GOLD24K-EGP", "21": "GOLD21K-EGP", "18": "GOLD18K-EGP"}.get(what)
        if karat and p.get(karat):
            price = p[karat]["buy"]
            return (f"🧮 {amount:g} جرام عيار {what} = {amount * float(price):,.0f} جنيه\n"
                    f"(سعر الجرام {fmt(price)} جنيه، بدون مصنعية)")
        for aid, label, _, aliases in CURRENCIES:
            if what in aliases and p.get(aid):
                price = p[aid]["sell"]
                return (f"🧮 {amount:g} من ({label}) = {amount * float(price):,.0f} جنيه\n"
                        f"(بسعر البيع {fmt(price)} جنيه)")
        for aid, label, aliases in EXTRA:
            if what in aliases and p.get(aid):
                price = p[aid]["sell"]
                return (f"🧮 {amount:g} من ({label}) = {amount * float(price):,.0f} جنيه\n"
                        f"(بسعر البيع {fmt(price)} جنيه)")
        return "اكتب كده:\n/calc 10 21\nأو\n/calc 100 usd"
    if cmd == "/more":
        rows = [f"{x['label']}: شراء {fmt(x['buy'])} / بيع {fmt(x['sell'])} جنيه"
                for x in p.values() if x.get("extra") and x["buy"] is not None]
        return "🌍 عملات تانية:\n" + "\n".join(rows or ["مش متاحة دلوقتي"])
    return None


def poll_commands():
    offset = load_state().get("update_offset", 0)
    while True:
        try:
            r = requests.get(f"{API}/getUpdates", params={"offset": offset, "timeout": 25,
                                                          "allowed_updates": json.dumps(["message"])}, timeout=40)
            r.raise_for_status()
            for u in r.json().get("result", []):
                offset = max(offset, u["update_id"] + 1)
                msg = u.get("message") or {}
                text = (msg.get("text") or "").strip()
                chat = (msg.get("chat") or {}).get("id")
                user = msg.get("from") or {}
                if not text.startswith("/") or not chat:
                    continue
                try:
                    cmd = text.split()[0].split("@")[0].lower()
                    record_user(user, cmd)
                    uid = user.get("id")
                    if cmd == "/stats":
                        if OWNER_ID == 0:
                            send(chat, f"رقمك (ID): {uid}\nحطه في OWNER_ID في ملف env.sh وشغّل البوتات تاني.")
                        elif uid == OWNER_ID:
                            send(chat, stats_text())
                        continue
                    if not is_member(uid):
                        send(chat, JOIN_MSG, join_markup())
                        continue
                    reply = answer(text)
                    if reply:
                        send(chat, reply)
                except Exception:
                    traceback.print_exc()
                    try:
                        send(chat, "حصلت مشكلة مؤقتة في جلب الأسعار، جرّب كمان شوية.")
                    except Exception:
                        pass
            with _lock:
                st = load_state()
                st["update_offset"] = offset
                save_state(st)
        except Exception as e:
            print("getUpdates error:", type(e).__name__, flush=True)
            time.sleep(5)


def main():
    if not TOKEN:
        print("⚠️ ناقص GOLD_BOT_TOKEN في ~/env.sh")
        return
    print(f"gold bot on: channel={CHANNEL} slots={SLOTS} check={CHECK_MIN}min", flush=True)
    threading.Thread(target=scheduler, daemon=True).start()
    poll_commands()


if __name__ == "__main__":
    if "--assets" in sys.argv:
        for aid, a in fetch_feed().items():
            print(aid, "buy=", best(a, "buy")[0], "sell=", best(a, "sell")[0])
    elif "--raw" in sys.argv:
        # يطبع الشكل الخام للفيد عشان نعرف فيه إيه (مفاتيح الفيد + أصل واحد)
        i = sys.argv.index("--raw")
        aid = sys.argv[i + 1] if len(sys.argv) > i + 1 else "USD-EGP"
        raw = requests.get(FEED_URL, headers=HEADERS, timeout=20).json()
        print("TOP:", {k: (v if k != "assets" else f"[{len(v)} assets]") for k, v in raw.items()})
        a = next((x for x in raw.get("assets", []) if x.get("id") == aid), None)
        print(aid, "=>", json.dumps(a, ensure_ascii=False)[:2500])
    elif "--test" in sys.argv:
        print(build_message(get_prices()))
        print(f"\n--- OK ({VERSION}) ---")
    else:
        main()
