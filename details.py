#!/usr/bin/env python3
"""Everything about a title that the Hengam apps used to read from the sites themselves, written
once here so Android and Roku only read a file: FEED_DIR/t/<post id>.json

  {"o": synopsis (the Persian half of the site's text),
   "eps": [{"s": season, "n": number, "slug": page name, "id": the site's post id (what its play
            page wants), "t": Persian name or "", "d": date in the Persian calendar, "img": still}],
   "second": {"page": the second site's page, "eps": [[season, number, key], ...]}}

"eps" only for series; "second" only for titles the second site has (second.json, made by
second_source.py, which runs before this). What stays live in the apps: the video link (the first
site's play page; ok.ru, which ties its files to the address that asks) and the video itself.

Work per hourly run, so a run stays short:
- synopses: new titles at once (100 per API request), every title again once a day;
- episode post ids: the newest pages of the site's episode list until one already known; the whole
  list once a day;
- series pages: every series with a new episode (by the site's episode dates), plus 1/24 of the
  others in turn, so each is read at least once a day; a new series at once;
- second-site series pages: the same way.

Standard library only. Run after build_feed.py and second_source.py.
"""
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

SITE = "https://farsiland.com"
API = SITE + "/wp-json/wp/v2/"
SECOND = "https://www.livefarsi.com"
UA = "HengamTVFeed/1.0 (+catalogue for the TV app, by agreement with farsiland.com)"
UA_SECOND = "Mozilla/5.0 (Linux; Android 14; Google TV) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
PAUSE = 0.4
HERE = os.path.dirname(os.path.abspath(__file__))
FEED_DIR = os.environ.get("FEED_DIR") or HERE
OUT = os.path.join(FEED_DIR, "t")
# Kept between runs, small and changing only when something does: when each series was last read
# (and when everything was), and episode page name -> post id. Synopses, episode lists and the
# second site's keys are read back from the t/ files themselves.
STATE = os.path.join(FEED_DIR, "details_state.json")
IDS = os.path.join(FEED_DIR, "episode_ids.json")
DAY = 86400
_last = [0.0]


def get(url, ua=UA, timeout=30):
    wait = PAUSE - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    err = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read().decode("utf-8", "replace")
                _last[0] = time.time()
                return body
        except urllib.error.HTTPError as e:
            _last[0] = time.time()
            if e.code in (400, 404):
                return None
            err = e
        except Exception as e:  # network
            _last[0] = time.time()
            err = e
        time.sleep(3 * (attempt + 1))
    raise err


PERSIAN = re.compile(r"[؀-ۿ]")
LATIN = re.compile(r"[A-Za-z]")


def text(s):
    s = re.sub(r"<br\s*/?>|</p>", "\n", s or "", flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    return "\n".join(l.strip() for l in s.split("\n") if l.strip())


def synopsis(rendered):
    """The site writes the synopsis twice, English then Persian, split by a rule: keep the Persian."""
    for part in re.split(r"<hr[^>]*>", rendered or "", flags=re.I):
        t = text(part)
        if PERSIAN.search(t):
            return t
    return text(rendered)


# ------------------------------------------------------------------ Persian dates

JALALI_MONTHS = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]
MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def jalali_date(s):
    m = re.match(r"^([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})$", s.strip())
    mon = m and MONTHS.get(m.group(1).lower())
    if not mon:
        return ""
    gy, gd = int(m.group(3)), int(m.group(2))
    before = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = gy + 1 if mon > 2 else gy
    days = 355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400 + gd + before[mon - 1]
    jy = -1595 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    jm = 1 + days // 31 if days < 186 else 7 + (days - 186) // 30
    jd = 1 + days % 31 if days < 186 else 1 + (days - 186) % 30
    return f"{str(jd).translate(FA_DIGITS)} {JALALI_MONTHS[jm - 1]} {str(jy).translate(FA_DIGITS)}"


# ------------------------------------------------------------------ the first site

