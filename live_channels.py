#!/usr/bin/env python3
"""Live TV channels for the Hengam TV app, from livefarsi.com (by agreement with its owner), with
other servers for the same channels (and a few more channels) from the open iptv-org lists.

Reads the channel list and the categories, then each channel's page for its HLS stream, and checks
that the stream answers with a playlist. Writes live.json: the channels that work right now, with
name (Persian where known), logo, categories and stream addresses (the first, then backups). The app reads it, shows only those channels, and on
play reads the channel's page again for the newest address (falling back to this one).

  python3 live_channels.py            # writes live.json into FEED_DIR (default: next to this file)

Standard library only. Requests are sequential with a pause between them.
"""
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

SITE = "https://www.livefarsi.com"
UA = "HengamTVFeed/1.0 (+live channel list for the TV app, by agreement with livefarsi.com)"
PAUSE = 0.5
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.environ.get("FEED_DIR") or HERE, "live.json")  # FEED_DIR: see build_feed.py

# Category slug -> (Persian name, order on the tab). Unknown categories are left out of the tab
# but their channels still appear under "all".
CATEGORIES = {
    "iran": ("صدا و سیما", 1),
    "persian": ("فارسی", 2),
    "persian-news": ("خبر", 3),
    "persian-movie-channel": ("فیلم و سریال", 4),
    "gem-channels": ("جم", 5),
    "persian-music-channel": ("موسیقی", 6),
    "varzeshi": ("ورزش", 7),
    "persiana-media-group": ("پرشیانا", 8),
    "irib-ostani": ("استانی", 9),
    "afghanistan": ("افغانستان", 11),
}

# Religious channels are left out of the app entirely (owner's decision, 2026-11-27): every channel
# the site files under these categories, and these channels it files elsewhere (matched by slug or
# by a word of their name, so copies under other pages go too).
EXCLUDE_CATEGORIES = ("mazhabi",)
EXCLUDE_WORDS = ("kalemeh", "hozoor", "hozour")

