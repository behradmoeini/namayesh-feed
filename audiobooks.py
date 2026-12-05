#!/usr/bin/env python3
"""Persian audiobooks for the Hengam apps: books read aloud, not talk podcasts.

Two open sources:
  * Podcast directories (Apple's iTunes Search and fyyd, both keyless). Many Persian audiobooks
    are published as podcasts, but so are book reviews, summaries and talk shows; only shows that
    read books, stories or poems aloud are kept (AUDIOBOOK words in, TALK words out, and the
    hand-made list in books_curated.json for the ones words can't settle). A show that reads many
    books one after the other ("او دختر ما نیست ۱۸", "عارف جان‌سوخته / قسمت پایانی") is split
    into one book per title.
  * archive.org, whose Persian audiobooks come with a download count.

Each book gets its narrator when one is named («با صدای …», «به روایت …», «گوینده: …», a poet
reading their own poems, or a show made by one person), and a popularity score: downloads on
archive.org, ratings in Apple's podcast stores (the server adds how often Hengam's own listeners
open it).

Writes into FEED_DIR:
  books.json        {v, built, categories: [{id, fa}], narrators: [{id, fa, n}],
                     books: [{id, t, a, r, rn, c, p, n, d, u, s}]}
                    t = Persian title, a = author, r = narrator id (in narrators), rn = narrator's
                    name, c = category, p = cover (a URL, or "gen:<file>"), n = chapters,
                    d = seconds in all, u = newest chapter (unix time), s = popularity;
                    most popular first
  books/<id>.json   {eps: [{id, t, u, d}]}: chapters in reading order
  covers/<id>.png   a cover made here for a book that has none anywhere

Searches run once a day, feeds are read again every 6 hours, ratings and archive.org items once
a week. Standard library + Pillow. Run: FEED_DIR=... python3 audiobooks.py [--full]
"""
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

FEED_DIR = os.environ.get("FEED_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
HERE = os.path.dirname(os.path.abspath(__file__))
UA = "Mozilla/5.0 (compatible; HengamTV/1.0; audiobooks)"
BROWSER = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
SEARCH_EVERY = 24 * 3600
FEED_EVERY = 6 * 3600
RATE_EVERY = 7 * 24 * 3600
MAX_EPISODES = 1000
MIN_SECONDS = 8 * 60          # a book shorter than this is a trailer or a clip
FONT = "/usr/share/fonts/truetype/vazirmatn/Vazirmatn-{}.ttf"

TERMS = [
    "کتاب صوتی", "کتاب گویا", "کتاب صوتی کامل", "کتاب صوتی رایگان", "کتاب صوتی با صدای", "رمان صوتی",
    "داستان صوتی", "قصه صوتی", "بلندخوانی", "بلند خوانی کتاب", "کتابخوانی", "خوانش کتاب", "با صدای",
    "به روایت", "قصه شب", "قصه کودک", "قصه های کودکانه", "داستان کوتاه", "حکایت", "هزار و یک شب",
    "شعر با صدای شاعر", "با صدای خودش", "حافظ خوانی", "شاهنامه خوانی", "مثنوی خوانی", "دکلمه",
    "کتاب صوتی صادق هدایت", "کتاب صوتی تاریخ", "کتاب صوتی رمان", "کتاب صوتی کودک", "کتاب صوتی روانشناسی",
    "واوخوان", "H. Parham", "persian audiobook", "farsi audiobook", "ketab soti", "ketabe souti",
]
ARCHIVE_QUERIES = [
    'mediatype:audio AND (title:"کتاب صوتی" OR title:"کتاب گویا" OR title:"داستان صوتی" OR title:"رمان صوتی"'
    ' OR subject:"کتاب صوتی" OR subject:"کتاب گویا")',
    'mediatype:audio AND (language:per OR language:fas OR language:persian OR language:farsi)'
    ' AND (subject:audiobook OR subject:audiobooks OR subject:"audio book" OR subject:story OR subject:poetry)',
    'mediatype:audio AND (title:"با صدای" OR description:"با صدای" OR title:"به روایت" OR description:"به روایت")',
]

PERSIAN = re.compile(r"[؀-ۿ]")
LATIN = re.compile(r"[A-Za-z]")
CYRILLIC = re.compile(r"[Ѐ-ӿ]")
ZW = "‌"
# Read-aloud books, stories and poems: words that say so in a show's name ...
AUDIOBOOK = re.compile(
    r"کتاب\s*‌?(?:های)?\s*‌?(?:صوتی|گویا)|audio\s*-?book|ketab[\s_-]*e?[\s_-]*sou?ti|بلند\s*‌?خوانی|"
    r"(?:رمان|داستان|قصه|کتاب)\s*‌?(?:های)?\s+صوتی|با\s+صدای|خوانش|دکلمه|"
    r"(?:حافظ|شاهنامه|مثنوی|کتاب|قصه|داستان)\s*‌?خوانی|قصه\s*‌?(?:ها|های|ی)?\s*(?:کودک|کودکانه|شب|شبانه|خواب)|"
    r"قصه\s*‌?گو|لالایی|هزار\s*و\s*یک\s*شب", re.I)
# The words that say it beyond doubt.
STRONG = re.compile(r"کتاب\s*‌?(?:های)?\s*‌?(?:صوتی|گویا)|audio\s*-?book|ketab[\s_-]*e?[\s_-]*sou?ti|بلند\s*‌?خوانی|"
                    r"(?:رمان|داستان)\s*‌?(?:های)?\s+صوتی|با\s+صدای|دکلمه|(?:حافظ|شاهنامه|مثنوی)\s*‌?خوانی|"
                    r"هزار\s*و\s*یک\s*شب|خوانش\s+کتاب\s+\S+|کتاب.*\bکامل|کامل.*\bکتاب", re.I)
# ... and the looser ones a description may add.
AUDIOBOOK_ABOUT = re.compile(AUDIOBOOK.pattern + r"|به\s+روایت|قصه|حکایت|داستان\s+کوتاه|رمان", re.I)
# Shows about books (summaries, reviews, talk) and other things that are not books read aloud.
TALK = re.compile(
    r"خلاصه|معرفی\s*(?:کتاب|کتب)|نقد|بررسی|تحلیل|گفتگو|گفت\s*‌?و\s*‌?گو|مصاحبه|میزگرد|کسب\s*و\s*کار|"
    r"بیزینس|business|استارت\s*‌?آپ|برند|سرمایه|بورس|کریپتو|ارز\s+دیجیتال|پزشکی|مهاجرت|آموزش\s+زبان|"
    r"english|خبر|اخبار|سینما|موسیقی|music|کتاب\s*‌?(?:ی)?\s*مقدس|انجیل|bible|عهد\s+(?:جدید|عتیق)|"
    r"آلبوم|سرود|ترانه|آهنگ|موزیک|نماهنگ|قرآن|تفسیر|تلاوت|سوره|مداحی|مداح|نوحه|روضه|مناجات|زیارت|دعای|سخنرانی|جلسه|درس\s*‌?گفتار|کلاس|یوگا|ورزش|summary|review", re.I)
TRAILER = re.compile(r"trailer|تریلر|تیزر|معرفی\s+(?:پادکست|کانال)|^test$|^تست$|اطلاعیه|announcement", re.I)

CATEGORIES = [
    ("story", "داستان و رمان"),
    ("kids", "کودک و نوجوان"),
    ("poetry", "شعر و ادب کهن"),
    ("history", "تاریخ و فلسفه"),
    ("mind", "روانشناسی و موفقیت"),
    ("spirit", "عرفان و معنویت"),
    ("other", "دیگر کتاب‌ها"),
]
RULES = [  # first match wins: (category, title words, Apple genres)
    ("kids", r"کودک|کودکان|نوجوان|کوچولو|قصه\s*‌?(?:ی|های)?\s*شب|لالایی|خردسال|قصه\s*‌?گو", {"Stories for Kids", "Kids & Family", "Education for Kids"}),
    ("poetry", r"شعر|شاهنامه|مثنوی|حافظ|مولانا|سعدی|خیام|دیوان|غزل|دکلمه|رباعی|گلستان|بوستان", {"Poetry"}),
    ("spirit", r"عرفان|معنوی|عارف|صوفی|تذکره", {"Spirituality", "Religion & Spirituality"}),
    ("mind", r"روانشناسی|موفقیت|خودشناسی|انگیزشی|ثروت|عادت|ذهن|خودیاری", {"Self-Improvement", "Mental Health", "Personal Journals"}),
    ("history", r"تاریخ|فلسفه|اسطوره|زندگی\s*‌?نامه|خاطرات", {"History", "Philosophy"}),
    ("story", r"رمان|داستان|قصه|حکایت|افسانه|جنایی|فانتزی", {"Fiction", "Drama", "Comedy Fiction", "Science Fiction", "Arts", "Books"}),
]

try:
    CURATED = json.load(open(os.path.join(HERE, "books_curated.json"), encoding="utf-8"))
except Exception:  # noqa: BLE001
    CURATED = {}
DROP = set(CURATED.get("drop", []))
KEEP = set(CURATED.get("keep", []))
WHOLE = set(CURATED.get("whole", []))     # shows that are one book although their titles vary
NARRATOR_OF = CURATED.get("narrator", {})  # show/item id -> narrator, where nothing names one


def fetch(url, timeout=25, tries=2, ua=UA):
    last = None
    for _ in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5)
    raise last


