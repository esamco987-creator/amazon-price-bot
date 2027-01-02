"""محرك بحث عروض وخصومات (Mix_Compare_bot)
بيبحث عن المنتج في أمازون ونون وجوميا ويقارن الأسعار.
للمشتركين في القناة بس. لإضافة موقع جديد: اكتب دالة بحث وضيفها في STORES.

متغيرات البيئة:
  SEARCH_BOT_TOKEN   توكن البوت (مطلوب)
  OWNER_ID           رقمك (مطلوب)
  DRAFT_BOT_TOKEN    اختياري: بيفعّل زرار "ابعت للمسودة" ليك
  CREATORS_ID / CREATORS_SECRET   بيانات أمازون (نفس بوت العروض)
  COMPARE_BOT_CHANNEL_POSTING     اتركه غير موجود أو off. النشر على القناة
                                  لا يعمل إلا بقيمة on الصريحة، وهي ليست
                                  مضبوطة في حزمة التشغيل الآمن.
  COMPARE_BOT_UPDATE_URL          اختياري: رابط GitHub raw لملف
                                  compare_bot.py الجديد، لأمر /update
                                  (للمالك فقط، بلا أي أسرار في الرابط).
"""
import os
import re
import sys
import hashlib
import shutil
import json
import time
import html
import random
import string
import asyncio
import logging
import datetime
from urllib.parse import quote, unquote, urlparse
import types

import requests
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

try:
    import deals_scanner as ds
except Exception:  # أمازون يتعطل وحده وباقي المتاجر تكمل
    ds = types.SimpleNamespace(enabled=lambda: False)
try:
    import post_bot as pb
except Exception:
    pb = None
try:
    import deal_card
except Exception:
    deal_card = None
try:
    import draft_bot as db
except Exception:
    db = types.SimpleNamespace(TOKEN="")

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
log = logging.getLogger("compare_bot")

TOKEN = os.environ.get("SEARCH_BOT_TOKEN", "")
OWNER_ID = int(os.environ.get("OWNER_ID", "0") or 0)
CHANNEL = "@PromoCodeOnlain"
CHANNEL_URL = "https://t.me/PromoCodeOnlain"
# وضع آمن افتراضياً: بحث ورد على المستخدم فقط، بلا أي نشر على القناة.
# لا تفعّل هذا المفتاح إلا بأمر لاحق صريح بعد معاينة النتائج.
CHANNEL_POSTING_ENABLED = os.environ.get("COMPARE_BOT_CHANNEL_POSTING", "off").strip().lower() == "on"
SAFE_MODE = not CHANNEL_POSTING_ENABLED
BOT_VERSION = "2027-01-02-v5"
UPDATE_URL = os.environ.get("COMPARE_BOT_UPDATE_URL", "").strip()
MY_TAG = "mixdeals-21"

DAILY_LIMIT = 15           # عدد عمليات البحث لكل مشترك في اليوم (إنت من غير حد)
CACHE_SECONDS = 15 * 60    # نفس البحث متكرر بيرجع فوراً
STORE_TIMEOUT = 18

BASE = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(BASE, "search_log.txt")
USAGE_FILE = os.path.join(BASE, "search_usage.json")

BROWSER = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ar-EG,ar;q=0.9,en;q=0.8",
}


def note(msg):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
        # الملف ما يكبرش
        if os.path.getsize(LOG_FILE) > 200_000:
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                tail = f.readlines()[-300:]
            with open(LOG_FILE, "w", encoding="utf-8") as f:
                f.writelines(tail)
    except Exception:
        pass


def dump_debug(store, body):
    try:
        with open(os.path.join(BASE, f"search_debug_{store}.html"), "w", encoding="utf-8") as f:
            f.write((body or "")[:400_000])
    except Exception:
        pass


# ---------------------------------------------------------------- helpers
AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫٬", "0123456789.,")