EP = re.compile(r"class=['\"]numerando['\"]>\s*(\d+)\s*-\s*(\d+)\s*</div>\s*<div class=['\"]episodiotitle['\"]>"
                r"\s*<a href=['\"]([^'\"]+)['\"]>([^<]*)</a>\s*(?:<span class=['\"]date['\"]>([^<]*)</span>)?")
THUMB = re.compile(r"data-src=['\"]([^'\"]+)['\"]")


def episodes(show_slug):
    """A series page's episodes, season by season: [{s, n, slug, t, d, img}], or None if unreadable."""
    page = get(f"{SITE}/tvshows/{show_slug}/")
    if page is None:
        return None
    start = page.find("id='seasons'")
    if start < 0:
        start = page.find('id="seasons"')
    out = []
    if start < 0:
        return out
    for chunk in re.split(r"<li class=['\"]mark-", page[start:]):
        m = EP.search(chunk)
        if not m:
            continue
        href = m.group(3).rstrip("/")
        t = html.unescape(m.group(4)).strip()
        th = THUMB.search(chunk[:m.start()])
        out.append({"s": int(m.group(1)), "n": int(m.group(2)), "slug": href.rsplit("/", 1)[-1],
                    "t": t if PERSIAN.search(t) and not LATIN.search(t) else "",
                    "d": jalali_date(m.group(5) or ""), "img": th.group(1) if th else ""})
    return out


def episode_ids(known, full):
    """Episode page name -> post id, newest first, until a page that is all known (or everything)."""
    page = 1
    while True:
        body = get(f"{API}episodes?per_page=100&page={page}&orderby=date&order=desc&_fields=id,slug")
        if not body:
            break
        arr = json.loads(body)
        if not arr:
            break
        new = 0
        for o in arr:
            if o.get("slug") and known.get(o["slug"]) != o["id"]:
                known[o["slug"]] = o["id"]
                new += 1
        if not full and new == 0:
            break
        page += 1
    return known


def synopses(kind, have, ids_wanted, full):
    """Synopses by post id: every title when full, else only the ones not had yet."""
    page = 1
    while True:
        body = get(f"{API}{kind}?per_page=100&page={page}&orderby=date&order=desc&_fields=id,content")
        if not body:
            break
        arr = json.loads(body)
        if not arr:
            break
        fresh = 0
        for o in arr:
            k = str(o["id"])
            if full or k not in have:
                have[k] = synopsis((o.get("content") or {}).get("rendered", ""))
                fresh += 1
        if not full and fresh == 0 and all(str(i) in have for i in ids_wanted):
            break
        page += 1
    return have


# ------------------------------------------------------------------ the second site

SEASON = re.compile(r"Season\s+0*(\d+)\s*<")
ITEM = re.compile(r'href="[^"]*/watch/[\w-]+\.html\?key=(\w+)"[^>]*>[\s\S]{0,400}?<figcaption[^>]*>([^<]*)<')
FA_TO_WEST = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")


def second_episodes(page_name):
    """The second site's series page: [[season, number, key], ...] season by season, or None."""
    page = get(f"{SECOND}/watch/{page_name}.html", ua=UA_SECOND)
    if page is None:
        return None
    marks = [(m.start(), int(m.group(1))) for m in SEASON.finditer(page)]
    start = marks[0][0] if marks else page.find("owl-carousel")
    if start < 0:
        return []
    out, seen = [], set()
    for m in ITEM.finditer(page, start):
        season = 1
        for at, s in marks:
            if at < m.start():
                season = s
        n = re.search(r"(\d+)\D*$", m.group(2).translate(FA_TO_WEST))
        n = int(n.group(1)) if n else 0
        if n and (season, n) not in seen:
            seen.add((season, n))
            out.append([season, n, m.group(1)])
    return sorted(out)


# ------------------------------------------------------------------ main

def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_if_changed(path, obj):
    body = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == body:
                return False
    except Exception:
        pass
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(body)
    os.replace(path + ".tmp", path)
    return True