def fetch_json(url, timeout=25):
    return json.loads(fetch(url, timeout=timeout).decode("utf-8", "replace"))


def text(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(s or ""))).strip()


def norm(s):
    s = (s or "").replace("ي", "ی").replace("ك", "ک").replace("ۀ", "ه").replace("ة", "ه")
    return re.sub(r"[\s" + ZW + r"]+", " ", s).strip()


# ---------------------------------------------------------------- discovery

def discover_podcasts():
    shows = {}
    for term in TERMS:
        q = urllib.parse.quote(term)
        try:
            for x in fetch_json(f"https://itunes.apple.com/search?media=podcast&limit=200&term={q}").get("results", []):
                feed = x.get("feedUrl") or ""
                if not feed.startswith("http") or not x.get("collectionId"):
                    continue
                shows.setdefault(str(x["collectionId"]), {
                    "feed": feed, "title": x.get("collectionName") or "", "author": x.get("artistName") or "",
                    "cover": x.get("artworkUrl600") or x.get("artworkUrl100") or "", "genres": x.get("genres") or [],
                    "apple": True,
                })
        except Exception as e:  # noqa: BLE001
            print(f"  apple {term}: {e}", file=sys.stderr)
        try:
            for x in fetch_json(f"https://api.fyyd.de/0.2/search/podcast?title={q}&count=50").get("data", []):
                feed = x.get("xmlURL") or ""
                if not feed.startswith("http") or any(s["feed"] == feed for s in shows.values()):
                    continue
                shows.setdefault("f" + str(x.get("id")), {
                    "feed": feed, "title": x.get("title") or "", "author": x.get("author") or "",
                    "cover": x.get("imgURL") or x.get("layoutImageURL") or "", "genres": [],
                })
        except Exception as e:  # noqa: BLE001
            print(f"  fyyd {term}: {e}", file=sys.stderr)
        time.sleep(0.5)
    keep = {k: v for k, v in shows.items() if PERSIAN.search(v["title"]) and k not in DROP}
    print(f"podcasts: {len(shows)} shows, {len(keep)} with a Persian name")
    return keep


