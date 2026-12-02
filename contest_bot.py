import os
import re
import json
import html
import time
import random
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
for _n in ("httpx", "httpcore", "telegram", "apscheduler", "urllib3"):
    logging.getLogger(_n).setLevel(logging.WARNING)
log = logging.getLogger("contest_bot")

try:
    from zoneinfo import ZoneInfo

    TZ = ZoneInfo("Africa/Cairo")
except Exception:
    TZ = timezone(timedelta(hours=2))

TOKEN = os.environ.get("CONTEST_BOT_TOKEN", "")
try:
    OWNER_ID = int(os.environ.get("OWNER_ID", "0"))
except ValueError:
    OWNER_ID = 0

CHANNEL = "@PromoCodeOnlain"
CHANNEL_LINK = "https://t.me/PromoCodeOnlain"
MAX_BONUS = int(os.environ.get("CONTEST_MAX_BONUS", "20"))  # أقصى عدد دعوات بيزوّد التذاكر في مسابقة الجوايز
MIN_REFS = 20  # أقل عدد أصحاب لازم الشخص يدعيهم ويشتركوا عشان يتأهل للسحب
BASE = os.path.dirname(os.path.abspath(__file__))
DB_FILE = os.path.join(BASE, "contests.json")

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


# ---------------------------------------------------------------- storage
def load_db():
    try:
        with open(DB_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}
    if not isinstance(d, dict):
        d = {}
    d.setdefault("next", 1)
    d.setdefault("contests", {})
    return d


DB = load_db()


def save_db():
    tmp = DB_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(DB, f, ensure_ascii=False)
        os.replace(tmp, DB_FILE)
    except Exception as e:
        log.warning("save_db failed: %s", type(e).__name__)


# ---------------------------------------------------------------- helpers
def fmt_time(ts):
    dt = datetime.fromtimestamp(ts, TZ)
    h = dt.hour
    suffix = "ص" if h < 12 else "م"
    return f"{dt:%d/%m/%Y} الساعة {h % 12 or 12}:{dt:%M} {suffix}"


def status_text(c, uid):
    e = c["entries"].get(str(uid))
    if not e:
        return ""
    need = c.get("min_refs", MIN_REFS)
    r = len(e["refs"])
    total = sum(len(x["refs"]) for x in c["entries"].values() if len(x["refs"]) >= need)
    lines = [f"👥 عدد اللي دعيتهم: {r} من {need} مطلوبين"]
    if r >= need and total:
        lines.append("✅ إنت مؤهل للسحب")
        lines.append(f"🎯 نسبة فرصتك من إجمالي المؤهلين: {r / total * 100:.1f}%")
    else:
        lines.append(f"⏳ لسه محتاج {need - r} دعوة عشان تتأهل للسحب")
        lines.append("🎯 نسبة فرصتك دلوقتي: 0%")
    return "\n".join(lines)


def parse_number(text):
    m = re.search(r"\d+(?:\.\d+)?", (text or "").translate(AR_DIGITS))
    return float(m.group(0)) if m else None


def mention(uid, name):
    return f'<a href="tg://user?id={uid}">{html.escape(name or "مشارك")}</a>'


async def is_member(bot, uid):
    m = await bot.get_chat_member(CHANNEL, uid)
    return m.status in ("member", "administrator", "creator", "restricted")


def remaining_text(ts):
    secs = max(0, int(ts - time.time()))
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    if days:
        return f"{days} يوم و{hours} ساعة"
    if hours:
        return f"{hours} ساعة"
    return f"{max(1, rem // 60)} دقيقة"


def bar(done, total, n=10):
    k = int(round(n * min(done, total) / total)) if total else 0
    return "▓" * k + "░" * (n - k)


