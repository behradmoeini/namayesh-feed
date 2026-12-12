#!/usr/bin/env python3
"""Roku Search feed for Hengam TV: FEED_DIR/roku_search.json, in Roku's search feed spec
(https://developer.roku.com/docs/specs/search/search-feed.md). Roku reads it from this repository's
raw URL, so films and series of the catalogue show up when someone searches (or asks by voice) on a
Roku, with Hengam TV as a place to watch them. Choosing one opens the app through its deep link:
a film's contentId is its catalogue id (the site's post id), mediaType "movie" (plays). A series'
watch options come from its episodes, so each episode is an asset too; its contentId is
"<series id>_<episode id>", with mediaType "episode" (plays that episode) or "series" (opens the
series on it). roku/components/MainScene.brs handles both.

What Roku needs that catalog.json lacks, kept in search_state.json between runs:
- release year (the site's "dtyear" term; Persian-calendar years are turned into Western ones) and
  the English half of the site's synopsis: 100 titles per API request, new titles each run, all of
  them once a day;
- a film's or episode's length: read from the header of its video file (two small range requests),
  a capped number per run (films first), so the first few runs fill it in. One whose video cannot
  be had is left out, and so is a series with no episode left.

Run after build_feed.py and details.py (it reads catalog.json, state.json and t/<id>.json).
Standard library only.
"""
import html
import json
import os
import re
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

SITE = "https://farsiland.com"
API = SITE + "/wp-json/wp/v2/"
PLAY = "https://farsiplex.com/play-series"
PLAY_REFERER = "https://farsiplex.com/"
UA = "HengamTVFeed/1.0 (+catalogue for the TV app, by agreement with farsiland.com)"
PAUSE = 0.4
HERE = os.path.dirname(os.path.abspath(__file__))
FEED_DIR = os.environ.get("FEED_DIR") or HERE
OUT = os.path.join(FEED_DIR, "roku_search.json")
STATE = os.path.join(FEED_DIR, "search_state.json")
# Most time spent on lengths in one run: enough for the whole catalogue at once (about half an hour
# with 6 at a time); after that each run only reads the few new films.
DURATION_BUDGET_S = int(os.environ.get("DURATION_BUDGET_S") or "3600")
LENGTH_WORKERS = 6  # films whose length is read at the same time
RETRY_FAILED_AFTER_S = 7 * 86400
# A title whose uploads have no size of a shape Roku takes gets a 2:3 copy of its poster made here
# (rp/<id>.jpg, cropped at the sides or the top and bottom), served from this repository.
POSTER_DIR = os.path.join(FEED_DIR, "rp")
POSTER_URL = ("https://raw.githubusercontent.com/%s/main/rp/"
              % (os.environ.get("GITHUB_REPOSITORY") or "behradmoeini/namayesh-feed"))
POSTER_SIZE = (360, 540)
UPLOADS = SITE + "/wp-content/uploads/"

# Roku Search countries with a rating authority in Roku's schema; nothing is rated, so "NR".
COUNTRIES = ["us", "ca", "gb", "de", "au"]
RATINGS = [{"source": s, "value": "NR"} for s in ("MPAA", "CHVRS", "BBFC", "FSK", "ACB")]

# The site's genres -> Roku's list (anything else: drama).
GENRES = {
    "drama": "drama", "comedy": "comedy", "family": "entertainment", "crime": "crime",
    "action": "action", "romance": "romance", "adventure": "adventure", "documentary": "documentary",
    "war": "war", "thriller": "thriller", "mystery": "mystery", "history": "history",
    "fantasy": "fantasy", "talk show": "talk", "talk": "talk", "social": "drama", "kids": "children",
    "theater": "theater", "horror": "horror", "animation": "animated", "reality": "reality",
    "music": "music", "sport": "sports", "tv show": "entertainment", "tv series": "drama",
    "war & politics": "war", "tv movie": "drama", "sci-fi & fantasy": "science fiction",
    "musical": "musical", "science fiction": "science fiction", "mini series": "miniseries",
    "action & adventure": "action", "short film": "drama", "feature film": "drama",
}

_last = [0.0]


