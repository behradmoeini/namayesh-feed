#!/usr/bin/env python3
"""Match the catalogue's titles to the second source (the live-TV site's series and film pages).

The catalogue, its order and its names stay as build_feed.py makes them; this only writes
FEED_DIR/second.json: {"shows": {catalogue show slug: page name}, "movies": {post id: page name}}
so the server can take episode lists and video from there when the first site is slow or down.

Each title's page carries its Persian name ("Serial Irani Yal - سریال ایرانی یال - …"); pages
already read are kept in FEED_DIR/second_titles.json, so an hourly run reads only new ones.
Titles match on the Persian name, or on the consonants of both the Latin and the Persian name
(the two sites spell "Sorkho Siah" / "Sorkh o Siyah", «یل» / «یال»). A name that fits more than
one catalogue title is left out rather than guessed.

Standard library only. Run after build_feed.py: python3 second_source.py
"""
import html
import json
import os
import re
import sys
import time
import urllib.request

BASE = "https://www.livefarsi.com"
FEED_DIR = os.environ.get("FEED_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
UA = "Mozilla/5.0 (Linux; Android 14; Google TV) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
SECTIONS = {"tvshows": "/serial.html", "movies": "/movies.html"}
MAX_PAGES = 120
WATCH = re.compile(r'href="' + re.escape(BASE) + r'/watch/([\w-]+)\.html"')
PAGE = re.compile(r'href="(' + re.escape(BASE) + r'/(?:tv-series|movies|serial)/\d+\.html)"')
DESC = re.compile(r'(Serial|Film) Irani (.+?) - (?:سریال|فیلم) ایرانی (.+?) - LiveFarsi')
TITLE = re.compile(r'<h1[^>]*>(.*?)</h1>', re.S)


def fetch(url, tries=2):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=25) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2)
    raise last


def crawl(kind):
    """Every title page linked from a section's pages, following its page links."""
    seen_pages, todo, slugs = set(), [BASE + SECTIONS[kind]], []
    while todo and len(seen_pages) < MAX_PAGES:
        url = todo.pop(0)
        if url in seen_pages:
            continue
        seen_pages.add(url)
        try:
            h = fetch(url)
        except Exception as e:  # noqa: BLE001
            print(f"  {url}: {e}", file=sys.stderr)
            continue
        for s in WATCH.findall(h):
            if s not in slugs:
                slugs.append(s)
        for p in PAGE.findall(h):
            if p not in seen_pages:
                todo.append(p)
        time.sleep(0.3)
    print(f"{kind}: {len(slugs)} titles on {len(seen_pages)} pages")
    return slugs


PAGE_TITLE = re.compile(r"<title>(.*?)</title>", re.S)
# "Serial Irani Yal - سریال ایرانی یال - LiveFarsi", "Forat - Serial سریال ایرانی فرات - Watch on …",
# "Jazire Rangin فیلم ایرانی جزیره رنگین", "Watch online Siavash - سریال سیاوش - Watch on LiveFarsi"
FA_NAME = re.compile(r"(سریال|فیلم)(?:\s+ایرانی)?\s+([^-–|]+?)\s*(?:[-–|]|$)")


def read_title(slug):
    h = html.unescape(fetch(f"{BASE}/watch/{slug}.html"))
    t = PAGE_TITLE.search(h)
    title = re.sub(r"\s+", " ", t.group(1)).strip() if t else ""
    m = FA_NAME.search(title) or DESC.search(h)
    h1 = TITLE.search(h)
    latin = re.sub(r"<[^>]+>", "", h1.group(1)).strip() if h1 else ""
    latin = re.sub(r"\s+(HD|Kamel|Full)$", "", latin, flags=re.I)
    if not m:
        return {"kind": "", "latin": latin, "fa": ""}
    if m.re is DESC:
        return {"kind": "tvshows" if m.group(1) == "Serial" else "movies", "latin": m.group(2).strip(), "fa": m.group(3).strip()}
    return {"kind": "tvshows" if m.group(1) == "سریال" else "movies", "latin": latin, "fa": m.group(2).strip()}


def fa_norm(s):
    s = (s or "").replace("ي", "ی").replace("ك", "ک").replace("آ", "ا").replace("ة", "ه").replace("ۀ", "ه")
    return re.sub(r"[\s‌‏‎\-_.:،,!?؟«»()\"']", "", s)