def discover_archive():
    items = {}
    for q in ARCHIVE_QUERIES:
        u = "https://archive.org/advancedsearch.php?" + urllib.parse.urlencode([
            ("q", q), ("fl[]", "identifier"), ("fl[]", "title"), ("fl[]", "downloads"),
            ("sort[]", "downloads desc"), ("rows", "400"), ("output", "json")])
        try:
            for x in fetch_json(u, timeout=60)["response"]["docs"]:
                title = x.get("title") if isinstance(x.get("title"), str) else " ".join(x.get("title") or [])
                if not PERSIAN.search(title or "") or CYRILLIC.search(title or "") or "audiokn" in x["identifier"].lower():  # Russian books
                    continue
                iid = x["identifier"]
                items["ia-" + re.sub(r"[^\w-]", "_", iid)] = {"ia": iid, "title": title, "downloads": int(x.get("downloads") or 0)}
        except Exception as e:  # noqa: BLE001
            print(f"  archive {q[:40]}: {e}", file=sys.stderr)
        time.sleep(1)
    items = {k: v for k, v in items.items() if k not in DROP}
    print(f"archive.org: {len(items)} Persian items")
    return items


# ---------------------------------------------------------------- names

SEP = re.compile(r"\s+[|｜\-–—:؛.]\s+|\s*[|｜/]\s*")
PREFIX = re.compile(r"^(?:پادکست\s+|دانلود\s+(?:رایگان\s+)?(?:تمام\s+قسمت\s*‌?(?:ها|های)\s+(?:برنامه\s+)?)?)?(?:کتاب(?:\s|‌)*(?:های)?\s*(?:صوتی|گویا)\s*|(?:رمان|داستان)\s+صوتی\s*)[:：\-–.،]?\s*", re.U)
BY = re.compile(r"\s+(?:اثر|نوشته|نوشتهٔ|نوشتۀ|نوشته‌ی|نوشته ی|به قلم)\s+(.+)$")
CUT = re.compile(r"\s+(?:با صدای|با خوانش|به خوانش|به روایت|ترجمه|ترجمهٔ|مترجم|گوینده|با اجرای|اجرا)(?:\s+.*|$)")
COMPLETE = re.compile(r"\s*[\(\[]?\s*(?:نسخه\s+)?(?:کامل|رایگان)\s*[\)\]]?\s*$")


def clean_title(raw):
    """Persian title and author from a show's or a book's name:
    "کتاب صوتی کیمیا خاتون - نوشتۀ …" -> ("کیمیا خاتون", "…"); "سایکوبوک | کتاب صوتی روانشناسی" ->
    ("سایکوبوک", ""); "( H. Parham گویش ) کتاب صوتی انسیه خانوم - …" -> ("انسیه خانوم", "")."""
    t = html.unescape(raw or "")
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", t)        # (کامل), ( H. Parham گویش )
    t = re.sub(r"[A-Za-z][A-Za-z0-9 .'&_\-]*", " ", t)  # Latin words: the apps show Persian only
    t = re.sub(r"\s+", " ", t).strip(" .-–|")
    parts = [p.strip(" .") for p in SEP.split(t) if p.strip(" .")] or [t]
    for p in parts:
        p = re.sub(r"^دانلود\s+(?:رایگان\s+)?(?:تمام\s+قسمت\S*\s+(?:برنامه\s+)?)?", "", p)  # «دانلود تمام قسمتهای برنامه …»
        title = PREFIX.sub("", p).strip(" .،-")
        author = ""
        m = BY.search(title)
        if m:
            author, title = m.group(1).strip(" .،"), title[:m.start()].strip(" .،")
        title = CUT.sub("", title)
        q = re.search(r"«([^»]+)»(?:\s+از\s+(.+))?", title)
        if q:  # «احضار دوالپای …» از سپیده قلیان
            title, author = q.group(1).strip(), (q.group(2) or author).strip()
        title = re.sub(r"^(بلند\s*خوانی|خوانش)(\s+کتاب)?\s+", "", title).strip(" .،")
        title = COMPLETE.sub("", title).strip(" .،-")
        title = re.sub(r"^پادکست\s+", "", re.sub(r"\s*-?\s*ژانر\b.*$", "", title)).strip(" .،-")
        if re.search(r"کامل", raw or "") and re.match(r"کتاب\s+\S+\s+\S+", title):  # «کتاب خانه دایی یوسف - کامل»
            title = title[5:].strip()
        if PERSIAN.search(title) and len(title) >= 2 and title not in ("کتاب", "صوتی", "پادکست"):
            return re.sub(r"\s+", " ", title), CUT.sub("", author).strip(" .،")
    return "", ""


NARRATED = re.compile(r"(?:با\s+صدای(?:\s+(?:گرم|زیبای|دلنشین))?|با\s+خوانش|به\s+خوانش|به\s+روایت|با\s+روایت|"
                      r"گوینده\s*[:：]?|راوی\s*[:：]|با\s+اجرای|خوانش)\s+((?:[؀-ۿ‌]+\.?\s*){1,5})")
NAME_STOP = re.compile(r"\s+(?:و|از|در|که|به|را|با|برای|کتاب|نویسنده|اثر|نوشته|ترجمه|مترجم|قسمت|بخش|فصل|است|هست|می|"
                       r"عزیز|گرامی|بشنوید|منتشر|تقدیم|همراه|اپیزود|داستان|رمان|شعر|شعرهای|این|آن|یک|موسیقی|تنظیم|"
                       r"خواهیم|خواهید|بشنویم|شنید|می‌شنوید|میشنوید|هستم|هستیم|فایل|مقدمه|دیباچه|یادداشت|تاریخچه|"
                       r"پیشگفتار|تهیه|قسمت)(?:\s|$).*")