def request(url, data=None, headers=None, timeout=30):
    wait = PAUSE - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    h = {"User-Agent": UA, "Accept": "*/*"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.headers, r.read()
    finally:
        _last[0] = time.time()


def get_json(url):
    for attempt in range(3):
        try:
            return json.loads(request(url)[2].decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                return None
        except Exception:
            pass
        time.sleep(3 * (attempt + 1))
    return None


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_if_changed(path, obj, pretty=False):
    body = json.dumps(obj, ensure_ascii=False, indent=1 if pretty else None,
                      separators=None if pretty else (",", ":"))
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


# ------------------------------------------------------------------ text

PERSIAN = re.compile(r"[؀-ۿ]")


def plain(s):
    s = re.sub(r"<br\s*/?>|</p>", "\n", s or "", flags=re.I)
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    return " ".join(s.split())


def english_synopsis(rendered):
    """The site writes the synopsis twice, English then Persian, split by a rule: the English one."""
    for part in re.split(r"<hr[^>]*>", rendered or "", flags=re.I):
        t = plain(part)
        if t and not PERSIAN.search(t):
            return t
    return ""


def clip(s, n):
    s = " ".join((s or "").split()).rstrip("…").strip()
    if len(s) <= n:
        return s
    cut = s[: n - 1]
    if " " in cut[n // 2:]:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,.;:-") + "…"


# ------------------------------------------------------------------ year and English synopsis

def year_names():
    names, page = {}, 1
    while True:
        rows = get_json(API + "dtyear?per_page=100&_fields=id,name&page=%d" % page)
        if not rows:
            break
        for r in rows:
            names[r["id"]] = r["name"]
        if len(rows) < 100:
            break
        page += 1
    return names


def to_year(name):
    m = re.search(r"\d{4}", str(name or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")))
    if not m:
        return None
    y = int(m.group())
    if 1300 <= y <= 1500:  # Persian calendar: the year it mostly overlaps
        y += 621
    return y if 1900 <= y <= time.gmtime().tm_year + 1 else None


def refresh_meta(kind, ids, meta, years, posters):
    """Year, English synopsis and image for these ids, 100 per request. Many posters are attached
    to another post than their title's, so a title with no upload of its own Roku takes gets the
    best size of its poster, found by the poster's file name."""
    ids = list(ids)
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        rows = get_json(API + kind + "?per_page=100&_fields=id,dtyear,content&include="
                        + ",".join(str(x) for x in chunk))
        if rows is None:
            continue
        images = pick_images("parent=" + ",".join(str(x) for x in chunk), "post")
        missing = {poster_slug(posters.get(x)): x for x in chunk if x not in images and posters.get(x)}
        missing.pop("", None)
        if missing:
            by_slug = pick_images("slug=" + ",".join(urllib.parse.quote(k) for k in missing), "slug")
            for slug, url in by_slug.items():
                images[missing[slug]] = url
        for r in rows:
            ys = [to_year(years.get(t)) for t in (r.get("dtyear") or [])]
            ys = [y for y in ys if y]
            meta[str(r["id"])] = {
                "y": min(ys) if ys else None,
                "en": english_synopsis((r.get("content") or {}).get("rendered")),
                "img": images.get(r["id"], ""),
                "iv": IMAGE_RULES,
            }


# Roku Search takes a main image of 2:3 or 16:9, at most 1920x1080, and rejects the rest (its
# validator also rejects 3:4, though the spec lists it). Many of the site's posters are 600x840 or
# 600x800, so for each title the image comes from the sizes WordPress keeps of its uploads: a
# 2:3 poster first, else a 16:9 cover.
SHAPES = [(2 / 3, 0), (16 / 9, 1)]
IMAGE_RULES = 4  # raise when the choice above changes: every title then picks its image again


def shape(w, h):
    """-> (not exact, shape rank) for an image Roku takes, else None. Exact: within 0.5%."""
    if not w or not h or w > 1920 or h > 1080:
        return None
    for ratio, rank in SHAPES:
        off = abs(w / h - ratio) / ratio
        if off <= 0.015 and w >= (400 if rank == 1 else 180):
            return (off > 0.005, rank)
    return None


def best_size(m):
    """(rank, url) of the best size of one upload that Roku takes, else None."""
    details = m.get("media_details") or {}
    sizes = dict(details.get("sizes") or {})
    sizes["full"] = {"width": details.get("width"), "height": details.get("height"),
                     "source_url": m.get("source_url")}
    best = None
    for s in sizes.values():
        rank = shape(s.get("width"), s.get("height"))
        url = s.get("source_url")
        # Roku Search takes JPG and PNG only: a .webp image gets the title rejected.
        if rank is None or not url or url.lower().endswith(".webp"):
            continue
        key = rank + (-(s.get("width") or 0),)  # exact shape, poster before cover, then the biggest
        if best is None or key < best[0]:
            best = (key, url)
    return best


def pick_images(query, field):
    """media[field] -> the best image url among the uploads this query finds (every size of each)."""
    best = {}
    page = 1
    while True:
        rows = get_json(API + "media?per_page=100&_fields=post,slug,media_details,source_url&page=%d&%s"
                        % (page, query))
        if not rows:
            break
        for m in rows:
            b = best_size(m)
            if b and (m.get(field) not in best or b[0] < best[m[field]][0]):
                best[m[field]] = b
        if len(rows) < 100:
            break
        page += 1
    return {k: u for k, (r, u) in best.items()}


def poster_slug(path):
    """'2026/10/balit.jpg' -> 'balit', the upload's slug."""
    return (path or "").rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()


# ------------------------------------------------------------------ film length

def play_url(post_id):
    for q in ("720", "480", "1080"):
        try:
            body = request(PLAY, data=("q=%s&postid=%s" % (q, post_id)).encode(),
                           headers={"Referer": PLAY_REFERER,
                                    "Content-Type": "application/x-www-form-urlencoded"},
                           timeout=20)[2].decode("utf-8", "replace")
        except Exception:
            continue
        m = re.search(r'src:\s*\[\s*"([^"]*)"', body)
        if m and m.group(1):
            return m.group(1).replace("\\/", "/"), q
    return None, None


def read_range(url, start, length):
    status, headers, body = request(url, headers={"Range": "bytes=%d-%d" % (start, start + length - 1),
                                                  "Referer": PLAY_REFERER}, timeout=30)
    total = None
    cr = headers.get("Content-Range") or ""
    if "/" in cr and cr.rsplit("/", 1)[1].isdigit():
        total = int(cr.rsplit("/", 1)[1])
    return body, total


def mp4_seconds(url):
    """Length of an MP4 from its movie header: walk the top-level boxes with small reads."""
    pos, total = 0, None
    for _ in range(12):  # ftyp, free, mdat, moov... one small read per box
        buf, t = read_range(url, pos, 4096)
        total = total or t
        if len(buf) < 8:
            return None
        size, kind = struct.unpack(">I4s", buf[:8])
        hdr = 8
        if size == 1:
            size = struct.unpack(">Q", buf[8:16])[0]
            hdr = 16
        elif size == 0 and total:
            size = total - pos
        if kind == b"moov":
            j = buf.find(b"mvhd")
            if j < 0:
                return None
            if buf[j + 4] == 1:
                scale, dur = struct.unpack(">IQ", buf[j + 24:j + 36])
            else:
                scale, dur = struct.unpack(">II", buf[j + 16:j + 24])
            return round(dur / scale) if scale else None
        if size < hdr:
            return None
        pos += size
        if total and pos >= total:
            return None
    return None


def fill_lengths(movie_ids, lengths):
    now = int(time.time())
    todo = [i for i in movie_ids
            if str(i) not in lengths
            or (lengths[str(i)].get("s") is None and now - lengths[str(i)].get("at", 0) > RETRY_FAILED_AFTER_S)]
    started = time.time()

    def read_one(i):
        if time.time() - started > DURATION_BUDGET_S:
            return i, None  # out of time: left for the next run
        try:
            url, q = play_url(i)
            sec = mp4_seconds(url) if url and ".mp4" in url.lower().split("?")[0] else None
        except Exception:
            url, q, sec = None, None, None
        return i, {"s": sec, "q": q, "at": now}

    done = 0
    with ThreadPoolExecutor(LENGTH_WORKERS) as pool:
        for i, entry in pool.map(read_one, todo):
            if entry:
                lengths[str(i)] = entry
                done += 1
    left = len(todo) - done
    print("lengths: %d read this run, %d still to read" % (done, left))
    # The workflow starts another run straight away while some are left (see build.yml).
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write("lengths_left=%d\n" % left)


# ------------------------------------------------------------------ posters made here

def make_posters(wanted, made):
    """wanted: {id: poster path under uploads/}. Makes rp/<id>.jpg (2:3) for each, once per poster
    (made: id -> the path it was made from), and removes the ones no longer wanted.
    -> {id: url} of the posters there are."""
    try:
        from PIL import Image
    except ImportError:
        print("posters: no Pillow here, none made")
        return {}
    import io
    os.makedirs(POSTER_DIR, exist_ok=True)
    urls, new, failed = {}, 0, 0
    for pid, path in wanted.items():
        out = os.path.join(POSTER_DIR, "%s.jpg" % pid)
        if made.get(pid) != path or not os.path.exists(out):
            try:
                im = Image.open(io.BytesIO(request(UPLOADS + urllib.parse.quote(path))[2]))
                im = im.convert("RGB")
                w, h = im.size
                tw, th = POSTER_SIZE
                if w * th > h * tw:  # too wide: cut both sides
                    cw = h * tw // th
                    im = im.crop(((w - cw) // 2, 0, (w - cw) // 2 + cw, h))
                else:  # too tall: cut a little off the top, more off the bottom (titles sit low)
                    ch = w * th // tw
                    top = (h - ch) // 3
                    im = im.crop((0, top, w, top + ch))
                im.resize(POSTER_SIZE, Image.LANCZOS).save(out, "JPEG", quality=80, optimize=True,
                                                           progressive=True)
                made[pid] = path
                new += 1
            except Exception:
                failed += 1
                made.pop(pid, None)
                continue
        urls[pid] = POSTER_URL + "%s.jpg" % pid
    for name in os.listdir(POSTER_DIR):
        pid = name.rsplit(".", 1)[0]
        if name.endswith(".jpg") and pid not in wanted:
            os.remove(os.path.join(POSTER_DIR, name))
            made.pop(pid, None)
    print("posters: %d made here (%d new, %d failed)" % (len(urls), new, failed))
    return urls


# ------------------------------------------------------------------ feed

def genres_of(item, names):
    out = []
    for g in item.get("g") or []:
        r = GENRES.get((names.get(g) or "").lower())
        if r and r not in out:
            out.append(r)
    return out or ["drama"]


def asset(item, kind, meta, details, names, seconds):
    pid = str(item["id"])
    m = meta.get(pid) or {}
    fa_syn = clip((details.get("o") or ""), 500)
    en_syn = m.get("en") or ""
    year = m.get("y") or (int(item["d"][:4]) if item.get("d") else None)
    title_en = (item.get("t") or "").strip()
    title_fa = (item.get("fa") or "").strip()
    # A poster or cover of a shape Roku takes (pick_images), else a 2:3 copy made here (make_posters).
    poster = m.get("img") or item.get("rp") or ""
    if not title_en or not year or not poster or not (en_syn or fa_syn):
        return None
    # Every language with a title also needs a description and an image (Roku's rule). A long
    # description only when there is more than the short one: Roku rejects two with the same text.
    titles, shorts, longs, langs = [], [], [], []

    def add(title, syn, lang):
        titles.append({"value": clip(title, 200), "languages": [lang]})
        short, long_ = clip(syn, 200), clip(syn, 500)
        shorts.append({"value": short, "languages": [lang]})
        if long_ != short:
            longs.append({"value": long_, "languages": [lang]})
        langs.append(lang)

    if title_en and en_syn:
        add(title_en, en_syn, "en")
    if title_fa and fa_syn:
        add(title_fa, fa_syn, "fa")
    if not titles:  # an English title with only the Persian synopsis
        add(title_en, fa_syn, "fa")
    a = {
        "id": pid,
        "type": "movie" if kind == "movies" else "series",
        "titles": titles,
        "shortDescriptions": shorts,
        "releaseYear": year,
        "genres": genres_of(item, names),
        "tags": ["persian", "iranian"],
        "advisoryRatings": RATINGS,
        "images": [{"type": "main", "url": poster, "languages": langs}],
    }
    if longs:
        a["longDescriptions"] = longs
    if kind == "movies":
        a["durationInSeconds"] = seconds
        a["content"] = {"playOptions": [{"license": "free", "quality": "hd", "playId": pid}]}
    return a


def episode_play_id(series_id, ep_id):
    """The deep link's contentId for an episode: "<series id>_<episode id>". The app opens the
    series and starts that episode (roku/components/MainScene.brs, openLink)."""
    return "%s_%s" % (series_id, ep_id)


def episode_assets(series, eps, lengths, taken):
    """Roku Search lists a series' watch options from its episodes: one "episode" asset per episode
    whose length is known, with the series' descriptions and poster in the same languages."""
    out = []
    langs = [t["languages"][0] for t in series["titles"]]
    shorts = {d["languages"][0]: d["value"] for d in series["shortDescriptions"]}
    for e in eps:
        eid = str(e.get("id") or "")
        n = e.get("n")
        if not eid or eid in taken or not isinstance(n, int):
            continue
        sec = (lengths.get(eid) or {}).get("s")
        if not sec or sec < 60:
            continue
        titles, descs = [], []
        for lang in langs:
            name = ("قسمت %d" % n) if lang == "fa" else ("Episode %d" % n)
            titles.append({"value": name, "languages": [lang]})
            descs.append({"value": shorts[lang], "languages": [lang]})
        info = {"seriesId": series["id"], "episodeNumber": n}
        if isinstance(e.get("s"), int):
            info["seasonNumber"] = e["s"]
        out.append({
            "id": eid,
            "type": "episode",
            "titles": titles,
            "shortDescriptions": descs,
            "releaseYear": series["releaseYear"],
            "genres": series["genres"],
            "tags": series["tags"],
            "advisoryRatings": RATINGS,
            "images": series["images"],
            "episodeInfo": info,
            "durationInSeconds": sec,
            "content": {"playOptions": [{"license": "free", "quality": "hd",
                                         "playId": episode_play_id(series["id"], eid)}]},
        })
        taken.add(eid)
    return out


def main():
    catalog = load(os.path.join(FEED_DIR, "catalog.json"), None)
    if not catalog:
        print("no catalog.json")
        return 1
    st = load(os.path.join(FEED_DIR, "state.json"), {})
    dates = {}
    for kind in ("movies", "tvshows"):
        for it in st.get(kind) or []:
            dates[it["id"]] = it.get("d")
    state = load(STATE, {})
    meta = state.setdefault("meta", {})
    lengths = state.setdefault("lengths", {})
    now = int(time.time())
    full = now - state.get("meta_full_at", 0) > 86400

    years = year_names()
    for kind in ("movies", "tvshows"):
        ids = [it["id"] for it in catalog[kind]]
        want = ids if full else [i for i in ids if meta.get(str(i), {}).get("iv") != IMAGE_RULES]
        if want:
            refresh_meta(kind, want, meta, years, {it["id"]: it.get("p") for it in catalog[kind]})
    if full:
        state["meta_full_at"] = now

    # Each series' episodes (from its t/<id>.json): their lengths are read after the films'.
    episodes = {}
    for it in catalog["tvshows"]:
        details = load(os.path.join(FEED_DIR, "t", "%s.json" % it["id"]), {})
        episodes[it["id"]] = [e for e in details.get("eps") or [] if e.get("id")]
    fill_lengths([m["id"] for m in catalog["movies"]]
                 + [e["id"] for eps in episodes.values() for e in eps], lengths)

    # Titles with no image of their own of a shape Roku takes: a 2:3 copy of the poster. Films only
    # once their length is known (the rest are left out anyway).
    wanted = {}
    for kind in ("movies", "tvshows"):
        for it in catalog[kind]:
            pid = str(it["id"])
            if (meta.get(pid) or {}).get("img") or not it.get("p"):
                continue
            if kind == "movies" and ((lengths.get(pid) or {}).get("s") or 0) < 60:
                continue
            wanted[pid] = it["p"]
    made_urls = make_posters(wanted, state.setdefault("posters", {}))

    names = {g["id"]: g["n"] for g in catalog.get("genres") or []}
    assets, skipped = [], {"movies": 0, "tvshows": 0}
    taken = {str(it["id"]) for kind in ("movies", "tvshows") for it in catalog[kind]}
    n_episodes = 0
    for kind in ("movies", "tvshows"):
        for it in catalog[kind]:
            it = dict(it, d=dates.get(it["id"]), rp=made_urls.get(str(it["id"])))
            sec = None
            if kind == "movies":
                sec = (lengths.get(str(it["id"])) or {}).get("s")
                if not sec or sec < 60:
                    skipped[kind] += 1
                    continue
            details = load(os.path.join(FEED_DIR, "t", "%s.json" % it["id"]), {})
            a = asset(it, kind, meta, details, names, sec)
            if not a:
                skipped[kind] += 1
                continue
            if kind == "tvshows":
                eps = episode_assets(a, episodes.get(it["id"]) or [], lengths, taken)
                if not eps:  # a series with no playable episode has no watch option on Roku
                    skipped[kind] += 1
                    continue
                assets.append(a)
                assets.extend(eps)
                n_episodes += len(eps)
            else:
                assets.append(a)

    feed = {
        "version": "1",
        "defaultLanguage": "en",
        "defaultAvailabilityCountries": COUNTRIES,
        "assets": assets,
    }
    write_if_changed(STATE, state)
    changed = write_if_changed(OUT, feed)
    print("roku_search.json: %d assets, %d of them episodes (%d films and %d series left out)%s"
          % (len(assets), n_episodes, skipped["movies"], skipped["tvshows"],
             "" if changed else ", unchanged"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