def main():
    os.makedirs(OUT, exist_ok=True)
    cat = load(os.path.join(FEED_DIR, "catalog.json"), None)
    if not cat:
        print("no catalog.json", file=sys.stderr)
        return
    second = load(os.path.join(FEED_DIR, "second.json"), {"shows": {}, "movies": {}})
    st = load(STATE, {})
    # what the t/ files already hold
    syn, eps_of, sec_of = {}, {}, {}
    for f in os.listdir(OUT):
        if not f.endswith(".json"):
            continue
        o = load(os.path.join(OUT, f), None)
        if not o:
            continue
        k = f[:-5]
        if "o" in o:
            syn[k] = o["o"]
        if o.get("eps"):
            eps_of[k] = [{x: e[x] for x in ("s", "n", "slug", "t", "d", "img")} for e in o["eps"]]
        if o.get("second", {}).get("eps") is not None:
            sec_of[k] = o["second"]
    now = time.time()
    full_day = now - st.get("full", 0) > DAY
    hour = int(now // 3600)

    # synopses and episode ids
    try:
        for kind in ("movies", "tvshows"):
            syn = synopses(kind, syn, [it["id"] for it in cat[kind]], full_day)
    except Exception as e:
        print(f"synopses: {e}", file=sys.stderr)
    ids = load(IDS, {})
    try:
        ids = episode_ids(ids, full_day or not ids)
    except Exception as e:
        print(f"episode ids: {e}", file=sys.stderr)

    # which series to read this run: new episodes (the newest-episodes list), new series, a share
    fresh = {f["id"] for f in cat.get("featured", [])[:30]}
    read_at = st.get("read", {})
    series = cat["tvshows"]
    todo = [it for i, it in enumerate(series)
            if it["id"] in fresh or str(it["id"]) not in eps_of or i % 24 == hour % 24
            or now - read_at.get(str(it["id"]), 0) > 2 * DAY]
    print(f"series to read: {len(todo)} of {len(series)}")
    for it in todo:
        k = str(it["id"])
        try:
            eps = episodes(it["s"])
            if eps is not None:
                eps_of[k] = eps
                read_at[k] = now
        except Exception as e:
            print(f"  {it['s']}: {e}", file=sys.stderr)
        page = second.get("shows", {}).get(it["s"])
        if page:
            try:
                sec = second_episodes(page)
                if sec is not None:
                    sec_of[k] = {"page": page, "eps": sec}
            except Exception as e:
                print(f"  second {page}: {e}", file=sys.stderr)
        elif k in sec_of:
            del sec_of[k]

    # the files
    written = 0
    wanted = set()
    for kind in ("movies", "tvshows"):
        for it in cat[kind]:
            k = str(it["id"])
            wanted.add(k + ".json")
            o = {"o": syn.get(k, "")}
            if kind == "tvshows":
                o["eps"] = [dict(e, id=ids.get(e["slug"], 0)) for e in eps_of.get(k, [])]
                if k in sec_of:
                    o["second"] = sec_of[k]
            else:
                page = second.get("movies", {}).get(k)
                if page:
                    o["second"] = {"page": page}
            if write_if_changed(os.path.join(OUT, k + ".json"), o):
                written += 1
    for f in os.listdir(OUT):
        if f.endswith(".json") and f not in wanted:
            os.remove(os.path.join(OUT, f))

    # read times to the minute, one series per line: an hourly change is a few small lines
    st = {"full": int(now if full_day else st.get("full", 0)),
          "read": {k: int(v // 60 * 60) for k, v in sorted(read_at.items())}}
    with open(STATE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(st, f, indent=0, sort_keys=True)
    os.replace(STATE + ".tmp", STATE)
    with open(IDS + ".tmp", "w", encoding="utf-8") as f:
        json.dump(ids, f, indent=0, sort_keys=True)
    os.replace(IDS + ".tmp", IDS)
    missing_ids = sum(1 for e in eps_of.values() for x in e if not ids.get(x["slug"]))
    print(f"t/: {written} files written; {len(syn)} synopses; {len(ids)} episode ids "
          f"({missing_ids} episodes without one); {len(sec_of)} series on the second site")


if __name__ == "__main__":
    main()