def num(s):
    """'EGP 1,299.50' أو '١٬٢٩٩ جنيه' → 1299.5 (أول رقم في النص)."""
    if s is None:
        return None
    s = str(s).translate(AR_DIGITS)
    m = re.search(r"\d[\d,]*(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def clean(s):
    return html.unescape(re.sub(r"<[^>]+>", " ", s or "")).replace("\xa0", " ").strip()


def norm(s):
    s = (s or "").lower()
    s = re.sub(r"[ً-ْـ]", "", s)
    s = re.sub("[أإآ]", "ا", s)
    s = s.replace("ة", "ه").replace("ى", "ي")
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()


def tokens(q):
    out = []
    for t in norm(q).split():
        if t.startswith("ال") and len(t) > 4:
            t = t[2:]
        out.append(t)
    return out


# كلمات عربي ↔ إنجليزي شائعة (الماركات والمنتجات) عشان "ريدمي" تطابق "Redmi"
ALIASES = {
    "ريدمي": "redmi", "شاومي": "xiaomi", "سامسونج": "samsung", "ايفون": "iphone", "ابل": "apple",
    "هواوي": "huawei", "اوبو": "oppo", "ريلمي": "realme", "انفينيكس": "infinix", "تكنو": "tecno",
    "نوكيا": "nokia", "سوني": "sony", "ال جي": "lg", "الجي": "lg", "توشيبا": "toshiba",
    "شارب": "sharp", "فريش": "fresh", "يونيون اير": "unionaire", "ايسوس": "asus", "ديل": "dell",
    "لينوفو": "lenovo", "اتش بي": "hp", "اير": "air", "بودز": "buds", "بودس": "buds",
    "سماعه": "headphone earphone earbuds", "سماعات": "headphones earphones earbuds",
    "شاحن": "charger", "كابل": "cable", "ساعه": "watch", "ذكيه": "smart", "ماوس": "mouse",
    "كيبورد": "keyboard", "لابتوب": "laptop", "تابلت": "tablet", "موبايل": "mobile phone",
    "تلفزيون": "tv television", "شاشه": "screen tv", "غساله": "washing", "ثلاجه": "refrigerator",
    "مكواه": "iron", "خلاط": "blender", "مروحه": "fan", "سخان": "heater", "بلايستيشن": "playstation",
    "اكس بوكس": "xbox", "نينتندو": "nintendo", "كاميرا": "camera", "بروجكتور": "projector",
    "باور بانك": "power bank", "ميكروويف": "microwave", "قلايه": "fryer", "هوائيه": "air",
    "كمبيوتر": "computer", "طابعه": "printer", "راوتر": "router", "جيمنج": "gaming",
    "فيتامين": "vitamin", "شامبو": "shampoo", "كريم": "cream", "عطر": "perfume", "برفان": "perfume",
    "نظاره": "glasses sunglasses", "حذاء": "shoes", "جزمه": "shoes", "شنطه": "bag", "حقيبه": "bag",
    "بن": "قهوه coffee", "قهوه": "بن coffee", "شاي": "tea", "سكر": "sugar",
}


def score(query, title):
    toks = tokens(query)
    if not toks:
        return 0.0
    t = norm(title)
    qn = norm(query)
    hit = 0
    for tok in toks:
        alts = {tok}
        for k, v in ALIASES.items():
            if tok == k or tok == norm(k) or (" " in k and norm(k) in qn and tok in norm(k).split()):
                alts.update(v.split())
            if tok in v.split():
                alts.add(norm(k))
        def _hit(a):
            # كلمة قصيرة (بن/شاي/hp) لازم تطابق كلمة كاملة،
            # عشان «بن» ما تطابقش «بنفسجي» في اسم موبايل
            pat = r"(?<!\w)(?:ال|وال|بال)?" + re.escape(a)
            if len(a) <= 3:
                pat += r"(?!\w)"
            return re.search(pat, t)
        if any(_hit(a) for a in alts):
            hit += 1
    return hit / len(toks)



def _codes_compatible(codes_a, codes_b):
    """كود موديل متوافق: تطابق، أو كود أساسي يتبعه لاحقة منطقة/نسخة
    مثل UA55U8000H داخل UA55U8000HUXEG. اختلاف حرف الموديل نفسه
    (H مقابل F) لا يتوافق لأن أياً منهما ليس بادئة الآخر."""
    for a in codes_a:
        for b in codes_b:
            if a == b:
                return True
            short, long = sorted((a, b), key=len)
            if len(short) >= 6 and long.startswith(short):
                return True
    return False


VARIANTS = {"pro", "max", "ultra", "plus", "mini", "fe", "lite", "note",
            "play", "active", "neo", "se", "air", "gt", "prime", "elite",
            "essential", "life", "move", "flex", "fit", "sport", "classic",
            "advance", "premium", "deluxe", "edge", "flip", "fold", "power"}


def model_numbers(text):
    """أرقام الموديل/السعة في العنوان (رقمين فأكثر، أو رقم ملزوق في حروف زي a56 وsk3389)."""
    s = (text or "").translate(AR_DIGITS).lower()
    out = set()
    for tok in re.findall(r"[a-z]*\d+(?:\.\d+)?[a-z]*", s):
        digits = re.sub(r"[^0-9.]", "", tok).strip(".")
        if len(digits.replace(".", "")) >= 2 or re.search(r"[a-z]", tok):
            out.add(digits)
    return out


VARIANT_AR = {"برو": "pro", "ماكس": "max", "الترا": "ultra", "بلس": "plus",
              "ميني": "mini", "لايت": "lite", "نوت": "note", "بلاي": "play",
              "اكتيف": "active", "أكتيف": "active", "نيو": "neo", "اير": "air",
              "برايم": "prime", "اليت": "elite", "سبورت": "sport",
              "كلاسيك": "classic", "بريميوم": "premium", "باور": "power"}


def variant_words(text):
    words = set(norm(text).split())
    return (words & VARIANTS) | {VARIANT_AR[w] for w in words if w in VARIANT_AR}


COLORS = {"اسود": "black", "أسود": "black", "black": "black",
          "فضي": "silver", "silver": "silver",
          "ابيض": "white", "أبيض": "white", "white": "white",
          "ازرق": "blue", "أزرق": "blue", "blue": "blue",
          "احمر": "red", "أحمر": "red", "red": "red",
          "ذهبي": "gold", "gold": "gold",
          "رمادي": "gray", "gray": "gray", "grey": "gray",
          "اخضر": "green", "أخضر": "green", "green": "green",
          "بنفسجي": "purple", "purple": "purple", "violet": "purple",
          "وردي": "pink", "pink": "pink", "بني": "brown", "brown": "brown",
          "بيج": "beige", "beige": "beige", "برتقالي": "orange", "orange": "orange"}


def color_words(text):
    words = set(norm(text).split())
    out = {COLORS[w] for w in words if w in COLORS}
    # كود اللون في آخر الموديل: R-250MGR-SL2 فضي، R-250MGR-BK2 أسود
    for code, color in (("sl", "silver"), ("bk", "black"), ("wh", "white")):
        if re.search(r"[- ]" + code + r"\d", (text or "").lower()):
            out.add(color)
    return out


# ماركات معروفة: منتجان بماركتين مختلفتين عمرهما ما يكونا نفس المنتج،
# حتى لو اشتركا في كلمة عامة زي «سماعات بلوتوث» (ريدمي غير هواوي).
BRANDS = {
    "redmi": {"redmi", "ريدمي"}, "xiaomi": {"xiaomi", "شاومي", "mi"},
    "samsung": {"samsung", "سامسونج"}, "apple": {"apple", "ابل", "iphone", "ايفون", "ipad", "airpods"},
    "huawei": {"huawei", "هواوي", "freebuds"}, "oppo": {"oppo", "اوبو"},
    "realme": {"realme", "ريلمي"}, "infinix": {"infinix", "انفينيكس"},
    "tecno": {"tecno", "تكنو"}, "nokia": {"nokia", "نوكيا"},
    "sony": {"sony", "سوني"}, "lg": {"lg", "الجي"}, "toshiba": {"toshiba", "توشيبا"},
    "sharp": {"sharp", "شارب"}, "fresh": {"fresh", "فريش"},
    "unionaire": {"unionaire"}, "asus": {"asus", "ايسوس"}, "dell": {"dell", "ديل"},
    "lenovo": {"lenovo", "لينوفو"}, "hp": {"hp"}, "philips": {"philips", "فيليبس"},
    "moulinex": {"moulinex", "مولينكس"}, "kemei": {"kemei", "كيمي"},
    "logitech": {"logitech", "لوجيتك"}, "nike": {"nike", "نايكي"},
    "adidas": {"adidas", "اديداس"}, "honor": {"honor", "هونر"},
    "vivo": {"vivo", "فيفو"}, "anker": {"anker", "انكر"}, "jbl": {"jbl"},
    "bosch": {"bosch", "بوش"}, "beko": {"beko", "بيكو"},
    "tornado": {"tornado", "تورنيدو"}, "zanussi": {"zanussi", "زانوسي"},
    "haier": {"haier", "هاير"}, "hisense": {"hisense", "هايسنس"},
    "tcl": {"tcl"}, "poco": {"poco", "بوكو"}, "nothing": {"nothing"},
    "google": {"google", "pixel", "بكسل"}, "motorola": {"motorola", "موتورولا"},
    "blackdecker": {"blackdecker"}, "sokany": {"sokany", "سوكاني"},
    "kenwood": {"kenwood", "كينوود"}, "braun": {"braun", "براون"},
    "tefal": {"tefal", "تيفال"}, "panasonic": {"panasonic", "باناسونيك"},
    "hitachi": {"hitachi", "هيتاشي"}, "electrolux": {"electrolux", "الكترولوكس"},
    "ariston": {"ariston", "اريستون"}, "kiriazi": {"kiriazi", "كريازي"},
}


def brand_words(text):
    words = set(norm(text).split())
    return {b for b, names in BRANDS.items() if words & {norm(n) for n in names}}


# تطبيع كلمات الموديل العربية لصورتها الإنجليزية عشان «بودز 6» = "Buds 6"
_MODEL_ALIASES = {"بودز": "buds", "بودس": "buds", "نوت": "note", "جالاكسي": "galaxy",
                  "ايفون": "iphone", "ايباد": "ipad", "سلسله": "series",
                  "سلسلة": "series", "ريدمي": "redmi", "هواوي": "huawei",
                  "سامسونج": "samsung", "لينوفو": "lenovo", "شارب": "sharp",
                  "بلايستيشن": "playstation", "سوني": "sony", "فيليبس": "philips"}

# كلمات لا تصنع موديلاً لو جاء بعدها رقم (مواصفات/وصف عام)
_NOT_MODEL_WORD = {
    "سماعات", "سماعه", "موبايل", "لابتوب", "شاشه", "تلفزيون", "غساله", "ثلاجه",
    "تكييف", "مكنسه", "كهربائيه", "قلايه", "هوائيه", "ساعه", "ذكيه", "جديد",
    "اصلي", "بلوتوث", "bluetooth", "wifi", "usb", "hdmi", "ضمان", "سنوات",
    "سنه", "رام", "ram", "ذاكره", "تخزين", "بطاريه", "battery", "كاميرا",
    "camera", "معالج", "processor", "جيل", "generation", "gen", "عدد",
    "قطع", "قطعه", "لتر", "واط", "كيلو", "بوصه", "جيجا", "ميجا", "هرتز",
    "حصان", "قدم", "متر", "سم", "مم", "شهور", "شهر", "ايام", "يوم", "ساعه",
    "دقيقه", "ثانيه", "واي", "فاي", "شبكه", "شريحه", "خط", "نواه", "انويه",
}
_UNIT_AFTER_NUM = {"بوصه", "inch", "inches", "جيجا", "gb", "tb", "واط", "w",
                   "لتر", "l", "كيلو", "kg", "سم", "cm", "مم", "mm", "هرتز",
                   "hz", "ميجا", "mp", "مللي", "ml", "حصان", "قدم", "متر",
                   "mah", "امبير", "فولت", "v", "سنه", "سنوات", "شهور"}
_SPEC_CODE_SUFFIX = {"gb", "tb", "mah", "mp", "hz", "kg", "ml", "cm", "mm",
                     "w", "v", "l", "inch"}


_COMBO_WORDS = set(BRANDS) | {"galaxy", "iphone", "ipad", "buds", "note",
                              "playstation", "series", "freebuds", "airpods"}


def _combos_conflict(combos_a, combos_b):
    """تعارض تركيبات فقط عند نفس الكلمة برقم/كود مختلف (buds6/buds5)،
    لا لمجرد اختلاف تركيبات جانبية (sharp65 مقابل receiverfl6)."""
    def by_word(combos):
        out = {}
        for c in combos:
            m = re.match(r"([a-z]+)(.*)", c)
            if m:
                out.setdefault(m.group(1), set()).add(m.group(2))
        return out
    a, b = by_word(combos_a), by_word(combos_b)
    return any(w in b and not (a[w] & b[w]) for w in a)


def _canon_words(text):
    s = (text or "").translate(AR_DIGITS)
    words = norm(s).split()
    return [_MODEL_ALIASES.get(w, w) for w in words]


def model_signature(text):
    """بصمة موديل: أكواد حرف+رقم (a56, hd9252, sl2) وتركيبات كلمة+رقم
    (buds6, slim3, core5). الرقم المفرد بعد كلمة موديل يدخل، فـBuds 6
    غير Buds 5، وPlay غير Active من variant_words."""
    words = _canon_words(text)
    codes, combos = set(), set()
    for i, w in enumerate(words):
        if re.fullmatch(r"[a-z]{1,}\d+[a-z0-9]*|\d+[a-z]+[a-z0-9]*", w):
            suffix = re.sub(r"^\d+", "", w)
            prefix = re.sub(r"\d.*$", "", w)
            if suffix in _SPEC_CODE_SUFFIX or prefix in _SPEC_CODE_SUFFIX:
                continue
            # مواصفات عرض/شبكة ليست موديلاً: 4K مشتركة بين كل الشاشات
            # وكانت تصنع «نفس المنتج» زوراً (شارب أمازون = نون العام).
            if w in ("5g", "4g", "3g", "4k", "8k", "2k", "1080p", "720p",
                     "480p", "1440p", "2160p", "uhd", "fhd", "qhd", "oled",
                     "qled", "led", "lcd", "hdr", "smart"):
                continue
            codes.add(w)
            if i and words[i - 1] in _COMBO_WORDS:
                combos.add(words[i - 1] + w)
        if i + 1 < len(words) and re.fullmatch(r"\d+(?:\.\d+)?", words[i + 1]):
            num = words[i + 1]
            nxt = words[i + 2] if i + 2 < len(words) else ""
            if (len(w) >= 3 and w not in _NOT_MODEL_WORD and w not in COLORS
                    and nxt not in _UNIT_AFTER_NUM
                    and float(num) < 1000 and not (2020 <= float(num) <= 2035)):
                combos.add(w + num.rstrip("0").rstrip(".") if "." in num else w + num)
    return codes, combos


def _capacity_numbers(text):
    """سعة معلنة بنوعها: storage:512 وram:12.

    التمييز مهم: «12 جيجا رام» رام فقط وليست تخزيناً، و«512 جيجابايت»
    تخزين. اختلاف النوع نفسه المعلن يعني نسخة مختلفة.
    """
    raw = (text or "").translate(AR_DIGITS).lower()
    out = set()

    # صيغة الموبايلات «8/256» أو «256/8»: الصغير رام والكبير تخزين.
    # تُحذف العبارة بعد قراءتها حتى لا تُقرأ «8 جيجا» تخزيناً ثانياً.
    def _slash_pair(m):
        a, b = int(m.group(1)), int(m.group(2))
        if min(a, b) <= 24 and max(a, b) >= 32:
            out.add(f"ram:{min(a, b)}")
            out.add(f"storage:{max(a, b)}")
            return " "
        return m.group(0)

    raw = re.sub(r"(\d+)\s*/\s*(\d+)", _slash_pair, raw)
    s = norm(raw)

    # الرام أولاً، ثم نحذف عباراته حتى لا تُقرأ أرقامه تخزيناً.
    ram_patterns = [
        # الحارس يمنع «256GB RAM 8GB» راماً، ويسمح بـ«8GB RAM 4G».
        r"(?<![a-z0-9])(\d+)\s*(?:gb|جيجابايت|جيجا\s*بايت|جيجا)?\s*(?:رام|ram)\b(?!\s*\d+\s*(?:gb|جيجابايت|جيجا))",
        r"(?:رام|ram)\s*(\d+)(?:\s*(?:gb|جيجابايت|جيجا\s*بايت|جيجا))?\b",
    ]
    for pat in ram_patterns:
        def _ram_sub(m, _s=s):
            # «Core 5 رام 8»: الرقم قبل رام هنا معالج، والرام هو 8 بعدها،
            # فلا تُحذف العبارة حتى يلتقطها النمط التالي.
            before = _s[:m.start()].split()
            if before and before[-1] in ("core", "ultra", "ryzen", "معالج"):
                return m.group(0)
            out.add(f"ram:{int(m.group(1))}")
            return " "
        s = re.sub(pat, _ram_sub, s)

    # تخزين معلن بلفظه، حتى لو بلا وحدة بعده.
    for i, pat in enumerate((r"(?:ذاكره|تخزين|storage|rom)\s*(\d+)",
                             r"(?<![a-z0-9])(\d+)\s*(?:ذاكره|تخزين|storage|rom)\b")):
        for m in re.finditer(pat, s):
            # «Core 5 تخزين 512»: الخمسة معالج لا تخزين.
            before = s[:m.start()].split()
            if i == 1 and before and before[-1] in ("core", "ultra", "ryzen", "معالج"):
                continue
            out.add(f"storage:{int(m.group(1))}")

    # وحدة التخزين نفسها، ومنها «جيجابايت» الملزوقة.
    for m in re.finditer(r"(?<![a-z0-9])(\d+)\s*(?:gb|جيجابايت|جيجا\s*بايت|جيجا)\b", s):
        out.add(f"storage:{int(m.group(1))}")
    for m in re.finditer(r"(?<![a-z0-9])(\d+(?:\.\d+)?)\s*(?:tb|تيرابايت|تيرا\s*بايت|تيرا)\b", s):
        out.add(f"storage:{int(float(m.group(1)) * 1024)}")
    return out


def _caps_by_type(caps):
    out = {}
    for c in caps:
        kind, _, val = c.partition(":")
        out.setdefault(kind, set()).add(val)
    return out


def _caps_conflict(caps_a, caps_b):
    """تعارض صريح: نفس النوع (تخزين/رام) بقيم مختلفة."""
    a, b = _caps_by_type(caps_a), _caps_by_type(caps_b)
    return any(kind in b and not (a[kind] & b[kind]) for kind in a)


def _item_caps(item):
    """سعة العنوان والرابط معاً؛ تعارضهما يعني بيانات متناقضة."""
    title_caps = _capacity_numbers(item.get("title", ""))
    url_caps = _capacity_numbers((item.get("url") or "").replace("-", " ").replace("_", " "))
    return title_caps, url_caps, title_caps | url_caps


def _network_words(text):
    s = norm((text or "").translate(AR_DIGITS))
    out = set()
    if re.search(r"\b5g\b|الجيل الخامس|جيل خامس", s):
        out.add("5g")
    if re.search(r"\b4g\b|\blte\b|الجيل الرابع|جيل رابع", s):
        out.add("4g")
    return out


def _query_variants(q):
    """صيغ بحث بديلة: «256/8» تكسر بحث راية، والعربي وحده يفشل في نون."""
    no_slash = re.sub(r"(\d+)\s*/\s*(\d+)", r"\1GB \2GB RAM", q)
    # الصيغة بلا شرطة أولاً: «256/8» تعلّق بحث راية وتفشل في نون.
    out = [no_slash, q] if no_slash != q else [q]
    codes, _ = model_signature(q)
    brands = brand_words(q)
    caps = _caps_by_type(_capacity_numbers(q))
    if codes:
        base = " ".join(sorted(brands) + sorted(codes))
        if caps.get("storage"):
            base += " " + sorted(caps["storage"])[0] + "GB"
        if caps.get("ram"):
            base += " " + sorted(caps["ram"])[0] + "GB RAM"
        out.append(base)
        out.append(" ".join(sorted(brands) + sorted(codes)))
    seen, uniq = set(), []
    for v in out:
        v = re.sub(r"\s+", " ", v).strip()
        if v and v.lower() not in seen:
            seen.add(v.lower()); uniq.append(v)
    return uniq[:3]


def _has_exact_match(q, items):
    q_codes, _ = model_signature(q)
    q_caps = _capacity_numbers(q)
    for it in items:
        tc, uc, caps = _item_caps(it)
        if _caps_conflict(tc, uc) or _caps_conflict(q_caps, caps):
            continue
        codes, _ = model_signature(it["title"])
        if q_codes and not _codes_compatible(q_codes, codes):
            continue
        if q_caps and not q_caps <= caps:
            continue
        return True
    return False


def _screen_size(text):
    s = norm((text or "").translate(AR_DIGITS))
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:بوصه|inch|inches)\b", s)
    return float(m.group(1)) if m else None


def _strong_codes(codes):
    """أكواد موديل كاملة مميزة (c65fj16ex, ua55u8000h, h65k85gux).
    الأكواد القصيرة/السلسلة (fl6, 4t) لا تثبت نفس الموديل وحدها."""
    return {c for c in codes if len(c) >= 5 and any(ch.isdigit() for ch in c)
            and any(ch.isalpha() for ch in c)}