NOT_PERSON = re.compile(r"پادکست|رادیو|کتاب|صوتی|استودیو|گروه|کانال|مجموعه|انتشارات|موسسه|مؤسسه|خانه|باشگاه|قصه|داستان|"
                        r"شعر|صدای|کتابخانه|مدرسه|آکادمی|نشر|مرکز|تیم|رسانه|شبکه|سایت|اپ|برنامه|مدیا|ایران|فارسی|پارسی|"
                        r"دنیای|جهان|دکلمه|خوانی|روایت|نوا|گویا|شب|کودک|آوا|تی\s*وی|خودش|خواهیم|میخونم|می‌خونم|"
                        r"حرفه|فوتبال|^(?:ما|من|تو|او|این|آن|همه|یک|خود)\s")
SELF = re.compile(r"با\s+صدای\s+(?:خودش|شاعر|خود\s+شاعر)")
BY_WRITER = re.compile(r"با\s+صدای\s+(?:نویسنده|خود\s+نویسنده)")
KNOWN_LATIN = {"h. parham": "ح. پرهام", "h.parham": "ح. پرهام"}


def person(name):
    """A narrator's name if this looks like one person's: two to four Persian words, none a company word."""
    n = re.sub(r"^(?:(?:زنده\s*‌?یاد|استاد|بانو|دکتر|مرحوم|آقای|خانم)\s+)+", "", norm(name or ""))  # titles before a name
    n = norm(NAME_STOP.sub("", " " + n).strip(" .،:-"))
    words = n.split()
    if not 2 <= len(words) <= 4 or NOT_PERSON.search(n) or LATIN.search(n) or not PERSIAN.search(n):
        return ""
    if any(len(w.strip(".")) < 2 and not w.endswith(".") for w in words):
        return ""
    return n


def narrator_in(*texts, author=""):
    for t in texts:
        t = text(t)
        for latin, fa in KNOWN_LATIN.items():
            if latin in t.lower():
                return fa
        if BY_WRITER.search(t) and author:
            return author
        for m in NARRATED.finditer(t):
            n = person(m.group(1))
            if n:
                return n
    return ""


def category(title, genres):
    for cid, words, gs in RULES:
        if re.search(words, title) or (gs & set(genres)):
            return cid
    return "other"


# ---------------------------------------------------------------- podcast feeds

ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"


def seconds(s):
    s = (s or "").strip()
    if not s:
        return 0
    try:
        if ":" in s:
            n = 0
            for part in s.split(":"):
                n = n * 60 + float(part)
            return int(n)
        return int(float(s))
    except ValueError:
        return 0


def pubdate(s):
    from email.utils import parsedate_to_datetime
    try:
        return int(parsedate_to_datetime(s).timestamp())
    except Exception:  # noqa: BLE001
        return 0


def read_feed(url):
    root = ET.fromstring(fetch(url, timeout=40))
    ch = root.find("channel")
    if ch is None:
        raise ValueError("not RSS")
    image = ""
    im = ch.find(ITUNES + "image")
    if im is not None:
        image = im.get("href") or ""
    if not image and ch.find("image/url") is not None:
        image = (ch.find("image/url").text or "").strip()
    info = {"image": image, "desc": text(ch.findtext("description") or ch.findtext(ITUNES + "summary"))[:1500],
            "author": text(ch.findtext(ITUNES + "author"))}
    eps = []
    for it in ch.findall("item"):
        enc = it.find("enclosure")
        if enc is None:
            continue
        u = (enc.get("url") or "").strip()
        typ = (enc.get("type") or "").lower()
        if not u.startswith("http") or (typ and not typ.startswith("audio") and not re.search(r"\.(mp3|m4a|aac|ogg)(\?|$)", u, re.I)):
            continue
        title = text(it.findtext("title"))
        d = seconds(it.findtext(ITUNES + "duration"))
        if TRAILER.search(title) and d < 600:
            continue
        guid = (it.findtext("guid") or u).strip()
        eim = it.find(ITUNES + "image")
        num = (it.findtext(ITUNES + "episode") or "").strip()
        eps.append({
            "id": hashlib.sha1(guid.encode()).hexdigest()[:12], "t": title, "u": u, "d": d,
            "at": pubdate(it.findtext("pubDate") or ""), "n": int(num) if num.isdigit() else 0,
            "x": text(it.findtext("description") or it.findtext(ITUNES + "summary"))[:400],
            "img": (eim.get("href") or "") if eim is not None else "",
        })
    return info, eps[:MAX_EPISODES]


def is_audiobook(sid, s, info, eps):
    """Read-aloud books, stories and poems; not shows about books."""
    if sid in KEEP:
        return True
    title, desc = s["title"], info.get("desc", "")
    if TALK.search(title):
        return False
    # Talk under a book's name: episodes about books, meetings, interviews.
    if eps and sum(1 for e in eps if TALK.search(e["t"])) >= 0.4 * len(eps):
        return False
    if STRONG.search(title):
        return True
    # Only «قصه…» or «…خوانی» in the name: a real storyteller's show, not a few short clips.
    if len(eps) < 8 or sum(e["d"] for e in eps) < 2 * 3600:
        return False
    if AUDIOBOOK.search(title):
        return True
    talk, book = len(TALK.findall(desc)), len(AUDIOBOOK_ABOUT.findall(desc))
    if book and book > talk:
        return True
    # No word either way: a show whose episodes are named as read books.
    named = sum(1 for e in eps if AUDIOBOOK.search(e["t"]) and not TALK.search(e["t"]))
    return bool(eps) and named / len(eps) >= 0.5


DIGITS = "0-9۰-۹٠-٩"
NUMBER_WORDS = ("یک|یکم|اول|نخست|دو|دوم|سه|سوم|چهار|چهارم|پنج|پنجم|شش|ششم|هفت|هفتم|هشت|هشتم|نه|نهم|ده|دهم|یازده|"
                "دوازده|سیزده|چهارده|پانزده|شانزده|هفده|هجده|هیجده|نوزده|بیست|سی|چهل|پنجاه|شصت|هفتاد|هشتاد|نود|صد|"
                "دویست|سیصد|چهارصد|پانصد|ششصد|هفتصد|هشتصد|نهصد|هزار|آخر|پایانی|نهایی|پایان|مقدمه|پیشگفتار|موخره|مؤخره")