# Persian names for the channels people know by them; the key is the name the site uses, lower-case
# with spaces, so one entry covers every copy of a channel the site lists under different pages.
# Channels with the same Persian name are merged into one, the other streams kept as backups.
NAME_FA = {
    "shabake 3 hd new": "شبکه ۳", "shabake 3 tv hd asli": "شبکه ۳", "shabakeye 1": "شبکه ۱",
    "shabakeye 2": "شبکه ۲", "shabakeye 4": "شبکه ۴", "shabakeye 5": "شبکه ۵", "khabar": "شبکه خبر",
    "varzesh tv live": "شبکه ورزش", "ofogh": "شبکه افق", "nasim": "شبکه نسیم", "ifilm tv persian": "آی‌فیلم",
    "voa persian": "صدای آمریکا", "radio javan tv": "رادیو جوان", "iran international tv": "ایران اینترنشنال",
    "mbc persia": "ام‌بی‌سی پرشیا", "iran independent": "ایندیپندنت فارسی", "manoto tv": "من و تو",
    "gem tv sport": "جم اسپورت", "gem tv": "جم تی‌وی", "gem series": "جم سریال", "gem film": "جم فیلم",
    "gem drama": "جم درام", "gem kids": "جم کیدز", "gem classic": "جم کلاسیک",
    "afghanistan international tv": "افغانستان اینترنشنال", "afghanistan international": "افغانستان اینترنشنال",
    "tarafdari tv live": "طرفداری", "pmc royale": "پی‌ام‌سی رویال", "pmc": "پی‌ام‌سی",
    "persiana tv": "پرشیانا", "persiana plus": "پرشیانا پلاس", "persiana comedy": "پرشیانا کمدی",
    "persiana family": "پرشیانا فمیلی", "persiana nostalgia": "پرشیانا نوستالژی",
    "persiana iranian": "پرشیانا ایرانیان", "persiana documentary": "پرشیانا مستند",
    "persiana junior": "پرشیانا جونیور", "persiana cinema": "پرشیانا سینما",
    "ava series": "آوا سریال", "tapesh tv 2": "تپش ۲", "navahang tv": "نواهنگ", "pars tv": "پارس",
    "tuti tv": "توتی", "oxir tv": "اکسیر", "livefarsi tv": "لایوفارسی", "payame afghan": "پیام افغان",
    "kayhan afghan": "کیهان افغان", "ganje hozoor": "گنج حضور", "kalemeh tv": "کلمه",
    "payvand tv": "پیوند", "omid e iran tv": "امید ایران", "radio farda": "رادیو فردا",
    "irane farda tv": "ایران فردا", "solh tv": "صلح", "arab varzeshi hd": "ورزشی عربی",
    # names in the iptv-org lists
    "persiana series": "پرشیانا سریال", "persiana docs": "پرشیانا مستند", "persiana fight": "پرشیانا فایت",
    "persiana folk": "پرشیانا فولک", "persiana korea": "پرشیانا کره", "persiana medical": "پرشیانا پزشکی",
    "persiana travel": "پرشیانا سفر", "persiana turkiye": "پرشیانا ترکیه", "persiana vibe": "پرشیانا وایب",
    "kayhan tv": "کیهان", "rta": "آر‌تی‌اِی افغانستان", "rta education": "آر‌تی‌اِی آموزشی", "tamadon tv": "تمدن",
    "amu tv": "آمو", "afra film": "افرا فیلم", "cafe film": "کافه فیلم", "maah tv": "ماه", "arvan tv": "آروان",
    "ava family": "آوا فمیلی", "didgah tv": "دیدگاه", "classic tv": "کلاسیک", "grand cinema": "گرند سینما",
    "meta film tv": "متا فیلم", "pbc tapesh tv": "تپش", "asil tv": "اصیل", "dunya naw tv": "دنیای نو",
    "4 music": "فور موزیک", "rjtv": "رادیو جوان", "gold star": "گلد استار", "high vision tv": "های ویژن",
    "4kurd": "فور کرد", "247 box tv": "باکس ۲۴/۷", "arax tv": "آراکس", "arko tv": "آرکو", "fx 2": "اف‌ایکس ۲",
    "sl 1": "اس‌ال ۱", "sl 2": "اس‌ال ۲", "t2 tv": "تی ۲", "tv itn": "آی‌تی‌ان",
    "iran international": "ایران اینترنشنال", "voa tv persian": "صدای آمریکا",
    "tolo tv": "طلوع", "tolo news": "طلوع نیوز", "avang tv": "آونگ", "amg tv": "ای‌ام‌جی", "4u tv": "فور یو",
    "israel pars tv": "اسرائیل پارس", "lemar tv": "لمر", "atn europe tv": "ای‌تی‌ان اروپا", "mihan tv": "میهن",
    "tin tv": "تین", "mtc tv": "ام‌تی‌سی", "shabakeh 7": "شبکه ۷",
    "iran national revolution tv": "انقلاب ملی ایران", "national iranian congress tv": "کنگره ملی ایرانیان",
}


def display_name(name):
    key = re.sub(r"\s+", " ", name.lower()).strip()
    if key in NAME_FA:
        return NAME_FA[key]
    return re.sub(r"\s+(new|asli|live)$", "", name.strip(), flags=re.I)


_last = [0.0]