def tiers_unlocked(c, count=None):
    count = len(c.get("entries", {})) if count is None else count
    return min(c["max_winners"], count // c["unit"])


def weight_of(e):
    return 1 + min(len(e.get("refs", [])), MAX_BONUS)


def tiers_status(c, uid=None):
    n = len(c.get("entries", {}))
    k = tiers_unlocked(c, n)
    lines = [f"👥 المشاركين دلوقتي: {n:,}", f"🎟 الجوايز المفتوحة: {k} من {c['max_winners']}"]
    if k < c["max_winners"]:
        lines.append(f"🎯 باقي {c['unit'] * (k + 1) - n:,} مشارك للجايزة رقم {k + 1}")
    e = c.get("entries", {}).get(str(uid)) if uid is not None else None
    if e:
        tot = sum(weight_of(x) for x in c["entries"].values())
        lines += ["", f"👫 أصحابك اللي دخلوا من لينكك: {len(e['refs'])}",
                  f"🎫 تذاكرك في السحب: {weight_of(e)}",
                  f"📈 حصتك من إجمالي التذاكر: {weight_of(e) / tot * 100:.2f}%"]
    return "\n".join(lines)


def contest_text_tiers(c, reminder=False):
    n = len(c.get("entries", {}))
    unit, mx = c["unit"], c["max_winners"]
    k = tiers_unlocked(c, n)
    nxt = f"🎯 باقي {unit * (k + 1) - n:,} مشارك للقسيمة رقم {k + 1}\n" if k < mx else "🔥 وصلنا لأقصى عدد قسايم!\n"
    guar = "✅ قسيمة واحدة على الأقل مضمونة حتى لو العدد أقل\n" if c.get("guarantee") else ""
    return (
        "🎁 <b>مسابقة: جوايز مجانية من قناة عروض وخصومات!</b>\n\n"
        f"🏆 كل <b>{unit:,}</b> مشارك = جايزة: <b>{html.escape(c['prize'])}</b>\n"
        f"🔝 بحد أقصى {mx} جوايز\n"
        f"{guar}\n"
        f"📊 المشاركين دلوقتي: <b>{n:,}</b>\n"
        f"🎟 الجوايز المفتوحة: <b>{k}</b> من {mx}\n"
        f"{bar(n, unit * mx)}\n"
        f"{nxt}\n"
        "📌 طريقة المشاركة:\n"
        "1️⃣ اشترك في قناة عروض وخصومات\n"
        "2️⃣ دوس على زر \"🎁 شارك دلوقتي\" تحت\n\n"
        "🏆 السحب عشوائي بين المشاركين اللي لسه مشتركين في القناة وقت الانتهاء، "
        "والفايزين بيتعلنوا هنا في القناة.\n"
        f"⏰ آخر موعد: {fmt_time(c['end_ts'])}\n\n"
        "🔥 عاوز تزوّد فرصتك في الفوز؟ ادعي أصحابك! كل صديق يدخل من لينكك الخاص وهو مشترك في القناة "
        "بيزوّد تذاكرك في السحب، وكل ما تدعي أكتر فرصتك بتكتر (ولينكك بيوصلك بعد ما تشارك).\n"
        "وكل مشارك جديد بيقرّبنا من جوايز أكتر ❤️\n"
        "ℹ️ المسابقة من القناة بس، ومش تابعة ولا مدعومة من أمازون أو فيسبوك أو تليجرام.\n\n"
        f"{CHANNEL_LINK}"
    )


def contest_text(c, reminder=False):
    if c.get("mode") == "tiers":
        return contest_text_tiers(c, reminder)
    extra = ""
    if reminder:
        extra = (
            f"⏳ باقي: {remaining_text(c['end_ts'])}\n"
            f"🔥 المشاركين لحد دلوقتي: {len(c['entries'])}\n"
        )
    return (
        "🎁 <b>مسابقة جديدة!</b>\n\n"
        f"🏆 الجايزة: <b>{html.escape(c['prize'])}</b>\n"
        f"👥 عدد الفايزين: {c['winners']}\n"
        f"⏰ آخر معاد: {fmt_time(c['end_ts'])}\n"
        f"{extra}\n"
        "📋 طريقة المشاركة:\n"
        "1️⃣ اشترك في قناة عروض وخصومات\n"
        "2️⃣ دوس على زر \"🎁 شارك دلوقتي\" تحت\n"
        "3️⃣ البوت هيديك لينك خاص بيك، ابعته لأصحابك\n"
        f"⚠️ عشان تتأهل للسحب لازم تدعي <b>{c.get('min_refs', MIN_REFS)} صديق</b> على الأقل "
        "يدخلوا من لينكك وهم مشتركين في القناة. وكل ما تدعي أكتر، فرصتك في الفوز بتزيد 🔥\n\n"
        "📢 قناة عروض وخصومات\n"
        f"{CHANNEL_LINK}"
    )


def join_kb(username, cid):
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("🎁 شارك دلوقتي", url=f"https://t.me/{username}?start=c{cid}")]]
    )


async def post_contest(bot, cid, repost=False):
    """ينشر المسابقة في القناة. لو إعادة نشر بيمسح البوست القديم."""
    c = DB["contests"][str(cid)]
    me = await bot.get_me()
    msg = await bot.send_message(
        CHANNEL,
        contest_text(c, reminder=repost),
        parse_mode=ParseMode.HTML,
        reply_markup=join_kb(me.username, cid),
        disable_web_page_preview=True,
    )
    old = c.get("chan_msg")
    c["chan_msg"] = [msg.chat_id, msg.message_id]
    c["last_post_ts"] = time.time()
    save_db()
    if repost and old:
        try:
            await bot.delete_message(old[0], old[1])
        except Exception:
            pass
    return msg


def me_kb(cid):
    return InlineKeyboardMarkup([[InlineKeyboardButton("📊 فرصي دلوقتي", callback_data=f"me:{cid}")]])