NUMWORD = re.compile(r"^(?:" + NUMBER_WORDS + r")(?:‌?(?:م|ام|مین|ُم))?$")
PART_WORD = re.compile(r"^(?:قسمت|بخش|فصل|پارت|شماره|جلد|دفتر|اپیزود|part|chapter|ep|episode|e|ch|pt|track|vol|فایل)\.?$", re.I)
WRITER_CUT = re.compile(r"\s(?:نوشته|نوشتهٔ|نوشتۀ|نوشته‌ی|اثر|ترجمه|ترجمهٔ|ترجمۀ|به\s+قلم|مترجم)\s.*$")


def key_of(x):
    return norm(x).replace(" ", "")


def numberish(w):
    return bool(re.fullmatch(r"[" + DIGITS + r"]+", w) or NUMWORD.match(w) or PART_WORD.match(w)
                or (len(w) > 2 and w[0] == "و" and NUMWORD.match(w[1:])))  # «وهشتم»


def stem(t, show_names=()):
    """An episode's book: its title without part numbers, the show's own name and the writer:
    "او دختر ما نیست | ماری کوبیکا | 17" -> "او دختر ما نیست ماری کوبیکا";
    "شب بیست و سوم - داستان‌های هزار و یک شب" (show «داستان‌های هزار و یک شب») -> "شب"."""
    t = text(t).replace("ي", "ی").replace("ك", "ک")
    for name in show_names:
        if name and len(name) >= 4:
            t = t.replace(name, " ")
    t = re.sub(r"[\(\[][^)\]]*[\)\]]", " ", t)
    t = re.sub(r"کتاب\s*‌?(?:های)?\s*‌?(?:صوتی|گویا)|رمان\s+صوتی|داستان\s+صوتی", " ", t)
    t = re.sub(r"[|｜:،,؛.\-–—_+#«»\"'!?؟/]", " ", t)
    t = re.sub(r"([" + DIGITS + r"]+)", r" \1 ", t)
    toks = t.split()
    gone = [numberish(w) for w in toks]
    keep = []
    for i, w in enumerate(toks):
        if gone[i]:
            continue
        # «و» / «ام» between removed numbers («سیصد و دوازدهم»), «تا» in «ابیات ۲۳ تا ۴۰»
        if w in ("و", "تا", "ام", "م", "مین") and ((i > 0 and gone[i - 1]) or (i + 1 < len(toks) and gone[i + 1])):
            continue
        keep.append(w)
    out = WRITER_CUT.sub("", " " + " ".join(keep) + " ").strip()
    return re.sub(r"^(?:و|تا|از)\s+|\s+(?:و|تا|از)$", "", out).strip()


def split_books(sid, eps, show_title):
    """[(key, title, episodes)]: one item for a show that reads one book, or one per book."""
    if sid in WHOLE or len(eps) < 4:
        return [("", "", eps)]
    names = {text(show_title).replace("ي", "ی").replace("ك", "ک"), clean_title(show_title)[0]}
    names |= {p.strip() for p in SEP.split(text(show_title)) if len(p.strip()) >= 4}
    order = sorted(eps, key=lambda e: e["at"])
    stems = [stem(e["t"], sorted(names, key=len, reverse=True)) for e in order]
    # A chapter named only by its number belongs to the book read just before it.
    last = next((x for x in stems if x), "")
    for i, x in enumerate(stems):
        if x:
            last = x
        else:
            stems[i] = last
    # "او دختر ما نیست" and "او دختر ما نیست ماری کوبیکا" are one book.
    key = lambda x: x.replace(ZW, " ")
    distinct = sorted({x for x in stems if len(key(x).split()) >= 2}, key=lambda x: len(key(x).split()))
    root = {}
    for x in distinct:
        root[x] = next((r for r in distinct if r != x and (key(x) + " ").startswith(key(r) + " ")), x)
    groups = {}
    for e, x in zip(order, stems):
        groups.setdefault(root.get(x, x), []).append(e)
    sizes = sorted((len(v) for v in groups.values()), reverse=True)
    multi = [v for k, v in groups.items() if k and len(v) >= 2]
    if not sizes or sizes[0] >= 0.7 * len(eps) or len(multi) < 2 or sum(len(v) for v in multi) < 0.6 * len(eps):
        return [("", "", eps)]
    out = []
    for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        if k and PERSIAN.search(k) and len(k) >= 3 and (len(v) >= 2 or sum(e["d"] for e in v) >= 20 * 60):
            out.append((hashlib.sha1(key(k).encode()).hexdigest()[:8], k, v))
    out = out[:60]
    if sum(len(v) for _, _, v in out) < 0.6 * len(eps):  # the split would lose most of the show
        return [("", "", eps)]
    return out


def reading_order(eps):
    eps.sort(key=lambda e: (e["n"] == 0, e["n"], e["at"]))
    return eps


def chapter_title(t, book):
    """Episode names in Persian only; "" when the feed's is Latin (the apps then say «بخش N»)."""
    t = norm(re.sub(r"\s+", " ", text(t)))
    if not PERSIAN.search(t):
        return ""
    b = norm(book)
    if b and b in t and len(t) > len(b) + 1:
        t = re.sub(r"^[\s|\-–:،]+|[\s|\-–:،]+$", "", t.replace(b, " ", 1))
        t = re.sub(r"\s+", " ", t)
    return t