def same_product(title_a, title_b, url_a="", url_b=""):
    """نفس المنتج فعلاً؟ قاعدة صارمة لبوست «أرخص سعر» التلقائي فقط:
    ماركة متوافقة + نفس النسخة (Play غير Active) + لون متوافق +
    بصمة موديل مشتركة بلا تعارض. عنوانان بلا بصمة موديل لا يُقارنان
    تلقائياً أبداً — التخطي أأمن من بوست غلط (درس 17/12: Buds 6 Play
    اتقارنت بـBuds 6 Active وبـHuawei FreeBuds Neo فطلع «وفّر» غلط)."""
    # كلمات رابط المنتج تكشف النسخة/الماركة أحياناً والعنوان لا يذكرها
    extra_a = re.sub(r"[^a-zA-Z]+", " ", url_a or "")
    extra_b = re.sub(r"[^a-zA-Z]+", " ", url_b or "")
    ba, bb = brand_words(title_a + " " + extra_a), brand_words(title_b + " " + extra_b)
    # البراند لازم يظهر في الطرفين ويتطابق؛ عنوان عام بلا براند
    # (نون: 65-inch 4K Smart LED TV) لا يدخل مقارنة مؤكدة أبداً.
    if not ba or not bb or not (ba & bb):
        return False
    if variant_words(title_a + " " + extra_a) != variant_words(title_b + " " + extra_b):
        return False
    ca, cb = color_words(title_a), color_words(title_b)
    if ca and cb and not (ca & cb):
        return False
    net_a = _network_words(title_a + " " + extra_a)
    net_b = _network_words(title_b + " " + extra_b)
    if net_a and net_b and not (net_a & net_b):
        return False
    tc_a, uc_a, cap_a = _item_caps({"title": title_a, "url": url_a})
    tc_b, uc_b, cap_b = _item_caps({"title": title_b, "url": url_b})
    if _caps_conflict(tc_a, uc_a) or _caps_conflict(tc_b, uc_b):
        return False
    if _caps_conflict(cap_a, cap_b):
        return False
    sa, sb = _screen_size(title_a), _screen_size(title_b)
    if sa and sb and abs(sa - sb) > 0.25:
        return False
    codes_a, combos_a = model_signature(title_a)
    codes_b, combos_b = model_signature(title_b)
    strong_a, strong_b = _strong_codes(codes_a), _strong_codes(codes_b)
    if strong_a or strong_b:
        # موديل كامل في أي طرف: لازم الطرف التاني يذكر نفس الموديل
        # الكامل متوافقاً، وأي موديل كامل مختلف (FJ16EX مقابل DL6EX)
        # يخرج من المقارنة المؤكدة إلى النتائج القريبة.
        if not strong_a or not strong_b:
            return False
        if not _codes_compatible(strong_a, strong_b):
            return False
        return True
    if _combos_conflict(combos_a, combos_b):
        return False
    # كود موديل مشترك (a17) مع براند وسعة وشبكة متوافقة يكفي، حتى لو
    # صياغة التركيبات اختلفت (galaxya17 مقابل a17256).
    if codes_a & codes_b and cap_a == cap_b:
        return True
    # بلا موديل كامل: سعة ناقصة في طرف (تخزين بلا رام) لا تؤكد نفس النسخة.
    if (cap_a or cap_b) and cap_a != cap_b:
        return False
    return bool(combos_a & combos_b)

def fmt(v):
    if v is None:
        return "—"
    return f"{int(v):,} جنيه" if v == int(v) else f"{v:,.2f} جنيه"


def short(t, n=80):
    t = re.sub(r"\s+", " ", t or "").strip()
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


# ---------------------------------------------------------------- stores
def search_amazon(q):
    if not ds.enabled():
        raise RuntimeError("CREATORS_ID/SECRET not set")
    body = {
        "partnerTag": ds.PARTNER_TAG,
        "keywords": q,
        "marketplace": ds.MARKETPLACE,
        "itemCount": 10,
        "resources": [
            "images.primary.large",
            "itemInfo.title",
            "offersV2.listings.price",
            "offersV2.listings.availability",
            "offersV2.listings.isBuyBoxWinner",
            "customerReviews.starRating",
        ],
    }
    headers = {
        "Authorization": f"Bearer {ds.get_token()}",
        "Content-Type": "application/json",
        "x-marketplace": ds.MARKETPLACE,
    }
    if ds._lang["on"] and ds.LANG:
        body["languagesOfPreference"] = [ds.LANG]
    r = requests.post(ds.API_URL, json=body, headers=headers, timeout=40)
    if r.status_code != 200 and "languagesOfPreference" in body and "lang" in r.text.lower():
        body.pop("languagesOfPreference", None)
        r = requests.post(ds.API_URL, json=body, headers=headers, timeout=40)
    if r.status_code != 200 and "customerReviews" in r.text:
        body["resources"] = [x for x in body["resources"] if "customerReviews" not in x]
        r = requests.post(ds.API_URL, json=body, headers=headers, timeout=40)
    if r.status_code != 200:
        raise RuntimeError(f"amazon status {r.status_code}: {r.text[:150]}")
    out = []
    for it in ((r.json().get("searchResult") or {}).get("items") or []):
        try:
            listings = (it.get("offersV2") or {}).get("listings") or []
            if not listings:
                continue
            lst = next((x for x in listings if x.get("isBuyBoxWinner")), listings[0])
            av = (lst.get("availability") or {}).get("type")
            if av and av != "IN_STOCK":
                continue
            po = lst.get("price") or {}
            price = (po.get("money") or {}).get("amount")
            basis = ((po.get("savingBasis") or {}).get("money") or {}).get("amount")
            title = ((it.get("itemInfo") or {}).get("title") or {}).get("displayValue")
            if not price or not title:
                continue
            price = float(price)
            old = float(basis) if basis and float(basis) > price else None
            img = (((it.get("images") or {}).get("primary") or {}).get("large") or {}).get("url")
            rating = ((it.get("customerReviews") or {}).get("starRating") or {}).get("value")
            out.append({
                "title": title, "price": price, "old": old, "image": img,
                "rating": float(rating) if rating else None,
                "url": f"https://www.amazon.eg/dp/{it['asin']}?tag={MY_TAG}",
            })
        except Exception as e:
            log.warning("amazon parse item: %s", type(e).__name__)
    return out


def search_jumia(q):
    url = "https://www.jumia.com.eg/catalog/?q=" + quote(q)
    r = requests.get(url, headers=BROWSER, timeout=30)
    if r.status_code != 200:
        dump_debug("jumia", r.text)
        raise RuntimeError(f"jumia status {r.status_code}")
    body = r.text
    out = []
    for blk in re.findall(r"<article[^>]*class=\"[^\"]*\bprd\b[^\"]*\"[^>]*>(.*?)</article>", body, re.S):
        try:
            m = re.search(r"<a[^>]+href=\"([^\"]+)\"[^>]*class=\"core\"", blk) or re.search(r"<a[^>]+href=\"(/ar/[^\"]+\.html)\"", blk)
            href = m.group(1) if m else None
            m = re.search(r"class=\"name\"[^>]*>(.*?)</h3>", blk, re.S) or re.search(r"data-gtm-name=\"([^\"]+)\"", blk) or re.search(r"<img[^>]+alt=\"([^\"]+)\"", blk)
            title = clean(m.group(1)) if m else None
            m = re.search(r"class=\"[^\"]*\bprc\b[^\"]*\"[^>]*>(.*?)</div>", blk, re.S)
            price = num(clean(m.group(1))) if m else None
            m = re.search(r"class=\"[^\"]*\bold\b[^\"]*\"[^>]*>(.*?)</div>", blk, re.S)
            old = num(clean(m.group(1))) if m else None
            m = re.search(r"data-src=\"(https?://[^\"]+)\"", blk) or re.search(r"<img[^>]+src=\"(https?://[^\"]+)\"", blk)
            img = m.group(1) if m else None
            m = re.search(r"class=\"stars[^\"]*\"[^>]*>\s*([\d.]+)", blk)
            rating = float(m.group(1)) if m else None
            if not (href and title and price):
                continue
            if href.startswith("/"):
                href = "https://www.jumia.com.eg" + href
            href = href.split("#")[0]
            out.append({"title": title, "price": price, "old": old if old and old > price else None,
                        "image": img, "rating": rating, "url": href})
        except Exception as e:
            log.warning("jumia parse item: %s", type(e).__name__)
    if not out:
        dump_debug("jumia", body)
    return out


def _walk(o, found):
    if isinstance(o, dict):
        if "sku" in o and "name" in o and any(k in o for k in ("sale_price", "price")):
            found.append(o)
        else:
            for v in o.values():
                _walk(v, found)
    elif isinstance(o, list):
        for v in o:
            _walk(v, found)


def search_noon(q):
    from curl_cffi import requests as cr
    out, seen = [], set()
    last_err = None
    for variant in _query_variants(q):
        for _attempt in range(2):
            try:
                r = cr.get("https://www.noon.com/_vs/nc/mp-customer-catalog-api/api/v3/search",
                           params={"q": variant},
                           headers={"Accept": "application/json", "x-locale": "en-eg", "x-mp-country": "eg"},
                           impersonate="chrome", timeout=12)
                if r.status_code != 200:
                    raise RuntimeError(f"noon status {r.status_code}")
                hits = r.json().get("hits") or []
                break
            except Exception as e:
                last_err = e
                hits = None
        if hits is None:
            continue
        for h in hits:
            try:
                price = num(h.get("sale_price")) or num(h.get("price"))
                old = num(h.get("price")) if h.get("sale_price") else None
                sku = h.get("sku")
                if not (price and sku and h.get("name")) or sku in seen:
                    continue
                seen.add(sku)
                slug = h.get("url") or ""
                link = f"https://www.noon.com/egypt-ar/{slug}/{sku}/p/" if slug else f"https://www.noon.com/egypt-ar/{sku}/p/"
                img = h.get("image_url") or (f"https://f.nooncdn.com/p/{h['image_key']}.jpg" if h.get("image_key") else None)
                rt = h.get("product_rating")
                rating = num(rt.get("value")) if isinstance(rt, dict) else num(rt)
                out.append({"title": h["name"], "price": price, "old": old if old and old > price else None,
                            "image": img, "rating": rating, "url": link})
            except Exception as e:
                log.warning("noon parse item: %s", type(e).__name__)
        if _has_exact_match(q, out):
            break
    if not out and last_err is not None:
        raise last_err
    return out


def search_btech(q):
    from curl_cffi import requests as cr
    out, seen = [], set()
    last_err = None
    for variant in _query_variants(q):
        try:
            r = cr.get("https://btech.com/ar/s?q=" + quote(variant), impersonate="chrome", timeout=30)
        except Exception as e:
            last_err = e
            continue
        u = r.text.replace('\\"', '"')
        for m in re.finditer(r'"sku":"[^"]+","name":"([^"]+)","brand":"[^"]*","thumbnail_url":"([^"]*)","price":\{"final_price":([\d.]+)[^}]*?"base_price":([\d.]+)', u):
            # slug الصحيح بعد مصفوفة variants ويلحقه price_drop_amount؛
            # أول slug بعد السعر يخص نسخة أخرى (درس A17: عنوان 256/8 ورابط 128/6).
            slug_m = re.search(r'"slug":"([^"]+)","price_drop_amount"', u[m.end():m.end()+9000])
            slug = slug_m.group(1) if slug_m else None
            url = "https://btech.com/ar/p/" + slug if slug else "https://btech.com/ar/s?q=" + quote(variant)
            if url in seen:
                continue
            seen.add(url)
            price, old = float(m.group(3)), float(m.group(4))
            out.append({"title": m.group(1), "price": price, "old": old if old > price else None,
                        "image": "https://media.btech.com/catalogs/" + m.group(2) if m.group(2) else None,
                        "rating": None, "url": url})
        if _has_exact_match(q, out):
            break
    if not out and last_err is not None:
        raise last_err
    return out


def search_dream(q):
    from curl_cffi import requests as cr
    r = cr.get("https://dream2000.com/search", params={"q": q}, impersonate="chrome", timeout=30)
    out, seen = [], set()
    for m in re.finditer(r'x-labels-data="\s*(\{.*?\})\s*"', r.text, re.S):
        try:
            d = json.loads(html.unescape(m.group(1)))
        except Exception:
            continue
        hrefs = re.findall(r'href="(/products/[^"?]+)"', r.text[max(0, m.start()-2000):m.start()])
        link = hrefs[-1] if hrefs else None
        if not link or link in seen:
            continue
        seen.add(link)
        img = re.search(r'<img[^>]+src="([^"]+)"', r.text[m.end():m.end()+3000])
        price, old = d["price"]/100, (d.get("compare_at_price") or 0)/100
        out.append({"title": d["title"].strip(), "price": price, "old": old if old > price else None,
                    "image": ("https:" + img.group(1)) if img and img.group(1).startswith("//") else (img.group(1) if img else None),
                    "rating": None, "url": "https://dream2000.com" + link})
    return out