def fa_skel(s):
    return fa_norm(s).replace("ا", "")


def latin_skel(s):
    """Consonants and digits: "Sorkho Siah" and "Sorkh o Siyah" -> "srxs"; "Joker 2" keeps its 2."""
    s = (s or "").lower().replace("kh", "x").replace("sh", "c").replace("ch", "c").replace("gh", "q")
    return re.sub(r"[^a-z0-9]", "", s).translate(str.maketrans("", "", "aeiouyh"))


def latin_exact(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


FA_PREFIX = re.compile(r"^(طنز|کمدی|انیمیشن)(\s+ایرانی)?\s+")
ONE_SEASON = re.compile(r"فصل|fasl|season", re.I)


def clean_fa(s):
    return FA_PREFIX.sub("", (s or "").strip())


def index(items, keyfn):
    out = {}
    for it in items:
        k = keyfn(it)
        if k:
            out.setdefault(k, []).append(it)
    return out


def main():
    os.makedirs(FEED_DIR, exist_ok=True)
    cat = json.load(open(os.path.join(FEED_DIR, "catalog.json"), encoding="utf-8"))
    state_file = os.path.join(FEED_DIR, "second_titles.json")
    try:
        titles = json.load(open(state_file, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        titles = {}

    listed = {k: crawl(k) for k in SECTIONS}
    new = 0
    for kind, slugs in listed.items():
        for s in slugs:
            if s in titles and titles[s].get("fa"):
                continue
            try:
                t = read_title(s)
            except Exception as e:  # noqa: BLE001
                print(f"  {s}: {e}", file=sys.stderr)
                continue
            t["kind"] = t["kind"] or kind
            titles[s] = t
            new += 1
            time.sleep(0.3)
            if new % 100 == 0:
                json.dump(titles, open(state_file, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(titles, open(state_file, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"read {new} new title pages, {len(titles)} known")

    # Tiers, each used only when it points at exactly one catalogue title: the Persian name; the
    # consonants of the Latin and Persian names; the Latin name; its consonants (4 or more).
    # A page for one season of a series ("… فصل چهارم", "…-fasl3-…") is left out: its episode
    # numbers are not the whole series'.
    out = {"shows": {}, "movies": {}, "built": int(time.time())}
    for kind, key in (("tvshows", "shows"), ("movies", "movies")):
        items = [it for it in (cat.get(kind) or []) if it.get("t") or it.get("fa")]
        tiers = [
            (lambda t: fa_norm(clean_fa(t["fa"])), index(items, lambda it: fa_norm(it.get("fa")))),
            (lambda t: latin_skel(t["latin"]) + "|" + fa_skel(clean_fa(t["fa"])) if t["fa"] else "",
             index(items, lambda it: latin_skel(it.get("t")) + "|" + fa_skel(it.get("fa")) if it.get("fa") else "")),
            (lambda t: latin_exact(t["latin"]), index(items, lambda it: latin_exact(it.get("t")))),
            (lambda t: latin_skel(t["latin"]) if len(latin_skel(t["latin"])) >= 4 else "",
             index(items, lambda it: latin_skel(it.get("t")))),
        ]
        used = {}
        for s, t in titles.items():
            if t.get("kind") != kind:
                continue
            if kind == "tvshows" and (ONE_SEASON.search(t.get("fa") or "") or ONE_SEASON.search(s)):
                continue
            hit = None
            for keyfn, idx in tiers:
                k = keyfn(t)
                if k and len(idx.get(k, [])) == 1:
                    hit = idx[k][0]
                    break
                if k and len(idx.get(k, [])) > 1:
                    break  # ambiguous at this tier: do not fall through to a looser one
            if not hit:
                continue
            ref = hit["s"] if kind == "tvshows" else str(hit["id"])
            used.setdefault(ref, s)
        out[key] = used
        print(f"{kind}: {len(used)} of {len(items)} catalogue titles matched")
    tmp = os.path.join(FEED_DIR, "second.json.tmp")
    json.dump(out, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, os.path.join(FEED_DIR, "second.json"))


if __name__ == "__main__":
    main()