def apple_ratings(cid):
    """Ratings of a podcast in a few Apple stores where Persian listeners are."""
    from concurrent.futures import ThreadPoolExecutor

    def one(store):
        try:
            h = fetch(f"https://podcasts.apple.com/{store}/podcast/id{cid}", timeout=20, tries=1, ua=BROWSER).decode("utf-8", "replace")
            m = re.search(r'"aggregateRating":\{[^}]*?"reviewCount":(\d+)', h)
            return int(m.group(1)) if m else 0
        except Exception:  # noqa: BLE001
            return 0
    with ThreadPoolExecutor(5) as ex:  # the five stores at once
        return sum(ex.map(one, ("us", "ca", "gb", "de", "se")))


# ---------------------------------------------------------------- archive.org items

AUDIO_FORMATS = ("VBR MP3", "128Kbps MP3", "64Kbps MP3", "MP3", "320Kbps MP3", "256Kbps MP3", "96Kbps MP3")


def read_archive(iid):
    m = fetch_json(f"https://archive.org/metadata/{urllib.parse.quote(iid)}", timeout=40)
    meta = m.get("metadata") or {}
    files = m.get("files") or []
    base = f"https://archive.org/download/{urllib.parse.quote(iid)}/"
    eps, seen = [], set()
    for f in files:
        name = f.get("name") or ""
        if f.get("format") not in AUDIO_FORMATS or not name.lower().endswith(".mp3"):
            continue
        key = re.sub(r"(_vbr|_64kb|_128kb)?\.mp3$", "", name.lower())
        if key in seen:
            continue
        seen.add(key)
        m2 = re.match(r"\d+", str(f.get("track") or ""))
        eps.append({"id": hashlib.sha1((iid + name).encode()).hexdigest()[:12], "t": text(f.get("title") or ""),
                    "u": base + urllib.parse.quote(name), "d": seconds(f.get("length")), "at": 0,
                    "n": int(m2.group(0)) if m2 else 0, "name": name})
    eps.sort(key=lambda e: (e["n"] == 0, e["n"], e["name"]))
    for e in eps:
        del e["name"]
    cover = ""
    for f in files:
        if f.get("format") in ("JPEG", "PNG") and f.get("source") == "original":
            cover = base + urllib.parse.quote(f["name"])
            break

    def one(v):
        return " ".join(v) if isinstance(v, list) else (v or "")
    return {"title": one(meta.get("title")), "creator": one(meta.get("creator")), "desc": text(one(meta.get("description")))[:1500],
            "subject": one(meta.get("subject")), "date": one(meta.get("publicdate")), "cover": cover}, eps[:MAX_EPISODES]


def archive_time(s):
    try:
        return int(time.mktime(time.strptime(s[:19], "%Y-%m-%d %H:%M:%S")))
    except Exception:  # noqa: BLE001
        return 0


# ---------------------------------------------------------------- covers

def cover_ok(url):
    if not url or not url.startswith("http"):
        return False
    try:
        b = fetch(url, timeout=20, tries=1)
        return len(b) > 2500 and (b[:3] == b"\xff\xd8\xff" or b[:8] == b"\x89PNG\r\n\x1a\n" or b[:4] == b"RIFF" or b[:6] in (b"GIF87a", b"GIF89a"))
    except Exception:  # noqa: BLE001
        return False


def find_cover(title, author):
    """A real cover for a book that has none: Apple's audiobook and book stores, then Google Books."""
    q = urllib.parse.quote(title)
    for media in ("audiobook", "ebook"):
        try:
            for x in fetch_json(f"https://itunes.apple.com/search?media={media}&limit=5&term={q}").get("results", []):
                name = x.get("collectionName") or x.get("trackName") or ""
                if name and (title in name or name in title):
                    art = (x.get("artworkUrl100") or "").replace("100x100", "600x600")
                    if cover_ok(art):
                        return art
        except Exception:  # noqa: BLE001
            pass
    try:
        for v in fetch_json(f"https://www.googleapis.com/books/v1/volumes?q=intitle:{q}&maxResults=5").get("items", []):
            info = v.get("volumeInfo", {})
            name = info.get("title", "")
            img = (info.get("imageLinks") or {}).get("thumbnail", "")
            if img and (title in name or name in title):
                img = img.replace("http://", "https://").replace("&edge=curl", "")
                if cover_ok(img):
                    return img
    except Exception:  # noqa: BLE001
        pass
    return ""


PALETTE = [((24, 52, 74), (56, 189, 248)), ((61, 30, 52), (244, 114, 182)), ((35, 45, 28), (163, 230, 53)),
           ((60, 38, 20), (251, 191, 36)), ((30, 27, 75), (165, 180, 252)), ((20, 50, 46), (45, 212, 191))]