def search_2b(q):
    from curl_cffi import requests as cr
    r = cr.get("https://2b.com.eg/catalogsearch/result/", params={"q": q}, impersonate="chrome", timeout=30)
    out = []
    for blk in re.split(r'class="item product product-item"', r.text)[1:]:
        try:
            m = re.search(r'class="product name product-item-name"[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', blk, re.S)
            if not m:
                continue
            href, title = m.group(1), clean(m.group(2))
            prices = [num(clean(x)) for x in re.findall(r'data-price-amount="([\d.]+)"', blk)]
            prices = [x for x in prices if x]
            if not prices:
                continue
            price = min(prices); old = max(prices) if max(prices) > price else None
            img = re.search(r'<img[^>]+src="([^"]+)"', blk)
            out.append({"title": title, "price": price, "old": old,
                        "image": img.group(1) if img else None, "rating": None, "url": href})
        except Exception as e:
            log.warning("2b parse item: %s", type(e).__name__)
    return out


def search_raya(q):
    from curl_cffi import requests as cr
    out, seen = [], set()
    last_err = None
    for variant in _query_variants(q):
        text = None
        for _attempt in range(2):
            try:
                r = cr.get("https://www.rayashop.com/ar/search/" + quote(variant, safe=""),
                           impersonate="chrome", timeout=15)
                if r.status_code != 200:
                    raise RuntimeError(f"raya status {r.status_code}")
                text = r.text
                break
            except Exception as e:
                last_err = e
        if text is None:
            continue
        for m in re.finditer(
                r'<a href="(/ar/[^"]+)"[^>]*>\s*(?:<!--\[-->)?'
                r'<p class="ProductCardPlpGrid__Name[^"]*"[^>]*>(.*?)</p>',
                text, re.S):
            try:
                href, title = html.unescape(m.group(1)), clean(m.group(2))
                if href in seen:
                    continue
                seg = text[m.end():m.end() + 2500]
                pm = re.search(r'ProductCardPlpGrid__Price.*?text-lg font-bold[^>]*>\s*([\d,]+(?:\.\d+)?)',
                               seg, re.S)
                price = num(pm.group(1)) if pm else None
                if not (title and price):
                    continue
                seen.add(href)
                om = re.search(r'line-through[^>]*>\s*([\d,]+(?:\.\d+)?)', seg)
                old = num(om.group(1)) if om else None
                imgs = re.findall(
                    r'<img src="(https://prod-fastly\.rayashop\.com/[^"]+)"'
                    r'[^>]*class="ProductCardPlpGrid__Thumb', text[:m.start()])
                out.append({"title": title, "price": price,
                            "old": old if old and old > price else None,
                            "image": imgs[-1] if imgs else None, "rating": None,
                            "url": "https://www.rayashop.com" + href.split("?")[0]})
            except Exception as e:
                log.warning("raya parse item: %s", type(e).__name__)
        if _has_exact_match(q, out):
            break
    if not out and last_err is not None:
        raise last_err
    return out


def search_homezmart(q):
    from curl_cffi import requests as cr
    r = cr.get("https://homzmart.com/search", params={"search": q},
               impersonate="chrome", timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"homezmart status {r.status_code}")
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
        items = data["props"]["pageProps"]["initialData"]["products"]["items"]
    except Exception:
        return []
    out, seen = [], set()
    for it in items:
        try:
            if it.get("stock_status") and it["stock_status"] != "IN_STOCK":
                continue
            sku = it.get("sku")
            title = (it.get("name") or "").strip()
            mp = ((it.get("price_range") or {}).get("minimum_price") or {})
            price = num(((mp.get("final_price") or {}).get("value")))
            old = num(((mp.get("regular_price") or {}).get("value")))
            url_key = it.get("url_key")
            if not (sku and title and price and url_key) or sku in seen:
                continue
            seen.add(sku)
            url = "https://homzmart.com/p/" + url_key
            if it.get("child_url_key"):
                url += "?v=" + it["child_url_key"]
            rating = num(it.get("rating_summary"))
            out.append({"title": title, "price": price,
                        "old": old if old and old > price else None,
                        "image": (it.get("image") or {}).get("url"),
                        "rating": rating if rating and rating <= 5 else None,
                        "url": url})
        except Exception as e:
            log.warning("homezmart parse item: %s", type(e).__name__)
    return out


def search_dubai(q):
    from curl_cffi import requests as cr
    r = cr.get("https://dubaiphone.net/search", params={"q": q}, impersonate="chrome", timeout=30)
    u = r.text.replace('\\"', '"')
    out, seen = [], set()
    for m in re.finditer(r'"slug":"([^"]+)","title":"([^"]+)","image":"([^"]*)","price":\{"current":([\d.]+)(?:,"original":([\d.]+))?', u):
        slug = m.group(1)
        if slug in seen:
            continue
        seen.add(slug)
        price = float(m.group(4)); old = float(m.group(5)) if m.group(5) else None
        out.append({"title": m.group(2), "price": price, "old": old if old and old > price else None,
                    "image": m.group(3) or None, "rating": None,
                    "url": "https://www.dubaiphone.net/en/shop/" + slug})
    return out


# لإضافة موقع جديد: ضيف سطر هنا ودالة بحث بنفس الشكل (ترجع قايمة dict: title, price, old, image, rating, url)
STORES = [
    {"key": "amazon", "name": "أمازون", "emoji": "🟠", "fn": search_amazon, "on": True},
    {"key": "noon", "name": "نون", "emoji": "🟡", "fn": search_noon, "on": True},
    {"key": "jumia", "name": "جوميا", "emoji": "🟣", "fn": search_jumia, "on": True},
    {"key": "btech", "name": "بي تك", "emoji": "🔵", "fn": search_btech, "on": True},
    {"key": "dream", "name": "دريم 2000", "emoji": "🟢", "fn": search_dream, "on": True},
    {"key": "2b", "name": "تو بي", "emoji": "🟠", "fn": search_2b, "on": True},
    {"key": "raya", "name": "راية", "emoji": "🔴", "fn": search_raya, "on": True},
    {"key": "homezmart", "name": "هومزمارت", "emoji": "🟤", "fn": search_homezmart, "on": True},
    {"key": "dubai", "name": "دبي فون", "emoji": "🔴", "fn": search_dubai, "on": False}  # بحثها مش بيفلتر بالكلمة لسه,
]
ACTIVE = [x for x in STORES if x.get("on")]


# ---------------------------------------------------------------- search + matching
# مجموعات إكسسوارات/قطع غيار: تُستبعد من المؤكدة والقريبة عند بحث
# جهاز رئيسي، وتُسمح فقط لو طلبها الاستعلام صراحة بأي صيغة منها.
_ACCESSORY_GROUPS = [
    # حامل / قاعدة / تثبيت حائط
    ["حامل", "حامل حائط", "قاعده", "قاعدة", "ستاند", "تثبيت حائط",
     "wall mount", "tv mount", "mount", "holder", "stand", "bracket",
     "mounting"],
    # ريموت
    ["ريموت", "ريموت بديل", "remote", "remote control", "replacement remote"],
    # كابل / وصلة / محول
    ["كابل", "وصله", "وصلة", "محول", "cable", "adapter", "connector"],
    # جراب / غطاء / حافظة
    ["جراب", "كفر", "غطاء", "حافظه", "حافظة", "case", "cover", "pouch",
     "sleeve"],
    # واقي / اسكرينة
    ["واقي", "اسكرينه", "اسكرينة", "سكرين", "protector", "tempered",
     "screen protector"],
    # شاحن / باور بانك
    ["شاحن", "charger", "power bank", "باور بانك", "باور بنك"],
    # بطارية بديلة
    ["بطاريه بديله", "بطارية بديلة", "بطاريه احتياطيه", "بطارية احتياطية",
     "replacement battery", "spare battery"],
    # قطع غيار / بدائل
    ["قطع غيار", "spare part", "spare parts", "شاشه بديله", "شاشة بديلة",
     "replacement screen", "لوحه مفاتيح بديله", "لوحة مفاتيح بديلة",
     "replacement keyboard"],
    # متوافق مع (عنوان إكسسوار لجهاز آخر)
    ["متوافق مع", "compatible with", "compatible for"],
    # حزام / سوار ساعة
    ["حزام ساعه", "حزام ساعة", "سوار ساعه", "سوار ساعة", "watch strap",
     "watch band"],
]


def _phrase_in(phrase, normed_text):
    """مطابقة عبارة بحدود كلمات (مع ال/وال/بال العربية) حتى لا تلتقط
    «mount» داخل كلمة أخرى ولا «حامل» داخل كلمة أطول."""
    pat = r"(?<!\w)(?:ال|وال|بال)?" + re.escape(norm(phrase)) + r"(?!\w)"
    return re.search(pat, normed_text) is not None


def is_accessory_title(query, title):
    """True لو العنوان إكسسوار والاستعلام لم يطلبه صراحة."""
    qn, tn = norm(query), norm(title)
    for group in _ACCESSORY_GROUPS:
        if any(_phrase_in(a, tn) for a in group):
            if any(_phrase_in(a, qn) for a in group):
                continue  # طلبها صراحة: مسموحة
            return True
    return False