def get(url, timeout=25, referer=None):
    wait = PAUSE - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    headers = {"User-Agent": UA, "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(200_000).decode("utf-8", "replace")
    finally:
        _last[0] = time.time()


CARD = re.compile(r'<a href="https://www\.livefarsi\.com/live-tv/([a-z0-9-]+)\.html">\s*'
                  r'<img[^>]*src="([^"]+)"[^>]*alt="([^"]*)"')
SOURCE = re.compile(r'<source src="([^"]+\.m3u8[^"]*)"|<source src="([^"]+)" type="application/(?:vnd\.apple\.mpegurl|x-mpegurl)"', re.I)


def channel_cards(page):
    out = {}
    for slug, img, name in CARD.findall(page):
        if slug.startswith("category") or slug in out:
            continue
        out[slug] = {"slug": slug, "name": html.unescape(name).strip(), "logo": img}
    return out


def stream_of(slug):
    page = get(f"{SITE}/live-tv/{slug}.html")
    m = SOURCE.search(page)
    if not m:
        return None
    return html.unescape(m.group(1) or m.group(2))


def get_free(url, timeout=15, referer=None):
    """get() without the pause: for the stream hosts of the iptv-org lists, checked in parallel."""
    headers = {"User-Agent": UA, "Accept": "*/*"}
    if referer:
        headers["Referer"] = referer
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
        return r.read(200_000).decode("utf-8", "replace")


def works(url, fetch=None):
    """A stream works when its playlist answers and one of its video pieces can be had too. Some
    hosts answer the playlist from anywhere but refuse every piece outside their country (451),
    and one such playlist also crashed Android's own live player; those are left out."""
    fetch = fetch or get
    try:
        body = fetch(url, timeout=15, referer=SITE + "/")
        if not body.lstrip().startswith("#EXTM3U"):
            return False
        lines = [l.strip() for l in body.splitlines()]
        if any(l.startswith("#EXT-X-STREAM-INF") for l in lines):  # a master playlist: its first variant
            variant = next((l for l in lines if l and not l.startswith("#")), None)
            if not variant:
                return False
            url = urllib.parse.urljoin(url, variant)
            body = fetch(url, timeout=15, referer=SITE + "/")
            lines = [l.strip() for l in body.splitlines()]
        pieces = [l for l in lines if l and not l.startswith("#")]
        if not pieces or not any(l.startswith("#EXTINF") for l in lines):
            return False
        req = urllib.request.Request(urllib.parse.urljoin(url, pieces[-1]),
                                     headers={"User-Agent": UA, "Referer": SITE + "/", "Range": "bytes=0-2047"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status < 400 and len(r.read(2048)) > 0
    except Exception:
        return False


# ---------------------------------------------------------------- other servers (iptv-org)

# The open, community-kept iptv-org lists: Persian-language channels, Iran's and Afghanistan's.
IPTV_LISTS = [("https://iptv-org.github.io/iptv/languages/fas.m3u", None),
              ("https://iptv-org.github.io/iptv/countries/ir.m3u", None),
              ("https://iptv-org.github.io/iptv/countries/af.m3u", "afghanistan")]
IPTV_GROUPS = {"news": "persian-news", "movies": "persian-movie-channel", "series": "persian-movie-channel",
               "entertainment": "persian-movie-channel", "classic": "persian-movie-channel",
               "music": "persian-music-channel", "sports": "varzeshi"}
IPTV_SKIP_GROUPS = ("religious",)
ATTR = re.compile(r'([\w-]+)="([^"]*)"')
# Religious channels the iptv-org lists file under other groups (the owner's rule, as above).
IPTV_SKIP_WORDS = ("nejat", "kanal jadid", "sat 7", "sat-7", "loveworld", "payam javan", "tbn", "imam",
                   "velayat", "mahdi", "rasoul", "marjaeyat", "wilayah", "erfan", "nour tv", "aramesh",
                   "omid e iran", "mohabat", "kalameh", "quran", "ahlulbayt", "ganj e hozour")


def key_of(name):
    """A channel name reduced for matching across lists: "Tolo TV (720p)", "tolo-tv" -> "tolo"."""
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", name.lower())
    s = re.sub(r"\b(hd|fhd|sd|tv|new|live|asli|channel|network|persian|farsi)\b", " ", s)
    return re.sub(r"[^a-z0-9]", "", s)


def iptv_streams():
    """Streams from the iptv-org lists that play from here: [{name, key, logo, cats, url}]. Entries
    that need their own Referer or User-Agent (#EXTVLCOPT) are skipped: the apps send one set."""
    seen, out = set(), []
    for url, country_cat in IPTV_LISTS:
        try:
            lines = get_free(url, timeout=30).splitlines()
        except Exception as e:
            print(f"iptv-org {url}: {e}", file=sys.stderr)
            continue
        info = None
        for line in lines:
            line = line.strip()
            if line.startswith("#EXTINF"):
                attrs = dict(ATTR.findall(line.split(",", 1)[0]))
                info = (attrs.get("tvg-logo", ""), attrs.get("group-title", ""), line.rsplit(",", 1)[-1])
                needs_options = False
            elif line.startswith("#EXTVLCOPT"):
                needs_options = True
            elif line.startswith("http") and info:
                logo, group, name = info[0], info[1].lower(), info[2].strip()
                info = None
                if needs_options or line in seen or any(g in group for g in IPTV_SKIP_GROUPS):
                    continue
                if any(w in name.lower() for w in EXCLUDE_WORDS + IPTV_SKIP_WORDS):
                    continue
                seen.add(line)
                cats = [country_cat] if country_cat else ["persian"]
                for g, cat in IPTV_GROUPS.items():
                    if g in group and cat not in cats:
                        cats.append(cat)
                if name.lower().startswith("persiana"):
                    cats.append("persiana-media-group")
                out.append({"name": re.sub(r"\s*[\(\[].*$", "", name).strip(), "key": key_of(name),
                            "logo": logo, "cats": cats, "url": line})
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(12) as pool:
        ok = list(pool.map(lambda s: works(s["url"], get_free), out))
    good = [s for s, k in zip(out, ok) if k]
    print(f"iptv-org: {len(good)} of {len(out)} streams play")
    return good


def main():
    channels = channel_cards(get(f"{SITE}/live-tv.html"))
    print(f"{len(channels)} channels listed")
    excluded = set()
    for cat in EXCLUDE_CATEGORIES:
        try:
            excluded.update(channel_cards(get(f"{SITE}/live-tv/category/{cat}.html")))
        except Exception as e:
            print(f"category {cat}: {e}", file=sys.stderr)
    for slug, ch in list(channels.items()):
        key = (slug + " " + ch["name"]).lower()
        if slug in excluded or any(w in key for w in EXCLUDE_WORDS):
            del channels[slug]
            print(f"  left out (religious): {ch['name']}")
    for cat in CATEGORIES:
        try:
            for slug in channel_cards(get(f"{SITE}/live-tv/category/{cat}.html")):
                if slug in channels:
                    channels[slug].setdefault("cats", []).append(cat)
        except Exception as e:
            print(f"category {cat}: {e}", file=sys.stderr)

    live = []
    for i, ch in enumerate(channels.values()):
        try:
            url = stream_of(ch["slug"])
        except Exception as e:
            print(f"  {ch['slug']}: page failed ({e})", file=sys.stderr)
            continue
        ok = bool(url) and works(url)
        print(f"  {'ok  ' if ok else 'DOWN'} {ch['name']}")
        # Kept either way: another list may have a server for it that works.
        ch["url"] = url if ok else None
        ch["cats"] = sorted(set(ch.get("cats", [])), key=lambda c: CATEGORIES[c][1])
        live.append(ch)

    # One card per channel: copies with the same name become backup streams of the first.
    merged, by_name = [], {}
    order = {slug: n for n, slug in enumerate(channels)}  # the site's own order
    live.sort(key=lambda c: order[c["slug"]])
    for c in live:
        name = display_name(c["name"])
        if name in by_name:
            first = by_name[name]
            if c["url"]:
                first["urls"].append(c["url"])
            first["keys"].add(key_of(c["name"]))
            first["keys"].add(key_of(c["slug"].replace("-", " ")))
            first["cats"] = sorted(set(first["cats"]) | set(c["cats"]), key=lambda k: CATEGORIES[k][1])
            continue
        c = dict(c, name=name, urls=[c["url"]] if c["url"] else [],
                 keys={key_of(c["name"]), key_of(c["slug"].replace("-", " "))})
        by_name[name] = c
        merged.append(c)

    # Other servers: each working iptv-org stream joins the channel of the same name as a backup
    # (bringing back a channel whose own server is dead), or becomes a channel of its own.
    try:
        extra = iptv_streams()
    except Exception as e:
        print(f"iptv-org: {e}", file=sys.stderr)
        extra = []
    by_key = {}
    for c in merged:
        for k in c["keys"]:
            if k:
                by_key.setdefault(k, c)
    revived = added = backups = 0
    for s in extra:
        c = by_key.get(s["key"])
        if c is None:
            name = display_name(s["name"])
            c = by_name.get(name)
        if c is not None:
            if s["url"] not in c["urls"]:
                if not c["urls"]:
                    revived += 1
                else:
                    backups += 1
                c["urls"].append(s["url"])
            continue
        name = display_name(s["name"])
        c = {"slug": "x-" + (s["key"] or str(len(merged))), "name": name, "logo": s["logo"],
             "cats": sorted(set(s["cats"]), key=lambda k: CATEGORIES[k][1]), "urls": [s["url"]], "keys": {s["key"]}}
        by_key[s["key"]] = c
        by_name[name] = c
        merged.append(c)
        added += 1
    print(f"other servers: {revived} channels back, {backups} backups added, {added} new channels")
    live = [c for c in merged if c["urls"]]

    if len(live) < 10:  # the site or its streams are having a bad hour: keep the last good list
        print(f"only {len(live)} channels work; keeping the previous live.json", file=sys.stderr)
        return
    out = {
        "v": 1,
        "site": SITE,
        "categories": [{"id": k, "name": v[0]} for k, v in sorted(CATEGORIES.items(), key=lambda kv: kv[1][1])
                       if any(k in c["cats"] for c in live)],
        "channels": [{"slug": c["slug"], "name": c["name"], "logo": c["logo"], "cats": c["cats"], "urls": c["urls"]}
                     for c in live],
        "checked": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"live.json: {len(live)} channels work ({len(channels)} on the site)")


if __name__ == "__main__":
    main()