def personal_link(context, cid, uid):
    return f"https://t.me/{context.bot_data['username']}?start=c{cid}_r{uid}"


# ---------------------------------------------------------------- participants
async def handle_join(context, user, cid, ref):
    async def send(text, **kw):
        try:
            await context.bot.send_message(user.id, text, **kw)
        except Exception as e:
            log.warning("send failed: %s", type(e).__name__)

    c = DB["contests"].get(str(cid))
    if not c:
        await send("المسابقة دي مش موجودة.")
        return
    if c["status"] != "open" or time.time() >= c["end_ts"]:
        await send("المسابقة دي خلصت 🙏 تابع القناة للمسابقات الجاية.")
        return

    try:
        ok = await is_member(context.bot, user.id)
    except Exception as e:
        log.warning("membership check failed: %s", type(e).__name__)
        await send("حصلت مشكلة في التحقق من الاشتراك، جرب بعد شوية.")
        return

    if not ok:
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("📢 اشترك في القناة", url=CHANNEL_LINK)],
                [InlineKeyboardButton("✅ اشتركت، تحقق", callback_data=f"chk:{cid}:{ref or 0}")],
            ]
        )
        await send("لازم تشترك في قناة عروض وخصومات الأول عشان تدخل المسابقة 👇", reply_markup=kb)
        return

    uid = str(user.id)
    entries = c["entries"]

    if c.get("mode") == "tiers":
        tlink = personal_link(context, cid, user.id)
        if uid in entries:
            await send(
                "إنت مشارك بالفعل ✅\n\n" + tiers_status(c, user.id) +
                "\n\nعشان تزوّد فرصتك ابعت لينكك لأصحابك 👇\n" + tlink,
                disable_web_page_preview=True, reply_markup=me_kb(cid))
            return
        entries[uid] = {"name": user.full_name or "مشارك", "refs": [], "ts": time.time()}
        if ref and ref != user.id and str(ref) in entries:
            entries[str(ref)]["refs"].append(user.id)
            try:
                await context.bot.send_message(
                    ref, f"🎉 {user.full_name or 'صاحبك'} دخل المسابقة من لينكك!\n\n{tiers_status(c, ref)}",
                    reply_markup=me_kb(cid))
            except Exception:
                pass
        save_db()
        await send(
            "تم تسجيلك في المسابقة ✅🎉\n\n"
            f"{tiers_status(c, user.id)}\n\n"
            "🔥 عاوز تزوّد فرصتك في الفوز؟ ابعت لينكك ده لأصحابك. كل صديق يدخل منه وهو مشترك في القناة "
            "بيزوّد تذاكرك في السحب:\n"
            f"{tlink}\n\n"
            f"النتيجة بتتعلن في القناة يوم {fmt_time(c['end_ts'])}",
            disable_web_page_preview=True, reply_markup=me_kb(cid))
        return

    link = personal_link(context, cid, user.id)

    if uid in entries:
        await send(
            "إنت مشارك بالفعل ✅\n\n"
            f"{status_text(c, user.id)}\n\n"
            "ابعت لينكك لأصحابك:\n"
            f"{link}",
            disable_web_page_preview=True,
            reply_markup=me_kb(cid),
        )
        return

    entries[uid] = {"name": user.full_name or "مشارك", "refs": []}
    if ref and ref != user.id and str(ref) in entries:
        entries[str(ref)]["refs"].append(user.id)
        try:
            await context.bot.send_message(
                ref,
                f"🎉 {user.full_name or 'صاحبك'} دخل المسابقة من لينكك!\n\n{status_text(c, ref)}",
                reply_markup=me_kb(cid),
            )
        except Exception:
            pass
    save_db()
    await send(
        "تم تسجيلك في المسابقة ✅🎉\n\n"
        f"{status_text(c, user.id)}\n\n"
        "ابعت لينكك ده لأصحابك. كل صاحب يدخل منه وهو مشترك في القناة بيتحسب لك:\n"
        f"{link}\n\n"
        f"النتيجة بتتعلن في القناة يوم {fmt_time(c['end_ts'])}",
        disable_web_page_preview=True,
        reply_markup=me_kb(cid),
    )


async def on_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if context.args:
        m = re.fullmatch(r"c(\d+)(?:_r(\d+))?", context.args[0])
        if m:
            ref = int(m.group(2)) if m.group(2) else None
            await handle_join(context, user, m.group(1), ref)
            return
    if user.id == OWNER_ID:
        await update.message.reply_text(HELP)
    elif OWNER_ID == 0:
        await update.message.reply_text(f"رقمك (ID): {user.id}\nحطه في OWNER_ID وشغل البوت تاني.")
    else:
        await update.message.reply_text("أهلاً! ادخل المسابقة من زرار \"شارك دلوقتي\" في قناة عروض وخصومات 🎁")