def pick(query, items):
    """يرجع (أحسن نتيجة, ثقة, قايمة مرتبة).

    الثقة لا تعني مجرد تشابه كلمات: عند وجود موديل/نسخة/لون/سعة في
    البحث يجب ألا تتعارض النتيجة معها. الإكسسوارات وقطع الغيار تُستبعد
    من اختيار المنتج الكامل ما لم يطلبها المستخدم صراحة."""
    q_codes, q_combos = model_signature(query)
    q_nums = model_numbers(query)
    q_vars = variant_words(query)
    q_colors = color_words(query)
    q_caps = _capacity_numbers(query)
    q_screen = _screen_size(query)
    q_brands = brand_words(query)

    def adj(it):
        sc = score(query, it["title"])
        title = it["title"]
        codes, combos = model_signature(title)
        if q_codes and not _codes_compatible(q_codes, codes):
            sc *= 0.1
        if q_combos and combos and _combos_conflict(q_combos, combos):
            sc *= 0.15
        if q_nums and not q_nums <= model_numbers(title):
            sc *= 0.15
        if q_vars and q_vars != variant_words(title):
            sc *= 0.1
        colors = color_words(title)
        if q_colors and colors and not (q_colors & colors):
            sc *= 0.1
        tc, uc, caps = _item_caps(it)
        if _caps_conflict(tc, uc):
            sc *= 0.01
        if q_caps and _caps_conflict(q_caps, caps):
            sc *= 0.1
        elif q_caps and not q_caps <= caps:
            sc *= 0.5
        q_net, net = _network_words(query), _network_words(title + " " + (it.get("url") or ""))
        if q_net and net and not (q_net & net):
            sc *= 0.1
        screen = _screen_size(title)
        if q_screen and screen and abs(q_screen - screen) > 0.25:
            sc *= 0.1
        if q_brands and not (q_brands & brand_words(title)):
            sc *= 0.1
        return sc

    usable = [it for it in items if it.get("price") and it["price"] > 0
              and not is_accessory_title(query, it["title"])
              and not _caps_conflict(_item_caps(it)[0], _item_caps(it)[1])]
    scored = [(adj(it), it) for it in usable]
    if not scored:
        return None, False, []
    best = max(sc for sc, _ in scored)
    if best < 0.34:
        # نتيجة قريبة للعرض المنفصل فقط: براند مختلف/غائب أو موديل
        # مختلف لا يختفي من الرد، لكنه لا يدخل مقارنة مؤكدة أبداً.
        raw = [(score(query, it["title"]), it) for it in usable]
        raw_best, raw_top = max(raw, key=lambda p: (p[0], -p[1]["price"]))
        if raw_best >= 0.34:
            ordered = [it for _, it in sorted(raw, key=lambda p: (-p[0], p[1]["price"]))]
            return raw_top, False, ordered
        return None, False, []
    floor = max(best - 0.15, 0.34)
    band = [it for sc, it in scored if sc >= floor]
    if len(band) > 2:
        ps = sorted(it["price"] for it in band)
        med = ps[len(ps) // 2]
        keep = [it for it in band if it["price"] >= 0.25 * med]
        if keep:
            band = keep
    top = min(band, key=lambda x: x["price"])
    ordered = [it for _, it in sorted(scored, key=lambda p: (-p[0], p[1]["price"]))]
    top_score = adj(top)
    codes, combos = model_signature(top["title"])
    model_ok = (not q_codes or _codes_compatible(q_codes, codes)) and \
        not _combos_conflict(q_combos, combos)
    variant_ok = not q_vars or q_vars == variant_words(top["title"])
    colors = color_words(top["title"])
    color_ok = not q_colors or not colors or bool(q_colors & colors)
    caps = _item_caps(top)[2]
    # مؤكدة تعني السعة والرام المطلوبين ظاهرين ومتطابقين، لا ناقصين.
    cap_ok = not q_caps or q_caps <= caps
    brand_ok = not q_brands or bool(q_brands & brand_words(top["title"]))
    sure = top_score >= 0.6 and model_ok and variant_ok and color_ok and cap_ok and brand_ok
    return top, sure, ordered


def confirmed_group(query, results):
    """المقارنة المؤكدة: نفس البراند والموديل الكامل فقط.

    المرجع هو موديل الاستعلام إن وُجد، وإلا أول نتيجة واثقة تحمل
    براند الاستعلام وموديلاً كاملاً (أمازون شارب FJ16EX). ما عداها
    نتائج قريبة منفصلة بلا حساب توفير."""
    sure = [r for r in results if r["top"] and r["sure"]]
    if not sure:
        return []
    q_brands = brand_words(query)
    q_codes, _ = model_signature(query)
    q_strong = _strong_codes(q_codes)
    if q_strong:
        group = []
        for r in sure:
            codes, _ = model_signature(r["top"]["title"])
            if (not q_brands or q_brands & brand_words(r["top"]["title"])) \
                    and _codes_compatible(q_strong, _strong_codes(codes)):
                group.append(r)
        return sorted(group, key=lambda r: r["top"]["price"])
    anchor = None
    for r in sure:
        codes, combos = model_signature(r["top"]["title"])
        if q_brands and not (q_brands & brand_words(r["top"]["title"])):
            continue
        if _strong_codes(codes) or combos:
            anchor = r
            break
    if anchor is None:
        return []
    group = [r for r in sure
             if r is anchor or same_product(anchor["top"]["title"], r["top"]["title"],
                                            anchor["top"].get("url", ""),
                                            r["top"].get("url", ""))]
    prices = sorted(r["top"]["price"] for r in group)
    median = prices[len(prices) // 2]
    group = [r for r in group if 0.35 * median <= r["top"]["price"] <= 3 * median]
    return sorted(group, key=lambda r: r["top"]["price"])


def comparable(results, query=""):
    group = confirmed_group(query, results)
    return group if len(group) >= 2 else []


def _one_store(store, query):
    try:
        items = store["fn"](query)
        note(f"{store['key']}: '{query}' -> {len(items)} items")
        return {"store": store, "items": items, "error": None}
    except Exception as e:
        note(f"{store['key']}: '{query}' FAILED {type(e).__name__} {str(e)[:150]}")
        return {"store": store, "items": [], "error": f"{type(e).__name__}"}


async def search_all(query):
    async def run(store):
        try:
            return await asyncio.wait_for(asyncio.to_thread(_one_store, store, query), STORE_TIMEOUT)
        except asyncio.TimeoutError:
            note(f"{store['key']}: '{query}' TIMEOUT")
            return {"store": store, "items": [], "error": "timeout"}
    # كل المتاجر بالتوازي وبمهلة مستقلة؛ فشل/بطء محل لا يعطل الباقي.
    res = list(await asyncio.gather(*[run(s) for s in ACTIVE]))
    for r in res:
        r["top"], r["sure"], r["ordered"] = pick(query, r["items"])
    return res


_cache = {}


async def cached_search(query):
    key = " ".join(tokens(query))
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_SECONDS:
        return hit[1]
    res = await search_all(query)
    if any(r["items"] for r in res):
        _cache[key] = (time.time(), res)
        if len(_cache) > 300:
            _cache.pop(next(iter(_cache)))
    return res


# ---------------------------------------------------------------- rendering
RANKS = ["2️⃣", "3️⃣"]


def link(url, text):
    return f'<a href="{html.escape(url, quote=True)}">{html.escape(text)}</a>'


def price_line(it):
    if it.get("old") and it["old"] > it["price"]:
        pct = round((it["old"] - it["price"]) / it["old"] * 100)
        return f"💰 <b>{fmt(it['price'])}</b> (بدل <s>{fmt(it['old'])}</s> — خصم {pct}%)"
    return f"💰 السعر الحالي: <b>{fmt(it['price'])}</b>"


def alternatives(query, res, n=2):
    """اختيارات تانية غير أفضل نتيجة (من نفس المتجر)."""
    top = res["top"]
    out, seen = [], {norm(top["title"])[:40]}
    for it in res["ordered"]:
        if it is top or score(query, it["title"]) < 0.34:
            continue
        if not same_product(top["title"], it["title"], top.get("url", ""), it.get("url", "")):
            continue
        key = norm(it["title"])[:40]
        if key in seen:
            continue
        seen.add(key)
        out.append(it)
        if len(out) >= n:
            break
    return out


def render(query, results):
    """أمازون بس: أفضل نتيجة + اختيارين. لو متاجر تانية اتفعلت بنرجع لشكل المقارنة."""
    if len(results) != 1:
        return render_multi(query, results)
    res = results[0]
    top = res["top"]
    e = html.escape
    checked = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [f"🔎 <b>{e(short(query, 60))}</b>", f"🕒 آخر فحص: {checked}", "", "🥇 <b>أفضل نتيجة</b>", e(short(top["title"], 90)), price_line(top)]
    if top.get("rating"):
        lines.append(f"⭐ تقييم {top['rating']:.1f}")
    if not res["sure"]:
        lines.append("⚠️ ممكن مش نفس المنتج بالظبط، راجع الاسم")
    lines += ["", "🛒 اشتري من هنا:", html.escape(top["url"])]
    alts = alternatives(query, res)
    if alts:
        lines += ["", "— — — — —", "📋 <b>اختيارات تانية:</b>"]
        for i, it in enumerate(alts):
            lines.append(f"{RANKS[i]} {link(it['url'], short(it['title'], 55))} — {fmt(it['price'])}")
    lines += ["", "📢 المزيد من العروض يومياً: " + CHANNEL_URL]
    return "\n".join(lines)


def _nearby_ok(query, item):
    """نتيجة قريبة لا تضلل: نسخة سعة/رام مختلفة صراحة أو مجهولة
    السعة تُستبعد، وناقصة الرام فقط تظهر بتحذير."""
    tc, uc, caps = _item_caps(item)
    if _caps_conflict(tc, uc):
        return False
    q_caps = _capacity_numbers(query)
    if _caps_conflict(q_caps, caps):
        return False
    q_types = _caps_by_type(q_caps)
    types = _caps_by_type(caps)
    if "storage" in q_types and "storage" not in types:
        return False
    q_net = _network_words(query)
    net = _network_words(item["title"] + " " + (item.get("url") or ""))
    if q_net and net and not (q_net & net):
        return False
    return True


def _nearby_warning(query, item):
    q_types = _caps_by_type(_capacity_numbers(query))
    types = _caps_by_type(_item_caps(item)[2])
    missing = []
    if "storage" in q_types and "storage" not in types:
        missing.append("السعة")
    if "ram" in q_types and "ram" not in types:
        missing.append("الرام")
    if missing:
        return "⚠️ <b>" + " و".join(missing) + " مش ظاهر في العنوان — ممكن تكون نسخة مختلفة، اتأكد من صفحة المنتج قبل الشراء</b>"
    return None


def render_multi(query, results):
    e = html.escape
    checked = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [f"🔎 <b>نتيجة البحث:</b> {e(short(query, 60))}", f"🕒 آخر فحص: {checked}", ""]
    confirmed = confirmed_group(query, results)
    confirmed_ids = {id(r) for r in confirmed}
    nearby = [r for r in results if r["top"] and id(r) not in confirmed_ids
              and _nearby_ok(query, r["top"])]
    missing = [r for r in results if not r["top"]]

    def block(r, warn=False):
        st, top = r["store"], r["top"]
        out = [f"{st['emoji']} <b>{st['name']}</b>", e(short(top["title"], 70))]
        if warn:
            w = _nearby_warning(query, top)
            if w:
                out.append(w)
        price = f"💰 <b>{fmt(top['price'])}</b>"
        if top.get("old") and top["old"] > top["price"]:
            pct = round((top["old"] - top["price"]) / top["old"] * 100)
            price += f" (بدل <s>{fmt(top['old'])}</s> — خصم {pct}%)"
        out.append(price)
        if top.get("rating"):
            out.append(f"⭐ {top['rating']:.1f}")
        label = "🛒 اشتري من هنا:" if st["key"] == "amazon" else "🔗 صفحة المنتج:"
        out.append(f"{label} {top['url']}")
        out.append("")
        return out

    if confirmed:
        lines.append("✅ <b>مقارنة مؤكدة — نفس البراند والموديل:</b>")
        lines.append("")
        for r in confirmed:
            lines += block(r)
        if len(confirmed) >= 2:
            a, b = confirmed[0], confirmed[1]
            diff = b["top"]["price"] - a["top"]["price"]
            if diff > 0:
                lines.append(f"🏆 <b>الأرخص: {a['store']['name']}</b>، أرخص من {b['store']['name']} بـ {fmt(diff)}")
            else:
                lines.append(f"🏆 السعر متساوي تقريباً بين {a['store']['name']} و{b['store']['name']}")
            lines.append("")
        else:
            lines.append(f"النتيجة المؤكدة من {confirmed[0]['store']['name']} بس، ومفيش متجر تاني عنده نفس الموديل بالظبط، فمش هحسب توفير.")
            lines.append("")
    else:
        lines.append("⚠️ مفيش مقارنة مؤكدة لنفس البراند والموديل، فمش هحسب توفير.")
        lines.append("")
    if nearby:
        lines.append("📋 <b>نتائج قريبة — مش نفس الموديل، بلا حساب توفير:</b>")
        lines.append("")
        for r in nearby:
            lines += block(r, warn=True)
    for r in missing:
        st = r["store"]
        why = "مقدرتش أوصل للموقع دلوقتي" if r["error"] else "مفيش نتيجة مطابقة"
        lines += [f"{st['emoji']} <b>{st['name']}</b>", f"— {why}", ""]
    lines += ["📢 قناة عروض وخصومات: " + CHANNEL_URL]
    return "\n".join(lines)


def best_image(results):
    for pref in ("amazon", "noon", "jumia"):
        for r in results:
            if r["store"]["key"] == pref and r["top"] and r["top"].get("image") and r["sure"]:
                return r["top"]["image"]
    return None


def render_more(query, results):
    e = html.escape
    lines = [f"📋 <b>نتائج أكتر:</b> {e(short(query, 60))}", ""]
    for r in results:
        if len(results) > 1:
            lines.append(f"{r['store']['emoji']} <b>{r['store']['name']}</b>")
        if not r["ordered"]:
            lines += ["— مفيش نتايج", ""]
            continue
        for it in r["ordered"][:8]:
            lines.append(f"• {link(it['url'], short(it['title'], 60))}\n  {fmt(it['price'])}")
        lines.append("")
    return "\n".join(lines)[:4000]


# ---------------------------------------------------------------- votes (اقتراح المتاجر)
VOTES_FILE = os.path.join(BASE, "store_votes.json")
VOTE_STORES = ["نون", "جوميا", "كارفور", "بي تك", "رايه شوب"]


def load_votes():
    try:
        with open(VOTES_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_vote(uid, name):
    d = load_votes()
    d[str(uid)] = name
    try:
        with open(VOTES_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception as e:
        note(f"save vote failed: {type(e).__name__}")


def tally():
    cnt = {}
    for name in load_votes().values():
        cnt[name] = cnt.get(name, 0) + 1
    return sorted(cnt.items(), key=lambda kv: -kv[1])


def ranking_text(limit=3):
    rows = tally()[:limit]
    if not rows:
        return ""
    return "\n".join(f"{i}) {html.escape(n)} — {c} صوت" for i, (n, c) in enumerate(rows, 1))


def vote_kb():
    rows, row = [], []
    for i, n in enumerate(VOTE_STORES):
        row.append(InlineKeyboardButton(n, callback_data=f"v:{i}"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("✍️ متجر تاني", callback_data="vc")])
    return InlineKeyboardMarkup(rows)


VOTE_TEXT = "🏪 <b>أنهي متجر تحب نضيفه للبحث؟</b>\nاختار متجر واحد (وتقدر تغيّر اختيارك في أي وقت)."
VOTE_BTN = InlineKeyboardButton("🗳 صوّت على متجر جديد", callback_data="vote")


# ---------------------------------------------------------------- statistics (إحصائيات للمالك)
STATS_FILE = os.path.join(BASE, "search_stats.json")
REPORT_HOUR = 22   # التقرير اليومي الساعة كام (بتوقيت مصر)


def load_stats():
    try:
        with open(STATS_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            d = {}
    except Exception:
        d = {}
    for k in ("users", "daily", "queries", "blocked"):
        d.setdefault(k, {})
    d.setdefault("converted", [])
    return d


def save_stats(d):
    try:
        tmp = STATS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, STATS_FILE)
    except Exception as e:
        note(f"save stats failed: {type(e).__name__}")


def touch(user):
    """يسجل إن الشخص استخدم البوت النهارده (ويعرف لو جديد)."""
    try:
        if not user or user.id == OWNER_ID:
            return
        d = load_stats()
        uid, t = str(user.id), _today()
        u = d["users"].get(uid)
        if u is None:
            u = {"first": t, "searches": 0}
            d["users"][uid] = u
        u["name"] = (user.full_name or "")[:40]
        u["username"] = user.username or ""
        u["last"] = t
        day = d["daily"].setdefault(t, {"searches": 0, "active": []})
        if uid not in day["active"]:
            day["active"].append(uid)
        if len(d["daily"]) > 60:
            for old in sorted(d["daily"])[:-60]:
                d["daily"].pop(old, None)
        save_stats(d)
    except Exception as e:
        note(f"touch failed: {type(e).__name__}")


def record_blocked(uid):
    try:
        if uid == OWNER_ID:
            return
        d = load_stats()
        k = str(uid)
        if k not in d["blocked"] and k not in d["converted"]:
            d["blocked"][k] = _today()
            save_stats(d)
    except Exception as e:
        note(f"record_blocked failed: {type(e).__name__}")


def record_search(uid, query):
    try:
        if uid == OWNER_ID:
            return
        d = load_stats()
        k, t = str(uid), _today()
        u = d["users"].setdefault(k, {"first": t, "searches": 0})
        u["searches"] = u.get("searches", 0) + 1
        u["last"] = t
        day = d["daily"].setdefault(t, {"searches": 0, "active": []})
        day["searches"] = day.get("searches", 0) + 1
        if k not in day["active"]:
            day["active"].append(k)
        key = " ".join(tokens(query))[:60]
        if key:
            q = d["queries"].setdefault(key, {"q": query[:60], "n": 0})
            q["n"] += 1
            if len(d["queries"]) > 400:
                for kk, _ in sorted(d["queries"].items(), key=lambda kv: kv[1]["n"])[:100]:
                    d["queries"].pop(kk, None)
        if k in d["blocked"]:
            d["blocked"].pop(k, None)
            if k not in d["converted"]:
                d["converted"].append(k)
        save_stats(d)
    except Exception as e:
        note(f"record_search failed: {type(e).__name__}")


def disp(u):
    if u.get("username"):
        return "@" + u["username"]
    return u.get("name") or "مستخدم"


def _short_date(s):
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%d").strftime("%d/%m")
    except Exception:
        return s or "—"


def stats_text():
    d = load_stats()
    e = html.escape
    t = _today()
    users = d["users"]
    day = d["daily"].get(t, {"searches": 0, "active": []})
    active = [u for u in day.get("active", []) if u in users]
    new_today = [u for u in active if users[u].get("first") == t]
    old_today = len(active) - len(new_today)
    week = 0
    for i in range(7):
        dd = (datetime.date.today() - datetime.timedelta(days=i)).isoformat()
        week += d["daily"].get(dd, {}).get("searches", 0)
    total_searches = sum(u.get("searches", 0) for u in users.values())
    searchers = sum(1 for u in users.values() if u.get("searches", 0) > 0)
    lines = [
        "📊 <b>إحصائيات محرك البحث</b>", "",
        f"👥 إجمالي المستخدمين: <b>{len(users):,}</b> (بحثوا فعلاً: {searchers:,})",
        f"🆕 جدد النهارده: <b>{len([1 for u in users.values() if u.get('first') == t])}</b>",
        f"🔁 نشطين النهارده: <b>{len(active)}</b> (جدد {len(new_today)} • قدامى {old_today})", "",
        "🔎 <b>عمليات البحث:</b>",
        f"النهارده {day.get('searches', 0):,} • آخر 7 أيام {week:,} • الكل {total_searches:,}",
    ]
    tq = sorted(d["queries"].values(), key=lambda x: -x["n"])[:5]
    if tq:
        lines += ["", "🔥 <b>أكتر بحث:</b>"] + [f"{i}) {e(x['q'])} ({x['n']})" for i, x in enumerate(tq, 1)]
    tu = sorted([u for u in users.values() if u.get("searches", 0) > 0], key=lambda x: -x["searches"])[:5]
    if tu:
        lines += ["", "🏆 <b>أنشط المستخدمين:</b>", " • ".join(f"{e(disp(u))} ({u['searches']})" for u in tu)]
    pending, conv = len(d["blocked"]), len(d["converted"])
    if pending or conv:
        lines += ["", f"🚪 حاولوا يبحثوا وهم مش مشتركين: <b>{pending + conv}</b>",
                  f"✅ اشتركوا وبحثوا بعدها: <b>{conv}</b> • لسه مشتركوش: {pending}"]
    vt = tally()[:1]
    if vt:
        lines.append(f"🗳 أعلى متجر مطلوب: {e(vt[0][0])} ({vt[0][1]} صوت)")
    return "\n".join(lines)


def users_text(n=20):
    users = load_stats()["users"]
    if not users:
        return "لسه مفيش مستخدمين."
    rows = sorted(users.values(), key=lambda u: u.get("last", ""), reverse=True)[:n]
    lines = [f"👥 <b>آخر {len(rows)} مستخدم</b>", ""]
    for u in rows:
        lines.append(f"• {html.escape(disp(u))} — أول مرة {_short_date(u.get('first'))} • "
                     f"آخر مرة {_short_date(u.get('last'))} • {u.get('searches', 0)} بحث")
    return "\n".join(lines)[:4000]


def report_tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Africa/Cairo")
    except Exception:
        return datetime.timezone(datetime.timedelta(hours=2))


# ---------------------------------------------------------------- limits / membership
def _today():
    return time.strftime("%Y-%m-%d")


def used_today(uid):
    try:
        with open(USAGE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}
    return d if d.get("day") == _today() else {"day": _today()}


def bump(uid):
    d = used_today(uid)
    d[str(uid)] = d.get(str(uid), 0) + 1
    try:
        with open(USAGE_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f)
    except Exception:
        pass
    return d[str(uid)]


async def is_member(bot, uid):
    if uid == OWNER_ID:
        return True
    try:
        m = await bot.get_chat_member(CHANNEL, uid)
        return m.status in ("member", "administrator", "creator", "owner")
    except Exception as e:
        note(f"membership check failed: {type(e).__name__} {str(e)[:120]}")
        return None


JOIN_KB = InlineKeyboardMarkup([
    [InlineKeyboardButton("📢 اشترك في القناة", url=CHANNEL_URL)],
    [InlineKeyboardButton("✅ اشتركت", callback_data="joined")],
])
NOT_MEMBER = "البوت ده لمشتركين قناة عروض وخصومات بس 🎁\nاشترك الأول وبعدين اضغط «✅ اشتركت»."
NOT_FOUND = "ملقتش حاجة بالاسم ده 😕\nجرّب الماركة + الموديل بس، زي: سامسونج A15."
SEARCH_FAIL = "حصلت مشكلة وأنا بدور، جرب تاني بعد شوية."
STORES_TEXT = " و".join(x["name"] for x in ACTIVE)

WELCOME = (
    "أهلاً بيك في <b>بحث ومقارنة عروض وخصومات</b> 🔎\n\n"
    f"ابعت اسم منتج أو موديل دقيق أو لينك منتج، وأنا أبحث في {STORES_TEXT} وأعرض السعر والمحل والرابط ووقت الفحص.\n\n"
    "أمثلة: <code>UA55U8000H</code> أو <code>سامسونج A56 256</code> أو <code>بن قهوة</code>\n\n"
    "المقارنة والتوفير يظهران فقط لو تطابق الموديل والسعة واللون والإصدار بما يكفي. "
    "لو مش متأكد هعرض النتائج كاحتمالات منفصلة من غير حساب توفير.\n"
    "التتبع والإشعارات مش داخل البوت ده حالياً.\n"
    "الأوامر: /help للمساعدة، /ping لحالة البوت."
)
WELCOME_KB = None


# ---------------------------------------------------------------- search flow
_last_search_at = {}


async def gate(bot, chat_id, uid, query, bot_data):
    """بيتأكد من الاشتراك والحد اليومي. True لو يكمل البحث."""
    ok = await is_member(bot, uid)
    if ok is None:
        await bot.send_message(chat_id, "حصلت مشكلة مؤقتة في التحقق من الاشتراك، جرب بعد شوية.")
        return False
    if not ok:
        bot_data.setdefault("pending", {})[uid] = query
        record_blocked(uid)
        await bot.send_message(chat_id, NOT_MEMBER, reply_markup=JOIN_KB)
        return False
    if uid != OWNER_ID and used_today(uid).get(str(uid), 0) >= DAILY_LIMIT:
        await bot.send_message(chat_id, f"خلّصت عمليات البحث النهارده ({DAILY_LIMIT}). نكمّل بكرة 🌙")
        return False
    now = time.time()
    if uid != OWNER_ID and now - _last_search_at.get(uid, 0) < 8:
        await bot.send_message(chat_id, "استنى ثواني بين كل بحث والتاني 🙂")
        return False
    _last_search_at[uid] = now
    return True


async def result_image(item):
    """نفس صورة المسودة: كارت العرض لو فيه خصم، وإلا الصورة على خلفية بيضاء."""
    if pb is None:
        return None
    def work():
        raw = pb.download_image(item.get("image"))
        return pb.product_image(item["title"], item["price"], item.get("old"), raw) if raw else None
    try:
        return await asyncio.to_thread(work)
    except Exception as e:
        note(f"result image failed: {type(e).__name__} {str(e)[:100]}")
        return None


async def run_search(bot, chat_id, uid, query, bot_data):
    status = await bot.send_message(chat_id, f"⏳ بدور لك على «{short(query, 40)}»...")
    try:
        results = await cached_search(query)
    except Exception as e:
        note(f"search crashed: {type(e).__name__} {str(e)[:150]}")
        await status.edit_text(SEARCH_FAIL)
        return
    if uid != OWNER_ID:
        bump(uid)
        record_search(uid, query)
    if not any(r["top"] for r in results):
        await status.edit_text(SEARCH_FAIL if all(r["error"] for r in results) else NOT_FOUND)
        return
    qid = "".join(random.choices(string.ascii_lowercase + string.digits, k=6))
    store = bot_data.setdefault("res", {})
    store[qid] = (query, results)
    while len(store) > 200:
        store.pop(next(iter(store)))
    rows = []
    first = next((r for r in results if r["top"]), None)
    if first:
        rows.append([InlineKeyboardButton(f"🛒 افتح في {first['store']['name']}", url=first["top"]["url"])])
    rows.append([InlineKeyboardButton("🔍 نتائج أكتر", callback_data=f"more:{qid}")])
    if uid == OWNER_ID and CHANNEL_POSTING_ENABLED and db.TOKEN:
        rows.append([InlineKeyboardButton("📢 ابعت للمسودة", callback_data=f"draft:{qid}")])
    kb = InlineKeyboardMarkup(rows)
    text = render(query, results)
    img = None
    if first and first["sure"]:
        img = await result_image(first["top"])
    if not img:
        img = best_image(results)
    try:
        if img and len(text) <= 1000:
            await bot.send_photo(chat_id, photo=img, caption=text, parse_mode=ParseMode.HTML, reply_markup=kb)
        else:
            await bot.send_message(chat_id, text, parse_mode=ParseMode.HTML, reply_markup=kb,
                                   disable_web_page_preview=True)
    except Exception as e:
        note(f"send result failed: {type(e).__name__} {str(e)[:120]}")
        await bot.send_message(chat_id, text, parse_mode=ParseMode.HTML, reply_markup=kb,
                               disable_web_page_preview=True)
    try:
        await status.delete()
    except Exception:
        pass


# ---------------------------------------------------------------- handlers
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    touch(update.effective_user)
    ok = await is_member(context.bot, update.effective_user.id)
    if ok:
        await update.message.reply_text(WELCOME, parse_mode=ParseMode.HTML, reply_markup=WELCOME_KB)
    else:
        await update.message.reply_text(NOT_MEMBER, reply_markup=JOIN_KB)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(WELCOME, parse_mode=ParseMode.HTML)


def _fetch_update():
    """ينزّل الكود الجديد من GitHub raw فقط ويتحقق منه قبل أي استبدال.
    يرجع (bytes, رسالة)؛ bytes=None عند أي مشكلة وبلا لمس الملف الحالي."""
    if not UPDATE_URL:
        return None, ("رابط التحديث مش مضبوط. حط في env.sh سطر:\n"
                      "export COMPARE_BOT_UPDATE_URL=\"https://raw.githubusercontent.com/<user>/<repo>/main/compare_bot.py\"\n"
                      "واعمل إعادة تشغيل مرة واحدة، وبعدها /update هيشتغل لوحده.")
    u = urlparse(UPDATE_URL)
    if u.scheme != "https" or u.hostname != "raw.githubusercontent.com":
        return None, "رابط التحديث لازم يكون https من raw.githubusercontent.com بس، فمفيش حاجة اتغيرت."
    try:
        r = requests.get(UPDATE_URL, timeout=30,
                         headers={"User-Agent": "compare-bot-update"})
        r.raise_for_status()
    except Exception as e:
        return None, f"معرفتش أنزّل التحديث ({type(e).__name__})، والنسخة الحالية زي ما هي."
    data = r.content or b""
    if not (10_000 < len(data) < 2_000_000):
        return None, "حجم ملف التحديث مش منطقي، فمفيش حاجة اتغيرت."
    try:
        src = data.decode("utf-8")
        compile(src, "compare_bot.py", "exec")  # فحص py_compile قبل الاستبدال
    except Exception as e:
        return None, f"ملف التحديث فيه خطأ برمجي ({type(e).__name__})، فمفيش حاجة اتغيرت."
    if "Mix_Compare_bot" not in src or "def main(" not in src:
        return None, "الملف اللي نزل مش شكله كود بوت المقارنة، فمفيش حاجة اتغيرت."
    return data, ""


async def cmd_update(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """تحديث ذاتي للمالك فقط: تنزيل من GitHub raw، فحص، نسخة احتياطية،
    استبدال ذري، ثم إعادة تشغيل نفس العملية. بلا تنزيل يدوي بعد أول مرة."""
    if update.effective_user.id != OWNER_ID:
        return
    await update.message.reply_text("بفحص التحديث…")
    data, err = await asyncio.to_thread(_fetch_update)
    if data is None:
        await update.message.reply_text(err)
        return
    me = os.path.abspath(__file__)
    with open(me, "rb") as f:
        cur = f.read()
    if hashlib.sha256(data).hexdigest() == hashlib.sha256(cur).hexdigest():
        await update.message.reply_text(f"انت على أحدث نسخة أصلاً ({BOT_VERSION}).")
        return
    stamp = time.strftime("%Y%m%d%H%M%S")
    backup = f"{me}.bak-before-update-{stamp}"
    tmp = me + ".new"
    try:
        shutil.copy2(me, backup)
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, me)  # استبدال ذري: مفيش ملف ناقص في النص
    except Exception as e:
        await update.message.reply_text(
            f"التحديث وقف قبل الاستبدال ({type(e).__name__})، والنسخة الحالية شغالة زي ما هي.")
        return
    await update.message.reply_text(
        "✅ التحديث اتركّب، واتعملت نسخة احتياطية من القديم.\n"
        "بعيد تشغيل البوت دلوقتي، ابعت /ping بعد ثواني للتأكد.")
    note(f"self-update applied, backup={os.path.basename(backup)}")

    async def _restart():
        await asyncio.sleep(1)
        os.execv(sys.executable, [sys.executable, me])
    asyncio.create_task(_restart())


def safe_status_text():
    stores = "، ".join(x["name"] for x in ACTIVE)
    posting = "مفعّل" if CHANNEL_POSTING_ENABLED else "مقفول"
    return (f"✅ البوت شغال في الوضع الآمن ({BOT_VERSION})\n"
            f"النشر التلقائي على القناة: {posting}\n"
            f"المحلات المفعلة ({len(ACTIVE)}): {stores}\n"
            "ابعت موديل دقيق زي UA55U8000H للبحث والمقارنة.")


async def cmd_ping(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(safe_status_text())


async def cmd_votes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != OWNER_ID:
        return
    rows = tally()
    if not rows:
        await update.message.reply_text("لسه مفيش أصوات.")
        return
    total = sum(c for _, c in rows)
    txt = f"🗳 <b>أصوات المتاجر ({total})</b>\n\n" + "\n".join(
        f"{i}) {html.escape(n)} — {c}" for i, (n, c) in enumerate(rows, 1))
    await update.message.reply_text(txt, parse_mode=ParseMode.HTML)


ANNOUNCE_TEXT = (
    "🔎 <b>جديد في القناة: محرك بحث عروض وخصومات!</b>\n\n"
    "اكتب اسم أي منتج وشوف أحسن سعر وخصم عليه في أمازون مصر في ثواني، ومعاه لينك الشراء 🛒\n\n"
    "✅ مجاني لمشتركي القناة\n"
    "✅ نتيجة فورية مع نسبة الخصم\n"
    "✅ بنضيف متاجر جديدة، وإنت اللي تختار بالتصويت 🗳\n\n"
    "ابدأ من هنا 👇\n"
    "https://t.me/Mix_Compare_bot"
)


async def send_to_drafts(image, post):
    """يبعت صورة + نص لشات بوت المسودات (بأزرار نشر وتعديل)."""
    if not CHANNEL_POSTING_ENABLED:
        raise RuntimeError("channel posting disabled in safe mode")
    pid = db.new_pid()
    db.store_draft(pid, image, post)
    dbot = Bot(db.TOKEN)
    if image and len(post) <= 1000:
        m = await dbot.send_photo(OWNER_ID, photo=image, caption=post, parse_mode=ParseMode.HTML,
                                  reply_markup=db.make_kb(pid))
    else:
        m = await dbot.send_message(OWNER_ID, post, parse_mode=ParseMode.HTML,
                                    reply_markup=db.make_kb(pid), disable_web_page_preview=True)
    db.set_src(pid, [[OWNER_ID, m.message_id]])


async def cmd_announce(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """لصاحب القناة: يجهّز بوست إعلان البوت في شات المسودات."""
    if update.effective_user.id != OWNER_ID:
        return
    if not CHANNEL_POSTING_ENABLED:
        await update.message.reply_text("النشر مقفول في الوضع الآمن، فمش هجهز بوست للقناة.")
        return
    if not db.TOKEN:
        await update.message.reply_text("محتاج DRAFT_BOT_TOKEN في البيئة عشان أبعت للمسودات.")
        return
    try:
        image = await asyncio.to_thread(deal_card.make_announce_card)
        await send_to_drafts(image, ANNOUNCE_TEXT)
        await update.message.reply_text("✅ بوست الإعلان اتبعت في شات المسودات. اضغط نشر وبعدها ثبّته في القناة.")
    except Exception as e:
        note(f"announce failed: {type(e).__name__} {str(e)[:150]}")
        await update.message.reply_text("معرفتش أبعت البوست. افتح بوت المسودات وابعتله /start وجرب تاني.")


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != OWNER_ID:
        return
    await update.message.reply_text(stats_text(), parse_mode=ParseMode.HTML)


async def cmd_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != OWNER_ID:
        return
    await update.message.reply_text(users_text(), parse_mode=ParseMode.HTML)


async def daily_report(context: ContextTypes.DEFAULT_TYPE):
    try:
        await context.bot.send_message(OWNER_ID, "🌙 <b>تقرير اليوم</b>\n\n" + stats_text(), parse_mode=ParseMode.HTML)
    except Exception as e:
        note(f"daily report failed: {type(e).__name__} {str(e)[:100]}")


def normalize_query_input(text):
    """لينك منتج يتحول لكلمات/موديل من مساره؛ النص العادي كما هو."""
    raw = re.sub(r"\s+", " ", (text or "")).strip()
    m = re.search(r"https?://\S+", raw)
    if not m:
        return raw
    try:
        path = unquote(urlparse(m.group(0)).path)
    except Exception:
        return raw
    words = [w for w in re.split(r"[^0-9A-Za-z\u0600-\u06FF]+", path) if w]
    stop = {"dp", "gp", "product", "products", "item", "shop", "en", "ar", "eg", "html"}
    words = [w for w in words if w.lower() not in stop]
    # ASIN وحده لا يصلح بحثاً عند باقي المحلات؛ اطلب الموديل بدل التخمين.
    if len(words) == 1 and re.fullmatch(r"[A-Z0-9]{10}", words[0], re.I):
        return ""
    return " ".join(words[-12:]) or raw


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    # البحث في الخاص فقط، حتى لو أُضيف البوت لجروب بالغلط.
    if not msg or msg.chat.type != "private":
        return
    uid = update.effective_user.id
    query = normalize_query_input(msg.text or "")
    if not query:
        await msg.reply_text("اللينك ده مش باين منه اسم المنتج. ابعت الماركة والموديل بالحرف، زي UA55U8000H.")
        return
    touch(update.effective_user)
    if context.user_data.pop("await_store", False):
        name = query[:40]
        if len(name) >= 2:
            save_vote(uid, name)
            await msg.reply_text(f"✅ تمام، سجلت اقتراحك: «{name}». شكراً لمشاركتك!")
        return
    if len(query) < 2:
        return
    if len(query) > 120:
        await msg.reply_text("اكتب اسم المنتج أو الموديل في سطر قصير (أقل من 120 حرف)، أو ابعت لينك منتج واضح.")
        return
    if await gate(context.bot, msg.chat_id, uid, query, context.bot_data):
        await run_search(context.bot, msg.chat_id, uid, query, context.bot_data)


def make_draft(item):
    """Blocking: يبني صورة وبوست جاهزين للنشر من نتيجة أمازون."""
    raw = pb.download_image(item.get("image"))
    image = pb.product_image(item["title"], item["price"], item.get("old"), raw)
    post = pb.build_post(item["title"], item["price"], item.get("old"), item.get("rating"), item["url"])
    return image, post


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    data = q.data or ""
    action, _, arg = data.partition(":")
    uid = q.from_user.id
    touch(q.from_user)
    chat_id = q.message.chat_id if q.message else uid

    if action == "vote":
        await q.answer()
        await context.bot.send_message(chat_id, VOTE_TEXT, parse_mode=ParseMode.HTML, reply_markup=vote_kb())
        return
    if action == "v":
        try:
            name = VOTE_STORES[int(arg)]
        except Exception:
            await q.answer()
            return
        save_vote(uid, name)
        await q.answer("✅ صوتك اتسجل")
        txt = f"✅ صوتك اتسجل لـ «{html.escape(name)}»"
        rk = ranking_text()
        if rk:
            txt += "\n\n🏆 <b>الأكتر طلباً دلوقتي:</b>\n" + rk
        await context.bot.send_message(chat_id, txt, parse_mode=ParseMode.HTML)
        return
    if action == "vc":
        context.user_data["await_store"] = True
        await q.answer()
        await context.bot.send_message(chat_id, "✍️ اكتب اسم المتجر اللي عايزه يتضاف (رسالة واحدة).")
        return
    if action == "joined":
        ok = await is_member(context.bot, uid)
        if not ok:
            await q.answer("لسه مش لاقيك مشترك في القناة. اشترك الأول 🙂", show_alert=True)
            return
        await q.answer("✅ تمام")
        pending = (context.bot_data.get("pending") or {}).pop(uid, None)
        if pending and await gate(context.bot, chat_id, uid, pending, context.bot_data):
            await run_search(context.bot, chat_id, uid, pending, context.bot_data)
        else:
            await context.bot.send_message(chat_id, "أهلاً بيك! اكتب اسم المنتج اللي بتدور عليه 🔎")
        return

    ent = (context.bot_data.get("res") or {}).get(arg)
    if not ent:
        await q.answer("البحث ده انتهى، ابعت اسم المنتج تاني.", show_alert=True)
        return
    query, results = ent
    if action == "more":
        await q.answer()
        await context.bot.send_message(chat_id, render_more(query, results), parse_mode=ParseMode.HTML,
                                       disable_web_page_preview=True)
        return
    if action == "draft":
        if not CHANNEL_POSTING_ENABLED:
            await q.answer("النشر مقفول في الوضع الآمن.", show_alert=True)
            return
        if uid != OWNER_ID or not db.TOKEN:
            await q.answer("الزرار ده لصاحب القناة بس.", show_alert=True)
            return
        am = next((r for r in results if r["store"]["key"] == "amazon" and r["top"]), None)
        if not am:
            await q.answer("مفيش نتيجة أمازون أعمل منها بوست.", show_alert=True)
            return
        await q.answer("بجهز البوست...")
        try:
            image, post = await asyncio.to_thread(make_draft, am["top"])
            pid = db.new_pid()
            db.store_draft(pid, image, post)
            dbot = Bot(db.TOKEN)
            if image and len(post) <= 1000:
                m = await dbot.send_photo(OWNER_ID, photo=image, caption=post, parse_mode=ParseMode.HTML,
                                          reply_markup=db.make_kb(pid))
            else:
                m = await dbot.send_message(OWNER_ID, post, parse_mode=ParseMode.HTML,
                                            reply_markup=db.make_kb(pid), disable_web_page_preview=True)
            db.set_src(pid, [[OWNER_ID, m.message_id]])
            await context.bot.send_message(chat_id, "✅ البوست اتبعت في شات بوت المسودات (Mix Draft Bot) بأزرار نشر وتعديل.")
        except Exception as e:
            note(f"draft failed: {type(e).__name__} {str(e)[:150]}")
            await context.bot.send_message(
                chat_id, "معرفتش أبعت البوست. افتح بوت المسودات (Mix Draft Bot) وابعتله /start الأول وجرب تاني.")


async def on_error(update, context: ContextTypes.DEFAULT_TYPE):
    log.warning("handler error: %s %s", type(context.error).__name__, str(context.error)[:120])


# ---------------------------------------------------------------- أرخص سعر بكام وفين؟
CMP_TIMES = [11, 16, 21]
CMP_PRODUCTS = [
    "iphone 17", "samsung galaxy a56", "redmi note 14", "airpods pro", "سماعات ريدمي بودز",
    "شاشة سامسونج 43", "لابتوب لينوفو", "ساعة ذكية هواوي", "مكنسة كهربائية", "اير فراير فيليبس",
    "غسالة ال جي", "ثلاجة شارب", "تكييف شارب", "موبايل اوبو", "موبايل ريلمي",
    "بلايستيشن 5", "تابلت سامسونج", "ماكينة حلاقة كيمي", "خلاط مولينكس", "سخان كهرباء",
    "ميكروويف شارب", "قلاية هوائية", "سماعات سوني", "كيبورد جيمنج", "ماوس لوجيتك",
    "شاشة ال جي 55", "موبايل انفينيكس", "موبايل تكنو", "عطر", "حذاء نايكي",
]
CMP_STATE = os.path.join(BASE, "compare_post_state.json")


def cmp_load():
    try:
        with open(CMP_STATE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"idx": 0, "slots": []}


def cmp_save(st):
    try:
        with open(CMP_STATE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False)
    except Exception as e:
        note(f"cmp state save: {type(e).__name__}")


def make_compare_card(title, rows, image_bytes):
    """rows: [(store_name, price, is_cheapest)] مرتبة من الأرخص. يرجع JPEG بايتات أو None."""
    try:
        import io as _io
        from PIL import Image, ImageDraw
        dc = deal_card
        W, H = 1080, 1080
        card = Image.new("RGB", (W, H), (255, 255, 255))
        d = ImageDraw.Draw(card)
        d.rectangle([0, 0, W, 150], fill=dc.NAVY)
        dc.draw_text(d, (W // 2, 75), "أرخص سعر بكام وفين؟", dc.font(64), dc.YELLOW, "mm")
        # صورة المنتج يمين في برواز أصفر
        if image_bytes:
            try:
                im = Image.open(_io.BytesIO(image_bytes)).convert("RGB")
                box = 330
                im.thumbnail((box, box), Image.LANCZOS)
                x0, y0 = W - 40 - box, 190
                d.rounded_rectangle([x0 - 8, y0 - 8, x0 + box + 8, y0 + box + 8], radius=24, fill=dc.YELLOW)
                card.paste(im, (x0 + (box - im.width) // 2, y0 + (box - im.height) // 2))
                d = ImageDraw.Draw(card)
            except Exception:
                pass
        # العنوان شمال
        lines = dc.wrap(d, title, dc.font(44), 540, 4)
        y = 210
        for ln in lines:
            dc.draw_text(d, (560, y), ln, dc.font(44), dc.DARK, "ra")
            y += 62
        # صفوف المتاجر
        y = max(y + 20, 560)
        for name, price, cheap in rows[:6]:
            bg = (220, 245, 228) if cheap else (245, 245, 248)
            d.rounded_rectangle([40, y, W - 40, y + 68], radius=18, fill=bg)
            dc.draw_text(d, (W - 70, y + 34), name, dc.font(40), dc.DARK, "rm")
            label = f"{dc.money(price)} جنيه" + ("  الأرخص" if cheap else "")
            dc.draw_text(d, (70, y + 34), label, dc.font(40), dc.GREEN if cheap else dc.DARK, "lm")
            y += 80
            if y > H - 190:
                break
        d.rectangle([0, H - 100, W, H], fill=dc.NAVY)
        dc.draw_text(d, (W - 40, H - 50), "عروض وخصومات", dc.font(42), dc.YELLOW, "rm")
        d.text((40, H - 50), "t.me/PromoCodeOnlain", font=dc.font(34), fill=dc.WHITE, anchor="lm")
        buf = _io.BytesIO()
        card.save(buf, "JPEG", quality=90)
        return buf.getvalue()
    except Exception as e:
        note(f"compare card failed: {type(e).__name__} {str(e)[:120]}")
        return None


async def cmp_post_once(bot):
    if not CHANNEL_POSTING_ENABLED:
        note("cmp_post_once blocked: safe mode, channel posting off")
        return False
    st = cmp_load()
    for _ in range(6):
        q = CMP_PRODUCTS[st["idx"] % len(CMP_PRODUCTS)]
        if st["idx"] % 2 == 1:
            try:
                import repost_store as _rs
                _c = _rs._con()
                _rows = _c.execute("SELECT post FROM channel_posts WHERE status='live' ORDER BY last_ts DESC LIMIT 30").fetchall()
                _c.close()
                for (_post,) in _rows:
                    _txt = re.sub(r"<[^>]+>", " ", html.unescape(_post or ""))
                    _txt = re.sub(r"https?://\S+", " ", _txt)
                    _lines = [x.strip(" -*•") for x in _txt.splitlines() if len(x.strip()) > 12]
                    if _lines and not any(w in _lines[0] for w in ("خصم", "جنيه", "عرض")):
                        q = short(_lines[0], 60)
                        break
            except Exception:
                pass
        st["idx"] += 1
        results = await search_all(q)
        sure = comparable(results, q)
        if len(sure) < 3:
            continue
        a, b = sure[0], sure[-1]
        if b["top"]["price"] - a["top"]["price"] < 0.03 * b["top"]["price"]:
            continue
        title = short(a["top"]["title"], 70)
        rows = [(r["store"]["name"], r["top"]["price"], r is a) for r in sure]
        img_bytes = None
        url = best_image(results)
        if url:
            try:
                img_bytes = await asyncio.to_thread(
                    lambda: requests.get(url, headers=BROWSER, timeout=25).content)
            except Exception:
                img_bytes = None
        card = await asyncio.to_thread(make_compare_card, title, rows, img_bytes)
        e = html.escape
        lines = [f"🏆 <b>أرخص سعر بكام وفين؟</b>", "", f"📦 {e(title)}", ""]
        for r in sure:
            mark = " ✅ <b>الأرخص</b>" if r is a else ""
            lines.append(f"{r['store']['emoji']} {r['store']['name']}: <b>{fmt(r['top']['price'])}</b>{mark}")
            lines.append(f"🔗 <a href=\"{r['top']['url']}\">افتح في {r['store']['name']}</a>")
            if r["store"]["key"] == "noon":
                lines.append("🎁 استفيد بخصم إضافي عند استخدام اي كود خصم من دول في نون: <b>AD22</b> أو <b>AD25</b> أو <b>PE60</b> أو <b>VN22</b>")
        save = b["top"]["price"] - a["top"]["price"]
        hist = st.setdefault("hist", {})
        prev = hist.get(q)
        if prev and a["top"]["price"] < prev:
            lines.append(f"📉 نزل {fmt(prev - a['top']['price'])} عن آخر مقارنة!")
        hist[q] = a["top"]["price"]
        week = st.setdefault("week", [])
        week.append({"title": title, "store": a["store"]["name"], "price": a["top"]["price"],
                     "save": save, "url": a["top"]["url"], "ts": int(time.time())})
        st["week"] = [w for w in week if w["ts"] > time.time() - 8 * 86400][-60:]
        lines += ["", f"💰 وفّر {fmt(save)} لو اشتريت من {a['store']['name']}",
                  "", "📢 قناة عروض وخصومات: " + CHANNEL_URL]
        text = "\n".join(lines)
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("🔎 قارن منتجك", url="https://t.me/Mix_Compare_bot")]])
        if card:
            await bot.send_photo(CHANNEL, photo=card, caption=text, parse_mode=ParseMode.HTML, reply_markup=kb)
        else:
            await bot.send_message(CHANNEL, text, parse_mode=ParseMode.HTML, reply_markup=kb)
        try:
            opts = [r["store"]["name"] for r in sure]
            random.shuffle(opts)
            await bot.send_poll(CHANNEL, f"تفتكر الأرخص فين؟ {short(title, 60)}", opts,
                                type="quiz", correct_option_id=opts.index(a["store"]["name"]),
                                is_anonymous=True)
        except Exception as e:
            note(f"cmp poll: {type(e).__name__}")
        cmp_save(st)
        try:
            await bot.send_message(OWNER_ID, f"✅ نزل بوست «أرخص سعر بكام وفين؟» — {title}، الأرخص {a['store']['name']}")
        except Exception:
            pass
        return True
    cmp_save(st)
    return False


async def cmp_loop(app):
    if not CHANNEL_POSTING_ENABLED:
        note("cmp_loop not started: safe mode, channel posting off")
        return
    while True:
        try:
            now = datetime.datetime.now()
            slot = f"{now.date()} {now.hour}"
            if now.hour in CMP_TIMES and now.minute <= 50:
                st = cmp_load()
                if slot not in st.get("slots", []):
                    st["slots"] = (st.get("slots", []) + [slot])[-40:]
                    cmp_save(st)
                    await cmp_post_once(app.bot)
            if now.weekday() == 4 and now.hour == 20 and now.minute <= 50:
                st = cmp_load()
                slot = f"week {now.date()}"
                if slot not in st.get("slots", []):
                    st["slots"] = (st.get("slots", []) + [slot])[-40:]
                    top3 = sorted(st.get("week", []), key=lambda w: -w["save"])[:3]
                    cmp_save(st)
                    if top3:
                        lines = ["🏆 <b>أكبر فروق أسعار الأسبوع ده</b>", ""]
                        for i, w in enumerate(top3, 1):
                            lines.append(f"{i}) {html.escape(w['title'])}")
                            lines.append(f"الأرخص في {w['store']} بـ {fmt(w['price'])} — وفّر {fmt(w['save'])}")
                            lines.append(f"🔗 <a href=\"{w['url']}\">افتح في {w['store']}</a>")
                            lines.append("")
                        lines.append("📢 قناة عروض وخصومات: " + CHANNEL_URL)
                        await app.bot.send_message(CHANNEL, "\n".join(lines), parse_mode=ParseMode.HTML)
        except Exception as e:
            note(f"cmp loop: {type(e).__name__} {str(e)[:150]}")
        await asyncio.sleep(300)


async def cmd_cmptest(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """فحص خاص آمن فقط؛ لا ينشر على القناة في أي حال."""
    if update.effective_user.id != OWNER_ID:
        return
    await update.message.reply_text(safe_status_text() + "\n\nللتجربة ابعت الموديل نفسه في رسالة، زي UA55U8000H، وهتوصلك النتيجة هنا في الخاص.")

async def _post_init(app):
    if CHANNEL_POSTING_ENABLED:
        asyncio.create_task(cmp_loop(app))
    else:
        log.info("SAFE MODE: channel posting and scheduled compare posts are OFF")


def main():
    if not TOKEN:
        raise SystemExit("SEARCH_BOT_TOKEN مش موجود")
    if not OWNER_ID:
        raise SystemExit("OWNER_ID مش موجود")
    asyncio.set_event_loop(asyncio.new_event_loop())
    app = (
        Application.builder()
        .token(TOKEN)
        .concurrent_updates(True)   # بحث مستخدم بطيء ميوقّفش الباقي
        .connect_timeout(20)
        .read_timeout(40)
        .write_timeout(60)
        .post_init(_post_init)
        .build()
    )
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("ping", cmd_ping))
    app.add_handler(CommandHandler("update", cmd_update))
    app.add_handler(CommandHandler("votes", cmd_votes))
    app.add_handler(CommandHandler("announce", cmd_announce))
    app.add_handler(CommandHandler("cmptest", cmd_cmptest))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("users", cmd_users))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_error_handler(on_error)
    # التقرير اليومي بقى بيتبعت من الـforwarder (مجمّع مع إحصائيات القناة). /stats لسه شغال.
    log.info("compare bot running; channel_posting=%s stores=%s", CHANNEL_POSTING_ENABLED, [x["key"] for x in ACTIVE])
    app.run_polling()


if __name__ == "__main__":
    main()