def make_cover(book_id, title, author, path):
    """A 600×600 cover: the title large and the author under it, on one of a few calm colours."""
    from PIL import Image, ImageDraw, ImageFont
    bg, accent = PALETTE[int(hashlib.sha1(book_id.encode()).hexdigest(), 16) % len(PALETTE)]
    W = 600
    im = Image.new("RGB", (W, W), bg)
    d = ImageDraw.Draw(im)
    for i in range(W):  # a soft light from the top
        a = max(0, 40 - i // 12)
        d.line([(0, i), (W, i)], fill=tuple(min(255, c + a) for c in bg))
    d.rounded_rectangle([40, 40, W - 40, W - 40], radius=28, outline=accent, width=4)
    d.text((W // 2, 120), "کتاب صوتی", font=ImageFont.truetype(FONT.format("Medium"), 34), fill=accent,
           anchor="mm", direction="rtl", language="fa")
    # The title, broken into lines that fit, as large as fits.
    for size in (72, 62, 54, 46, 40, 34):
        font = ImageFont.truetype(FONT.format("Bold"), size)
        lines, line = [], ""
        for w in title.split():
            trial = (line + " " + w).strip()
            if d.textlength(trial, font=font, direction="rtl", language="fa") <= W - 140:
                line = trial
            else:
                if line:
                    lines.append(line)
                line = w
        if line:
            lines.append(line)
        if len(lines) <= 4:
            break
    lh = int(size * 1.45)
    top = W // 2 - (len(lines) * lh) // 2 + 10
    for i, ln in enumerate(lines[:5]):
        d.text((W // 2, top + i * lh), ln, font=font, fill=(248, 250, 252), anchor="mm", direction="rtl", language="fa")
    if author:
        d.text((W // 2, W - 110), author, font=ImageFont.truetype(FONT.format("Regular"), 32), fill=(203, 213, 225),
               anchor="mm", direction="rtl", language="fa")
    im.save(path, "PNG", optimize=True)


# ---------------------------------------------------------------- main

FAMOUS = {"احمد شاملو", "خسرو شکیبایی", "مهدی اخوان ثالث", "فریدون مشیری", "شمس لنگرودی", "حسین منزوی", "محمدحسین شهریار",
          "بهروز رضوی", "آرمان سلطان زاده", "فروغ فرخزاد", "سهراب سپهری", "سیمین بهبهانی", "هوشنگ ابتهاج"}


def cover_for(key, candidates, title, author, cache, full):
    """A checked cover: the book's own, else one found by title, else "" (one is made later)."""
    if not full and cache.get(key) is not None:
        return cache[key]
    for c in candidates:
        if c and cover_ok(c):
            cache[key] = c
            return c
    cache[key] = find_cover(title, author)
    return cache[key]


def write_eps(bid, eps):
    path = os.path.join(FEED_DIR, "books", bid + ".json")
    json.dump({"eps": [{"id": e["id"], "t": e["t"], "u": e["u"], "d": e["d"]} for e in eps]},
              open(path + ".tmp", "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(path + ".tmp", path)


def podcast_books(sid, s, state, now, full):
    if sid in DROP:
        return [], {}
    info = state["read"].get(sid, {})
    if full or now - info.get("at", 0) > FEED_EVERY or ("items" not in info and not info.get("skip")):
        try:
            finfo, eps = read_feed(s["feed"])
        except Exception as e:  # noqa: BLE001
            print(f"  {sid} {s['feed'][:60]}: {e}", file=sys.stderr)
            return info.get("items", []), info
        old = info
        info = {"at": now, "rated": old.get("rated", 0), "ratings": old.get("ratings", 0), "covers": old.get("covers", {})}
        state["read"][sid] = info
        if not eps or not is_audiobook(sid, s, finfo, eps) or (len(eps) < 3 and 0 < sum(e["d"] for e in eps) < 30 * 60):
            info["skip"] = 1
            return [], info
        show_title, show_author = clean_title(s["title"])
        lead = SEP.split(text(s["title"]))[0]
        show_narrator = (NARRATOR_OF.get(sid) or (person(lead) if SELF.search(s["title"] + " " + finfo["desc"][:200]) else "")
                         or narrator_in(s["title"], finfo["desc"], author=show_author) or person(s["author"]) or person(finfo["author"]))
        if not show_title and show_narrator:
            show_title = "کتاب‌های صوتی با صدای " + show_narrator
        items = []
        for key, raw, group in split_books(sid, eps, s["title"]):
            group = reading_order([dict(e) for e in group])
            if key:
                t, a = clean_title(raw)
                a = a or next((m.group(1).strip() for e in group[:3] for m in [BY.search(" " + clean_title(e["t"])[0])] if m), "")
            else:
                t, a = show_title, show_author
            if not t:
                continue
            d = sum(e["d"] for e in group)
            if 0 < d < MIN_SECONDS:
                continue
            r = show_narrator or (narrator_in(*(e["t"] + " " + e["x"] for e in group[:4]), author=a) if key else "")
            for e in group:
                e["t"] = chapter_title(e["t"], raw or s["title"])
                if key:  # in a book cut from a show, a chapter named only by its number is «بخش N»
                    left = stem(e["t"])
                    if not left or key_of(left) in key_of(raw):
                        e["t"] = ""
            bid = sid if not key else f"{sid}-{key}"
            write_eps(bid, group)
            imgs = [e["img"] for e in group if e["img"] and e["img"] != finfo["image"]]
            img = max(set(imgs), key=imgs.count) if imgs and key else ""
            items.append({"id": bid, "t": t, "a": a, "r": r, "c": category(t + " " + s["title"], s.get("genres", [])),
                          "n": len(group), "d": d, "u": max(e["at"] for e in group),
                          "img": [img, s.get("cover", ""), finfo["image"]]})
        info["items"] = items
        time.sleep(0.3)
    if info.get("skip"):
        return [], info
    if s.get("apple") and now - info.get("rated", 0) > RATE_EVERY and not os.environ.get("NO_RATINGS"):
        info["ratings"], info["rated"] = apple_ratings(sid), now
    return info.get("items", []), info


def archive_book(key, x, state, now, full):
    if key in DROP:
        return None, {}
    info = state["read"].get(key, {})
    if full or now - info.get("at", 0) > RATE_EVERY or ("item" not in info and not info.get("skip")):
        try:
            meta, eps = read_archive(x["ia"])
        except Exception as e:  # noqa: BLE001
            print(f"  {x['ia']}: {e}", file=sys.stderr)
            return info.get("item"), info
        info = {"at": now, "covers": info.get("covers", {})}
        state["read"][key] = info
        raw = meta["title"] or x["title"]
        about = raw + " " + meta["desc"][:400] + " " + meta["subject"]
        t, a = clean_title(raw)
        if not person(a):
            a = person(meta["creator"]) or ""
        d = sum(e["d"] for e in eps)
        if (not eps or not t or TALK.search(raw) or TALK.search(meta["subject"]) or CYRILLIC.search(about)
                or not (STRONG.search(about) or "audiobook" in meta["subject"].lower()) or (0 < d < MIN_SECONDS)) \
                and key not in KEEP:
            info["skip"] = 1
            return None, info
        r = NARRATOR_OF.get(key) or narrator_in(raw, meta["desc"], author=a)
        for e in eps:
            e["t"] = chapter_title(e["t"], t)
        write_eps(key, eps)
        info["item"] = {"id": key, "t": t, "a": a, "r": r, "c": category(t + " " + meta["subject"] + " " + meta["desc"][:300], []), "n": len(eps),
                        "d": d, "u": archive_time(meta["date"]), "img": [meta["cover"]]}
    return (None if info.get("skip") else info.get("item")), info


def main():
    full = "--full" in sys.argv
    os.makedirs(os.path.join(FEED_DIR, "books"), exist_ok=True)
    os.makedirs(os.path.join(FEED_DIR, "covers"), exist_ok=True)
    state_file = os.path.join(FEED_DIR, "books_state.json")
    try:
        state = json.load(open(state_file, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        state = {}
    if state.get("v") != 2:
        state = {"v": 2, "searched": 0, "shows": {}, "ia": {}, "read": {}}
    now = int(time.time())
    if full or now - state.get("searched", 0) > SEARCH_EVERY or not state.get("shows"):
        shows, items = discover_podcasts(), discover_archive()
        if shows:
            state["shows"] = shows
        if items:
            state["ia"] = items
        state["searched"] = now

    books = []
    for i, (sid, s) in enumerate(state["shows"].items()):
        got, info = podcast_books(sid, s, state, now, full)
        for b in got:
            b = dict(b)
            b["s"] = info.get("ratings", 0) * 40 // max(1, len(got))  # shared by the books cut from one show
            b["p"] = cover_for(b["id"], b.pop("img"), b["t"], b["a"], info.setdefault("covers", {}), full)
            books.append(b)
        if i % 25 == 24:  # a long first run keeps what it has read
            json.dump(state, open(state_file, "w", encoding="utf-8"), ensure_ascii=False)
    for key, x in state["ia"].items():
        b, info = archive_book(key, x, state, now, full)
        if b:
            b = dict(b)
            b["s"] = x.get("downloads", 0)
            b["p"] = cover_for(b["id"], b.pop("img"), b["t"], b["a"], info.setdefault("covers", {}), full)
            books.append(b)

    # The same book from two shows (or a show listed twice): keep the better known one.
    best = {}
    for b in books:
        k = norm(b["t"]).replace(" ", "") + "|" + norm(b["r"])
        if k not in best or (b["s"], b["n"]) > (best[k]["s"], best[k]["n"]):
            best[k] = b
    books = list(best.values())
    best = {}
    for b in books:
        k = norm(b["t"]).replace(" ", "") + "|" + str(b["n"])
        if k not in best or (b["s"], bool(b["r"])) > (best[k]["s"], bool(best[k]["r"])):
            best[k] = b
    books = list(best.values())

    for b in books:
        if not b["p"]:
            name = re.sub(r"[^\w-]", "_", b["id"]) + ".png"
            path = os.path.join(FEED_DIR, "covers", name)
            if not os.path.exists(path):
                try:
                    make_cover(b["id"], b["t"], b["a"] or b["r"], path)
                except Exception as e:  # noqa: BLE001
                    print(f"  cover {b['id']}: {e}", file=sys.stderr)
            b["p"] = "gen:" + name if os.path.exists(path) else ""

    # Narrators: everyone who reads two books or more here, and a few well-known voices.
    voices = {}
    for b in books:
        if b["r"]:
            v = voices.setdefault(norm(b["r"]), {"fa": b["r"], "n": 0, "s": 0})
            v["n"] += 1
            v["s"] += b["s"]
    narrators = []
    for k, v in voices.items():
        if v["n"] >= 2 or k in FAMOUS:
            narrators.append({"id": hashlib.sha1(k.encode()).hexdigest()[:8], "fa": v["fa"], "n": v["n"], "_s": v["s"]})
    narrators.sort(key=lambda v: (-v["_s"], -v["n"]))
    ids = {norm(v["fa"]): v["id"] for v in narrators}
    for v in narrators:
        del v["_s"]
    for b in books:
        r = ids.get(norm(b["r"]))
        b["rn"] = b["r"]  # the name, shown on the book's page
        b["r"] = r or ""

    books.sort(key=lambda b: (-b["s"], -b["u"]))
    out = []
    for b in books:
        o = {"id": b["id"], "t": b["t"], "c": b["c"], "p": b["p"], "n": b["n"], "d": b["d"], "u": b["u"], "s": b["s"]}
        if b["a"]:
            o["a"] = b["a"]
        if b["rn"]:
            o["rn"] = b["rn"]
        if b["r"]:
            o["r"] = b["r"]
        out.append(o)
    used = {b["c"] for b in out}
    doc = {"v": 2, "built": now, "categories": [{"id": c, "fa": fa} for c, fa in CATEGORIES if c in used],
           "narrators": narrators, "books": out}
    tmp = os.path.join(FEED_DIR, "books.json.tmp")
    json.dump(doc, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, os.path.join(FEED_DIR, "books.json"))
    json.dump(state, open(state_file, "w", encoding="utf-8"), ensure_ascii=False)
    # Chapter files of books no longer listed.
    keep = {b["id"] + ".json" for b in out}
    for f in os.listdir(os.path.join(FEED_DIR, "books")):
        if f.endswith(".json") and f not in keep:
            os.remove(os.path.join(FEED_DIR, "books", f))
    made = sum(1 for b in out if b["p"].startswith("gen:"))
    print(f"{len(out)} books ({sum(1 for b in out if b['id'].startswith('ia-'))} from archive.org), "
          f"{sum(b['n'] for b in out)} chapters, {len(narrators)} narrators; {made} covers made here")


if __name__ == "__main__":
    main()