# ---------------------------------------------------------------- finishing
async def finish_tiers(app, cid, c):
    bot = app.bot
    cache = {}

    async def member_ok(uid):
        if uid not in cache:
            try:
                cache[uid] = await is_member(bot, uid)
            except Exception:
                cache[uid] = True
            await asyncio.sleep(0.05)
        return cache[uid]

    pool = []  # (uid, entry, valid_invites, weight)
    for uid, e in c["entries"].items():
        if not await member_ok(int(uid)):
            continue
        valid = 0
        for r in e.get("refs", []):
            if await member_ok(r):
                valid += 1
        pool.append((int(uid), e, valid, 1 + min(valid, MAX_BONUS)))

    n = min(c["max_winners"], len(pool) // c["unit"])
    if n == 0 and c.get("guarantee") and pool:
        n = 1
    rng = random.SystemRandom()
    items, chosen = pool[:], []
    for _ in range(min(n, len(items))):
        i = rng.choices(range(len(items)), weights=[w for _, _, _, w in items])[0]
        chosen.append(items.pop(i))

    c["status"] = "done"
    c["winner_ids"] = [u for u, _, _, _ in chosen]
    save_db()
    if c.get("chan_msg"):
        try:
            await bot.edit_message_reply_markup(c["chan_msg"][0], c["chan_msg"][1], reply_markup=None)
        except Exception:
            pass

    if chosen:
        lines = "\n".join(
            f"🏅 {mention(u, e['name'])}" + (f" — دعا {v} صديق" if v else "") for u, e, v, _ in chosen)
        text = (
            "🎉 <b>انتهت المسابقة!</b>\n\n"
            f"🏆 الجايزة لكل فايز: <b>{html.escape(c['prize'])}</b>\n"
            f"👥 عدد المشاركين: {len(c['entries']):,}\n"
            f"✅ المشاركين المشتركين لحد دلوقتي: {len(pool):,}\n"
            f"🎟 عدد الجوايز: {len(chosen)}\n\n"
            f"<b>الفايزين (اتسحبوا عشوائياً حسب التذاكر):</b>\n{lines}\n\n"
            "مبروك للفايزين 🎊 هنتواصل معاكم هنا في الخاص.\n\n"
            f"📢 قناة عروض وخصومات\n{CHANNEL_LINK}"
        )
    else:
        text = (
            "انتهت المسابقة 🙏\n"
            f"عدد المشاركين ({len(pool):,}) ماوصلش للحد الأدنى للجايزة الأولى ({c['unit']:,} مشارك)، "
            "فمفيش فايز المرة دي.\n\nتابعوا القناة للمسابقات الجاية."
        )
    try:
        await bot.send_message(CHANNEL, text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
    except Exception as e:
        log.warning("announce failed: %s", type(e).__name__)
        if OWNER_ID:
            await bot.send_message(OWNER_ID, "معرفتش أعلن النتيجة في القناة، تأكد إن البوت أدمن فيها.\n\n" + text,
                                   parse_mode=ParseMode.HTML)
    for u, _, _, _ in chosen:
        try:
            await bot.send_message(u, f"🎉 مبروك! كسبت في المسابقة\n🏆 {c['prize']}\nهنتواصل معاك هنا.")
        except Exception:
            pass
    if OWNER_ID:
        names = "\n".join(f"{mention(u, e['name'])} ({u}) — {v} دعوة" for u, e, v, _ in chosen) or "لا يوجد"
        try:
            await bot.send_message(
                OWNER_ID,
                f"خلصت المسابقة رقم {cid} ✅\nالمشاركين: {len(c['entries'])} — المشتركين: {len(pool)}\nالفايزين:\n{names}",
                parse_mode=ParseMode.HTML)
        except Exception:
            pass


async def finish_contest(app, cid):
    c = DB["contests"].get(str(cid))
    if not c or c["status"] != "open":
        return
    c["status"] = "closing"
    save_db()
    bot = app.bot
    if c.get("mode") == "tiers":
        await finish_tiers(app, cid, c)
        return
    need = c.get("min_refs", MIN_REFS)

    cache = {}

    async def member_ok(uid):
        if uid not in cache:
            try:
                cache[uid] = await is_member(bot, uid)
            except Exception:
                cache[uid] = True
            await asyncio.sleep(0.05)
        return cache[uid]

    pool = []  # (uid, entry, valid_invites)
    for uid, e in c["entries"].items():
        if len(e["refs"]) < need:
            continue
        if not await member_ok(int(uid)):
            continue
        valid = 0
        for r in e["refs"]:
            if await member_ok(r):
                valid += 1
        if valid >= need:
            pool.append((int(uid), e, valid))

    chosen = []
    items = pool[:]
    for _ in range(min(c["winners"], len(items))):
        i = random.choices(range(len(items)), weights=[v for _, _, v in items])[0]
        chosen.append(items.pop(i))

    c["status"] = "done"
    c["winner_ids"] = [u for u, _, _ in chosen]
    save_db()

    if c.get("chan_msg"):
        try:
            await bot.edit_message_reply_markup(c["chan_msg"][0], c["chan_msg"][1], reply_markup=None)
        except Exception:
            pass

    if chosen:
        lines = "\n".join(f"🏅 {mention(u, e['name'])} — دعا {v} صديق" for u, e, v in chosen)
        text = (
            "🎉 <b>انتهت المسابقة!</b>\n\n"
            f"🏆 الجايزة: <b>{html.escape(c['prize'])}</b>\n"
            f"👥 عدد المشاركين: {len(c['entries'])}\n"
            f"✅ المؤهلين للسحب: {len(pool)}\n\n"
            f"<b>الفايزين:</b>\n{lines}\n\n"
            "مبروك للفايزين 🎊 هنتواصل معاكم هنا في الخاص.\n\n"
            "📢 قناة عروض وخصومات\n"
            f"{CHANNEL_LINK}"
        )
    else:
        text = (
            "انتهت المسابقة 🙏\n"
            f"مفيش حد استوفى شرط دعوة {need} صديق على الأقل، فمفيش فايز المرة دي.\n\n"
            "تابعوا القناة للمسابقات الجاية."
        )
    try:
        await bot.send_message(CHANNEL, text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
    except Exception as e:
        log.warning("announce failed: %s", type(e).__name__)
        if OWNER_ID:
            await bot.send_message(
                OWNER_ID,
                "معرفتش أعلن النتيجة في القناة، تأكد إن البوت أدمن فيها.\n\n" + text,
                parse_mode=ParseMode.HTML,
            )

    for u, _, _ in chosen:
        try:
            await bot.send_message(u, f"🎉 مبروك! كسبت في المسابقة\n🏆 {c['prize']}\nهنتواصل معاك هنا.")
        except Exception:
            pass
    if OWNER_ID:
        names = "\n".join(f"{mention(u, e['name'])} ({u}) — {v} دعوة" for u, e, v in chosen) or "لا يوجد"
        try:
            await bot.send_message(
                OWNER_ID,
                f"خلصت المسابقة رقم {cid} ✅\nالمشاركين: {len(c['entries'])} — المؤهلين: {len(pool)}\nالفايزين:\n{names}",
                parse_mode=ParseMode.HTML,
            )
        except Exception:
            pass


async def check_job(context: ContextTypes.DEFAULT_TYPE):
    now = time.time()
    for cid, c in list(DB["contests"].items()):
        if c["status"] != "open":
            continue
        if c["end_ts"] <= now:
            try:
                await finish_contest(context.application, cid)
            except Exception as e:
                log.warning("finish failed: %s", type(e).__name__)
            continue
        if c.get("mode") == "tiers" and c.get("chan_msg"):
            n = len(c["entries"])
            if n != c.get("last_count") and now - c.get("last_edit", 0) >= 600:
                try:
                    await context.bot.edit_message_text(
                        contest_text(c), chat_id=c["chan_msg"][0], message_id=c["chan_msg"][1],
                        parse_mode=ParseMode.HTML, disable_web_page_preview=True,
                        reply_markup=join_kb(context.application.bot_data["username"], cid))
                except Exception as e:
                    log.warning("counter edit failed: %s", type(e).__name__)
                c["last_count"] = n
                c["last_edit"] = now
                save_db()
        rh = c.get("repeat_hours") or 0
        if rh and c["end_ts"] - now > 900 and now - c.get("last_post_ts", now) >= rh * 3600:
            try:
                await post_contest(context.bot, cid, repost=True)
            except Exception as e:
                log.warning("auto repost failed: %s", type(e).__name__)
                c["last_post_ts"] = now
                save_db()


# ---------------------------------------------------------------- owner
HELP = (
    "أهلاً يا صاحب القناة 👋\n\n"
    "/new — مسابقة بالدعوات (كل واحد يدعي أصحابه)\n"
    "/newtiers — مسابقة جوايز بالمشاركين (كل X مشارك = جايزة)\n"
    "/stats — إحصائيات المسابقة دلوقتي (ولأي مسابقة: /stats رقم)\n"
    "/list — المسابقات المفتوحة\n"
    "/repost رقم — نشر المسابقة تاني في القناة دلوقتي\n"
    "/auto رقم ساعات — نشرها تاني تلقائي كل كام ساعة (0 للإيقاف)\n"
    "/end رقم — إنهاء مسابقة دلوقتي وسحب الفايزين\n"
    "/cancel رقم — إلغاء مسابقة من غير سحب"
)


def owner_only(fn):
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_user.id != OWNER_ID:
            return
        await fn(update, context)

    return wrapper


@owner_only
async def cmd_new(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["new"] = {"step": "prize"}
    await update.message.reply_text("اكتب الجايزة (مثلاً: سماعة بلوتوث). ولو عايز تلغي ابعت: إلغاء")


@owner_only
async def cmd_newtiers(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["new"] = {"step": "t_prize", "mode": "tiers"}
    await update.message.reply_text(
        "اكتب وصف الجايزة لكل فايز (مثلاً: قسيمة شراء بـ 1,000 جنيه من أمازون مصر). ولو عايز تلغي ابعت: إلغاء")


def contest_stats(c, cid):
    now = time.time()
    ents = c.get("entries", {})
    n = len(ents)
    total_inv = sum(len(e.get("refs", [])) for e in ents.values())
    inviters = [(e.get("name") or "مشارك", len(e["refs"])) for e in ents.values() if e.get("refs")]
    inviters.sort(key=lambda x: -x[1])
    tot_w = sum(weight_of(e) for e in ents.values()) if c.get("mode") == "tiers" else None
    last_hour = sum(1 for e in ents.values() if e.get("ts", 0) >= now - 3600)
    last_day = sum(1 for e in ents.values() if e.get("ts", 0) >= now - 86400)
    st = {"open": "مفتوحة", "done": "انتهت", "cancelled": "اتلغت", "closing": "بتتسحب"}.get(c["status"], c["status"])
    rows = [f"📊 مسابقة #{cid} — {st}", f"🏆 {c['prize']}"]
    if c.get("mode") == "tiers":
        rows += [f"👥 المشاركين: {n:,}", f"🎟 الجوايز المفتوحة: {tiers_unlocked(c)} من {c['max_winners']} (كل {c['unit']:,} مشارك)"]
        if tiers_unlocked(c) < c["max_winners"]:
            rows.append(f"🎯 باقي {c['unit'] * (tiers_unlocked(c) + 1) - n:,} للجايزة الجاية")
        rows += [f"🆕 دخلوا آخر ساعة: {last_hour} | آخر 24 ساعة: {last_day}",
                 f"👫 إجمالي الدعوات: {total_inv:,} (من {len(inviters)} شخص دعوا حد)",
                 f"🎫 إجمالي التذاكر: {tot_w:,}"]
    else:
        need = c.get("min_refs", MIN_REFS)
        ok = sum(1 for e in ents.values() if len(e["refs"]) >= need)
        rows += [f"👥 المشاركين: {n:,}", f"✅ المؤهلين: {ok}", f"👫 إجمالي الدعوات: {total_inv:,}"]
    if c["status"] == "open":
        rows.append(f"⏳ باقي: {remaining_text(c['end_ts'])} (ينتهي {fmt_time(c['end_ts'])})")
    if inviters:
        rows += ["", "🏅 أكتر الداعين:"] + [f"{i}. {nm} — {k}" for i, (nm, k) in enumerate(inviters[:8], 1)]
    return "\n".join(rows)


@owner_only
async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cs = DB["contests"]
    if context.args and context.args[0] in cs:
        await update.message.reply_text(contest_stats(cs[context.args[0]], context.args[0])[:4000])
        return
    ids = sorted(cs.keys(), key=int, reverse=True)
    if not ids:
        await update.message.reply_text("مفيش مسابقات لسه. ابدأ بـ /newtiers")
        return
    opened = [i for i in ids if cs[i]["status"] == "open"]
    parts = [contest_stats(cs[i], i) for i in (opened or ids[:1])]
    older = [i for i in ids if i not in opened][:3]
    if opened and older:
        parts.append("📁 مسابقات قديمة:\n" + "\n".join(
            f"#{i} — {cs[i]['prize']} — {len(cs[i]['entries'])} مشارك ({cs[i]['status']})" for i in older))
    await update.message.reply_text(("\n\n".join(parts) + "\n\nتفاصيل مسابقة معينة: /stats رقمها")[:4000])


@owner_only
async def cmd_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = []
    for cid, c in DB["contests"].items():
        if c["status"] == "open":
            if c.get("mode") == "tiers":
                rows.append(f"#{cid} — {c['prize']}\nالمشاركين: {len(c['entries'])} — الجوايز المفتوحة: "
                            f"{tiers_unlocked(c)} من {c['max_winners']}\nينتهي: {fmt_time(c['end_ts'])}")
                continue
            need = c.get("min_refs", MIN_REFS)
            ok = sum(1 for e in c["entries"].values() if len(e["refs"]) >= need)
            rows.append(
                f"#{cid} — {c['prize']}\nالمشاركين: {len(c['entries'])} — المؤهلين: {ok}\nينتهي: {fmt_time(c['end_ts'])}"
            )
    await update.message.reply_text("\n\n".join(rows) or "مفيش مسابقات مفتوحة.")


@owner_only
async def cmd_end(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("اكتب كده: /end 1")
        return
    c = DB["contests"].get(context.args[0])
    if not c or c["status"] != "open":
        await update.message.reply_text("المسابقة دي مش مفتوحة.")
        return
    await update.message.reply_text("جاري سحب الفايزين...")
    await finish_contest(context.application, context.args[0])


@owner_only
async def cmd_repost(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("اكتب كده: /repost 1")
        return
    c = DB["contests"].get(context.args[0])
    if not c or c["status"] != "open":
        await update.message.reply_text("المسابقة دي مش مفتوحة.")
        return
    try:
        await post_contest(context.bot, context.args[0], repost=True)
    except Exception as e:
        log.warning("repost failed: %s", type(e).__name__)
        await update.message.reply_text("معرفتش أنشر في القناة. تأكد إن البوت أدمن فيها.")
        return
    await update.message.reply_text("اتنشرت تاني في القناة ✅ والبوست القديم اتمسح.")


@owner_only
async def cmd_auto(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) < 2 or not context.args[0].isdigit():
        await update.message.reply_text(
            "اكتب كده: /auto رقم_المسابقة عدد_الساعات\nمثال: /auto 1 6\nولإيقاف التكرار: /auto 1 0"
        )
        return
    c = DB["contests"].get(context.args[0])
    if not c or c["status"] != "open":
        await update.message.reply_text("المسابقة دي مش مفتوحة.")
        return
    h = parse_number(context.args[1])
    if h is None or h < 0 or (0 < h < 1):
        await update.message.reply_text("اكتب عدد ساعات صح (1 أو أكتر)، أو 0 للإيقاف.")
        return
    c["repeat_hours"] = h
    c.setdefault("last_post_ts", time.time())
    save_db()
    if h == 0:
        await update.message.reply_text("اتوقف التكرار التلقائي.")
    else:
        await update.message.reply_text(
            f"تمام ✅ هنزّل المسابقة تاني تلقائي كل {h:g} ساعة لحد ما تخلص، ويتمسح البوست القديم كل مرة."
        )


@owner_only
async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("اكتب كده: /cancel 1")
        return
    c = DB["contests"].get(context.args[0])
    if not c or c["status"] != "open":
        await update.message.reply_text("المسابقة دي مش مفتوحة.")
        return
    c["status"] = "cancelled"
    save_db()
    if c.get("chan_msg"):
        try:
            await context.bot.edit_message_reply_markup(c["chan_msg"][0], c["chan_msg"][1], reply_markup=None)
        except Exception:
            pass
    await update.message.reply_text("اتلغت المسابقة.")


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != OWNER_ID:
        return
    st = context.user_data.get("new")
    if not st:
        return
    txt = (update.message.text or "").strip()
    if txt in ("إلغاء", "الغاء"):
        context.user_data.pop("new", None)
        await update.message.reply_text("اتلغى.")
        return

    if st["step"] == "t_prize":
        st["prize"] = txt
        st["step"] = "t_unit"
        await update.message.reply_text("كل كام مشارك = جايزة؟ ابعت رقم (مثلاً 1000)")
        return

    if st["step"] == "t_unit":
        n = parse_number(txt)
        if not n or n < 1 or n > 1000000:
            await update.message.reply_text("ابعت رقم صح (مثلاً 1000).")
            return
        st["unit"] = int(n)
        st["step"] = "t_max"
        await update.message.reply_text("أقصى عدد جوايز؟ ابعت رقم (مثلاً 5)")
        return

    if st["step"] == "t_max":
        n = parse_number(txt)
        if not n or n < 1 or n > 50:
            await update.message.reply_text("ابعت رقم من 1 لـ 50.")
            return
        st["max_winners"] = int(n)
        st["winners"] = int(n)
        st["step"] = "t_guar"
        await update.message.reply_text(
            "لو المشاركين ماوصلوش للحد الأدنى للجايزة الأولى، تضمن جايزة واحدة على الأقل؟ ابعت: نعم أو لا")
        return

    if st["step"] == "t_guar":
        st["guarantee"] = txt in ("نعم", "ايوه", "أيوه", "yes", "y")
        st["step"] = "hours"
        await update.message.reply_text("المسابقة تفضل مفتوحة كام ساعة؟ ابعت رقم (مثلاً 168 يعني 7 أيام)")
        return

    if st["step"] == "prize":
        st["prize"] = txt
        st["step"] = "winners"
        await update.message.reply_text("كام فايز؟ ابعت رقم (مثلاً 1)")
        return

    if st["step"] == "winners":
        n = parse_number(txt)
        if not n or n < 1 or n > 50:
            await update.message.reply_text("ابعت رقم من 1 لـ 50.")
            return
        st["winners"] = int(n)
        st["step"] = "hours"
        await update.message.reply_text("المسابقة تفضل مفتوحة كام ساعة؟ ابعت رقم (مثلاً 48 يعني يومين)")
        return

    if st["step"] == "hours":
        h = parse_number(txt)
        if not h or h < 0.05 or h > 24 * 60:
            await update.message.reply_text("ابعت عدد ساعات صح (مثلاً 24).")
            return
        st["end_ts"] = time.time() + h * 3600
        st["step"] = "confirm"
        kb = InlineKeyboardMarkup(
            [[
                InlineKeyboardButton("✅ انشر المسابقة", callback_data="nw:ok"),
                InlineKeyboardButton("❌ إلغاء", callback_data="nw:no"),
            ]]
        )
        await update.message.reply_text(
            "معاينة الإعلان:\n\n" + contest_text(st).replace("<b>", "").replace("</b>", ""),
            reply_markup=kb,
            disable_web_page_preview=True,
        )


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    action, _, rest = (q.data or "").partition(":")
    user = q.from_user

    if action == "chk":
        cid, _, ref = rest.partition(":")
        await handle_join(context, user, cid, int(ref) if ref.isdigit() and int(ref) else None)
        return

    if action == "me":
        c = DB["contests"].get(rest)
        if not c or str(user.id) not in c["entries"]:
            await context.bot.send_message(user.id, "إنت مش مسجل في المسابقة دي.")
            return
        if c.get("mode") == "tiers":
            await context.bot.send_message(
                user.id, "إنت مشارك ✅\n\n" + tiers_status(c, user.id) + "\n\nلينكك:\n" + personal_link(context, rest, user.id),
                disable_web_page_preview=True)
            return
        await context.bot.send_message(
            user.id,
            status_text(c, user.id) + "\n\nلينكك:\n" + personal_link(context, rest, user.id),
            disable_web_page_preview=True,
        )
        return

    if action == "nw" and user.id == OWNER_ID:
        st = context.user_data.get("new")
        if not st or st.get("step") != "confirm":
            await q.message.reply_text(
                "المسابقة دي اتنشرت قبل كده. لو عايز تنزلها تاني ابعت: /repost رقم_المسابقة\n"
                "(ولو مش فاكر الرقم ابعت /list)"
            )
            return
        context.user_data.pop("new", None)
        if rest == "no":
            await q.message.reply_text("اتلغى.")
            return
        cid = DB["next"]
        DB["next"] = cid + 1
        c = {
            "prize": st["prize"],
            "winners": st["winners"],
            "min_refs": MIN_REFS,
            "end_ts": st["end_ts"],
            "status": "open",
            "entries": {},
            "chan_msg": None,
        }
        if st.get("mode") == "tiers":
            c.update(mode="tiers", unit=st["unit"], max_winners=st["max_winners"],
                     guarantee=st.get("guarantee", False), winners=st["max_winners"], min_refs=0)
        DB["contests"][str(cid)] = c
        try:
            await post_contest(context.bot, cid)
            await q.message.reply_text(
                f"اتنشرت المسابقة رقم {cid} في القناة ✅\n\n"
                f"لو عايز تنزلها تاني كل فترة: /auto {cid} 6 (كل 6 ساعات)\n"
                f"أو انشرها تاني دلوقتي: /repost {cid}"
            )
        except Exception as e:
            DB["contests"].pop(str(cid), None)
            DB["next"] = cid
            log.warning("post failed: %s", type(e).__name__)
            await q.message.reply_text("معرفتش أنشر في القناة. تأكد إن البوت أدمن في قناة عروض وخصومات.")


async def on_error(update, context: ContextTypes.DEFAULT_TYPE):
    log.warning("handler error: %s", type(context.error).__name__)


async def post_init(app):
    me = await app.bot.get_me()
    app.bot_data["username"] = me.username


def main():
    if not TOKEN or not OWNER_ID:
        print("لازم تعمل export لـ CONTEST_BOT_TOKEN و OWNER_ID الأول.")
        return
    asyncio.set_event_loop(asyncio.new_event_loop())
    app = Application.builder().token(TOKEN).post_init(post_init).build()
    if app.job_queue is None:
        print("job-queue مش متثبتة. نفّذ: pip install 'python-telegram-bot[job-queue]'")
        return
    app.job_queue.run_repeating(check_job, interval=30, first=10)
    app.add_handler(CommandHandler("start", on_start))
    app.add_handler(CommandHandler("new", cmd_new))
    app.add_handler(CommandHandler("newtiers", cmd_newtiers))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("list", cmd_list))
    app.add_handler(CommandHandler("end", cmd_end))
    app.add_handler(CommandHandler("repost", cmd_repost))
    app.add_handler(CommandHandler("auto", cmd_auto))
    app.add_handler(CommandHandler("cancel", cmd_cancel))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_error)
    print("Contest bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
