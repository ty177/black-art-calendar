"""Build New York and Los Angeles calendar feeds from Ty Ahmad-Taylor's
monthly Black Art Guide (BAG) posts on Substack.

Run:  python bag_calendar.py            (fetch the feed, save posts, rebuild calendars)
      python bag_calendar.py --offline  (rebuild from saved posts only)
"""

import calendar
import datetime as dt
import email.utils
import hashlib
import html
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from xml.etree import ElementTree

from bs4 import BeautifulSoup

FEED_URL = "https://tyahma.substack.com/feed"
ROOT = Path(__file__).resolve().parent
POSTS_DIR = ROOT / "posts"
DOCS_DIR = ROOT / "docs"

CITIES = {
    "nyc": {"match": re.compile(r"new york", re.I), "name": "New York",
            "file": "new-york.ics"},
    "la": {"match": re.compile(r"los angeles", re.I), "name": "Los Angeles",
           "file": "los-angeles.ics"},
}

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
SEASON_END = {"spring": (5, 31), "summer": (8, 31), "fall": (11, 30),
              "autumn": (11, 30), "winter": (2, 28)}
MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
YEAR = r"(?:,?\s*('?\d{4}|'?\d{2})(?!\d))?"
DATE_RE = re.compile(
    rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?\s*{MON}(?![a-z]){YEAR}"      # 6 Nov 2026
    rf"|{MON}\s+(\d{{1,2}})(?!\d)(?:st|nd|rd|th)?{YEAR}"               # Sept 13
    rf"|{MON}\s+(\d{{4}})"                                            # Sep 2027
    rf"|\b(spring|summer|fall|autumn|winter)\s+(\d{{4}})",             # Spring 2026
    re.I,
)
DAY_RANGE_RE = re.compile(rf"(?<!\d)(\d{{1,2}})\s*-\s*\d{{1,2}}\s*{MON}", re.I)


# ---------------------------------------------------------------- fetching

def fetch_feed():
    req = urllib.request.Request(FEED_URL, headers={
        "User-Agent": "Mozilla/5.0 (compatible; BlackArtGuideCalendar/1.0)"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def save_posts(feed_bytes):
    """Save each post in the feed to posts/<slug>.json so older posts are
    kept even after they drop out of the feed."""
    POSTS_DIR.mkdir(exist_ok=True)
    ns = {"content": "http://purl.org/rss/1.0/modules/content/"}
    root = ElementTree.fromstring(feed_bytes)
    saved = 0
    for item in root.iter("item"):
        link = (item.findtext("link") or "").strip()
        slug = link.rstrip("/").rsplit("/", 1)[-1] or "post"
        post = {
            "title": (item.findtext("title") or "").strip(),
            "link": link,
            "pubDate": (item.findtext("pubDate") or "").strip(),
            "html": item.findtext("content:encoded", namespaces=ns) or "",
        }
        path = POSTS_DIR / f"{slug}.json"
        new_text = json.dumps(post, ensure_ascii=False, indent=1)
        if not path.exists() or path.read_text(encoding="utf-8") != new_text:
            path.write_text(new_text, encoding="utf-8")
            saved += 1
    return saved


# ---------------------------------------------------------------- parsing

def clean(text):
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def norm(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def parse_one_date(m):
    """Return (month, day, year_or_None) for a DATE_RE match."""
    g = m.groups()
    if g[0]:
        day, mon, yr = g[0], g[1], g[2]
    elif g[3]:
        mon, day, yr = g[3], g[4], g[5]
    elif g[6]:
        mon, yr = g[6], g[7]
        return MONTHS[mon.lower().rstrip(".")], None, int(yr)
    else:
        mon_, day_ = SEASON_END[g[8].lower()]
        return mon_, day_, int(g[9])
    yr = int(yr.lstrip("'")) if yr else None
    if yr is not None and yr < 100:
        yr += 2000
    return MONTHS[mon.lower().rstrip(".")], int(day), yr


def make_date(month, day, year, end=False):
    if day is None:
        day = calendar.monthrange(year, month)[1] if end else 1
    day = min(day, calendar.monthrange(year, month)[1])
    return dt.date(year, month, day)


def parse_range(text, posted):
    """Turn '6 Nov-19 Dec', 'until 3 Jan 2027', '1-31 Oct' ... into
    (start, end, open_ended). start/end may be None. Returns None if no date."""
    t = text.lower().replace("–", "-").replace("—", "-")
    t = re.sub(r"\s+(to|until|till|thru|through)\s+", " - ", t)
    matches = list(DATE_RE.finditer(t))
    if not matches:
        return None
    parts = [parse_one_date(m) for m in matches]
    open_end = bool(re.search(r"ongoing|onwards?|tbd|indefinite", t))
    end_only = bool(re.match(r"\s*(until|till|thru|through|ongoing)\b", t)
                    or (len(matches) == 1
                        and not DAY_RANGE_RE.search(t)
                        and re.search(r"-\s*$", t[:matches[0].start()])))

    day_range = DAY_RANGE_RE.search(t)
    if day_range and len(parts) == 1:              # '1-31 Oct'
        m, d, y = parts[0]
        parts = [(m, int(day_range.group(1)), y), parts[0]]

    def resolve_start(m, d, y):
        if y is not None:
            return make_date(m, d, y)
        candidates = [make_date(m, d, posted.year + k) for k in (-1, 0, 1)]
        ok = [c for c in candidates
              if -300 <= (c - posted).days <= 190]
        ok = ok or candidates
        return min(ok, key=lambda c: abs((c - posted).days))

    def resolve_end(m, d, y, after):
        if y is not None:
            return make_date(m, d, y, end=True)
        for k in (-1, 0, 1, 2):
            c = make_date(m, d, after.year + k, end=True)
            if c >= after:
                return c
        return make_date(m, d, after.year + 1, end=True)

    if len(parts) >= 2:
        start = resolve_start(*parts[0])
        end = resolve_end(*parts[-1], after=start)
        return start, end, False
    m, d, y = parts[0]
    if end_only:
        return None, resolve_end(m, d, y, posted - dt.timedelta(days=45)), False
    start = resolve_start(m, d, y)
    if open_end:
        return start, None, True
    return start, start, False      # one-day event ('Saturday 21 March only')


TAG_RE = re.compile(r"^\s*(\[[^\]]*\]|\((?:[^()]*not black[^()]*)\))\s*", re.I)


def parse_line(text, links, posted):
    """Parse one listing line. Returns a dict or None if it has no dates."""
    raw = clean(text)
    tags = []
    rest = raw
    while True:
        m = TAG_RE.match(rest)
        if not m:
            break
        tags.append(m.group(1).strip("[]()").strip())
        rest = rest[m.end():]

    # find the date in parentheses: the last '( ... )' that holds a date
    date_info, date_span, date_text = None, None, ""
    for m in reversed(list(re.finditer(r"\(([^()]*)\)?", rest))):
        info = parse_range(m.group(1), posted)
        if info:
            date_info, date_span, date_text = info, m.span(), m.group(1).strip()
            break
    if not date_info:
        return None

    before = rest[:date_span[0]]
    after = rest[date_span[1]:]
    stars = (before + after).count("*")
    after = clean(after.replace("*", "").strip(" .|"))
    if after.lower().startswith("(highly recommended)"):
        after = after[len("(highly recommended)"):].strip()

    head = before.replace("*", "")
    head = re.sub(r"\s*\(Instagram[^)]*\)", "", head, flags=re.I)
    head = clean(head).rstrip(" ,.:;")
    head = re.sub(r"\s+([:,])", r"\1", head)
    venue = ""
    idx = head.rfind(" at ")
    if idx > 0:
        title, venue = head[:idx].strip(" ,"), head[idx + 4:].strip(" ,")
        if venue.lower().startswith("the "):
            venue = venue[4:]
        venue = venue[:1].upper() + venue[1:]
    else:
        title = head
    title = title.rstrip(" ,:")

    start, end, open_end = date_info
    return {
        "title": title or head,
        "venue": venue,
        "tags": tags,
        "stars": stars,
        "note": after,
        "dates_text": date_text,
        "start": start,
        "end": end,
        "open_end": open_end,
        "show_link": links.get("show", ""),
        "instagram": links.get("instagram", ""),
    }


def first_paragraph(li):
    p = li.find("p", recursive=False)
    return p if p is not None else li


def links_for(node):
    out = {}
    for a in node.find_all("a", href=True):
        label = clean(a.get_text())
        href = a["href"].split("?utm_")[0]
        if label.lower().startswith("instagram"):
            out.setdefault("instagram", href)
        elif a.find_parent("em") is not None or a.find("em") is not None:
            out.setdefault("show", href)
    if "show" not in out:
        for a in node.find_all("a", href=True):
            if not clean(a.get_text()).lower().startswith("instagram"):
                out["show"] = a["href"].split("?utm_")[0]
    return out


def parse_post(post, problems):
    posted = email.utils.parsedate_to_datetime(post["pubDate"]).date()
    soup = BeautifulSoup(post["html"], "html.parser")
    city, hood = None, ""
    shows = []
    for el in soup.find_all(["h1", "h2", "h3", "h4", "li"]):
        if el.name in ("h1", "h2"):
            text = clean(el.get_text())
            city = next((k for k, c in CITIES.items()
                         if c["match"].search(text)), None)
            hood = ""
            continue
        if city is None:
            continue
        if el.name in ("h3", "h4"):
            hood = clean(el.get_text())
            continue
        para = first_paragraph(el)
        text = clean(para.get_text())
        if not text or text.startswith(("“", '"')):
            continue
        show = parse_line(text, links_for(para), posted)
        if show is None:
            problems.append(f"{post['title']} | {CITIES[city]['name']} | {text[:160]}")
            continue
        if show["start"] is None:
            show["start"] = posted
            show["start_known"] = False
        else:
            show["start_known"] = True
        if show["end"] is not None and show["end"] < show["start"]:
            show["end"] = show["start"]
        show.update(city=city, hood=hood, post_title=post["title"],
                    post_link=post["link"], posted=posted)
        shows.append(show)
    return shows


def merge(shows):
    """Combine the same show listed in several monthly posts."""
    merged = []
    for s in sorted(shows, key=lambda s: s["posted"]):
        key = norm(s["title"])
        match = None
        for m in merged:
            if m["city"] != s["city"]:
                continue
            mkey = norm(m["title"])
            if (key and key == mkey) or (
                    m["end"] == s["end"] and key[:8] == mkey[:8] and key[:8]):
                match = m
                break
        if match is None:
            merged.append(dict(s))
            continue
        earliest = match["start"] if match["start_known"] else None
        if s["start_known"] and (earliest is None or s["start"] < earliest):
            earliest = s["start"]
        new = dict(s)           # latest listing wins for text and end date
        new["stars"] = max(s["stars"], match["stars"])
        new["show_link"] = s["show_link"] or match["show_link"]
        new["instagram"] = s["instagram"] or match["instagram"]
        if earliest is not None:
            new["start"], new["start_known"] = earliest, True
        else:
            new["start"] = min(s["start"], match["start"])
        merged[merged.index(match)] = new
    return merged


# ---------------------------------------------------------------- ICS output

def ics_escape(text):
    return (text.replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\n", "\\n"))


def fold(line):
    data = line.encode("utf-8")
    out, cur = [], b""
    for ch in line:
        b = ch.encode("utf-8")
        limit = 75 if not out else 74
        if len(cur) + len(b) > limit:
            out.append(cur)
            cur = b""
        cur += b
    out.append(cur)
    return "\r\n ".join(x.decode("utf-8") for x in out) if len(data) > 75 else line


def describe(s):
    lines = []
    if s["venue"]:
        lines.append(f"At {s['venue']}" + (f" ({s['hood']})" if s["hood"] else ""))
    lines.append(f"Dates: {s['dates_text']}")
    if s["stars"] >= 2:
        lines.append("★★ Ty has seen this show and highly recommends it.")
    elif s["stars"] == 1:
        lines.append("★ Ty has seen this show and recommends it.")
    other = [t for t in s["tags"] if not re.fullmatch(r"new[\s!\-ish]*", t, re.I)]
    if other:
        lines.append("Note: " + "; ".join(other))
    if s["note"]:
        lines.append(s["note"])
    if s["open_end"]:
        lines.append("No closing date announced.")
    if s.get("hours"):
        lines.append(open_days_text(s["hours"]) + ". " + s["hours"]["note"])
    if s["show_link"]:
        lines.append(f"Show details: {s['show_link']}")
    if s["instagram"]:
        lines.append(f"Instagram: {s['instagram']}")
    lines.append(f"From Ty Ahmad-Taylor's Black Art Guide ({s['post_title']}): {s['post_link']}")
    return "\n".join(lines)


def build_ics(city_key, shows, stamp):
    city = CITIES[city_key]
    out = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Black Art Guide//Show Calendar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:Black Art Guide calendar: {city['name']}",
        f"X-WR-CALDESC:Black art shows in {city['name']}, from Ty Ahmad-Taylor's "
        "monthly Black Art Guide on Substack (tyahma.substack.com)",
        "REFRESH-INTERVAL;VALUE=DURATION:PT6H",
        "X-PUBLISHED-TTL:PT6H",
    ]
    used = set()
    for s in sorted(shows, key=lambda s: (s["start"], s["title"])):
        uid = hashlib.sha1(f"{city_key}|{norm(s['title'])}".encode()).hexdigest()[:20]
        if uid in used:
            uid += s["start"].strftime("%Y%m%d")
        used.add(uid)
        end = s["end"] or s["start"]
        summary = s["title"]
        if s["stars"]:
            summary += " ★"
        location = ", ".join(x for x in (s["venue"], s["hood"], city["name"]) if x)
        ev = [
            "BEGIN:VEVENT",
            f"UID:{uid}@black-art-guide",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{s['start']:%Y%m%d}",
            f"DTEND;VALUE=DATE:{end + dt.timedelta(days=1):%Y%m%d}",
            f"SUMMARY:{ics_escape(summary)}",
            f"LOCATION:{ics_escape(location)}",
            f"DESCRIPTION:{ics_escape(describe(s))}",
            "TRANSP:TRANSPARENT",
        ]
        if s["show_link"]:
            ev.append(f"URL:{s['show_link']}")
        ev.append("END:VEVENT")
        out.extend(ev)
    out.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in out) + "\r\n"


# ---------------------------------------------------------------- images

IMAGES_FILE = ROOT / "images.json"
META_RE = re.compile(r"<meta\b[^>]*>", re.I)


def find_preview_image(url):
    """Return the page's own share image (og:image / twitter:image), or ''."""
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
        "Accept": "text/html,*/*"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        page = resp.read(600_000).decode("utf-8", "replace")
    found = {}
    for tag in META_RE.findall(page):
        key = re.search(r'(?:property|name)\s*=\s*["\']([^"\']+)', tag, re.I)
        val = re.search(r'content\s*=\s*["\']([^"\']+)', tag, re.I)
        if key and val:
            found.setdefault(key.group(1).lower(), html.unescape(val.group(1)).strip())
    img = (found.get("og:image") or found.get("og:image:url")
           or found.get("og:image:secure_url") or found.get("twitter:image") or "")
    if img:
        img = urllib.parse.urljoin(url, img)
    return img if img.startswith("https://") else ""


def update_images(shows):
    """Look up a preview image for each show page not looked up yet."""
    try:
        cache = json.loads(IMAGES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    looked = 0
    for s in shows:
        url = s["show_link"]
        if not url or url in cache or "instagram.com" in url:
            continue
        try:
            cache[url] = find_preview_image(url)
        except Exception as e:          # site down or blocking: try again next run
            print(f"  no image for {url}: {e}")
            continue
        looked += 1
    if looked:
        IMAGES_FILE.write_text(json.dumps(cache, indent=1, sort_keys=True), encoding="utf-8")
    print(f"Looked up {looked} new image(s); {sum(1 for v in cache.values() if v)} known.")
    return cache


# ---------------------------------------------------------------- opening days

DAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
MUSEUM_WORDS = re.compile(r"museum|moma|gallery of art|foundation|center|centre|library|institute|"
                          r"collection|whitney|guggenheim|getty|lacma|moca|broad|hammer|caam|icp", re.I)


def load_venues():
    try:
        return json.loads((ROOT / "venues.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"venues": []}


def venue_hours(show, venues):
    """Return the opening-day rules for a show's venue, or None if unknown."""
    name = show["venue"] or show["title"]
    city = CITIES[show["city"]]["name"]
    for v in venues.get("venues", []):
        if v.get("city") in (None, city) and v["match"].lower() in name.lower():
            if v.get("unknown"):
                return None
            closed = v.get("closed", [])
            dates = list(v.get("closed_dates", []))
            for a, b in v.get("closed_ranges", []):
                d, end = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
                while d <= end:
                    dates.append(d.isoformat())
                    d += dt.timedelta(days=1)
            return {"closed": closed, "closed_dates": sorted(set(dates)),
                    "open_dates": v.get("open", []), "source": v.get("source", ""),
                    "note": v.get("note", "Opening days from the venue's website, checked "
                                 + dt.date.fromisoformat(v.get("checked", "2026-12-17")).strftime("%-d %b %Y") + ".")}
    default = venues.get("default_gallery")
    if default and show["venue"] and not MUSEUM_WORDS.search(show["venue"]):
        return {"closed": default["closed"], "closed_dates": [], "open_dates": [],
                "source": "", "note": default["note"]}
    return None


def open_days_text(h):
    if not h or not h["closed"]:
        return "Open every day" if h else ""
    open_days = [i for i in range(7) if i not in h["closed"]]
    runs, start = [], None
    order = open_days[:]
    # print as ranges in week order starting Monday
    first = (max(h["closed"]) + 1) % 7
    week = [(first + i) % 7 for i in range(7)]
    seq = [d for d in week if d in order]
    groups, cur = [], []
    for d in seq:
        if cur and week.index(d) != week.index(cur[-1]) + 1:
            groups.append(cur)
            cur = []
        cur.append(d)
    if cur:
        groups.append(cur)
    parts = [DAY_NAMES[g[0]] if len(g) == 1 else f"{DAY_NAMES[g[0]]}–{DAY_NAMES[g[-1]]}" for g in groups]
    return "Open " + ", ".join(parts)


# ---------------------------------------------------------------- main

def main():
    if "--offline" not in sys.argv:
        print(f"Saved {save_posts(fetch_feed())} new or changed post(s).")
    posts = [json.loads(p.read_text(encoding="utf-8"))
             for p in sorted(POSTS_DIR.glob("*.json"))]
    problems, shows = [], []
    for post in posts:
        shows.extend(parse_post(post, problems))
    shows = merge(shows)

    venues = load_venues()
    for s_ in shows:
        s_["hours"] = venue_hours(s_, venues)

    images = {}
    if "--images" in sys.argv:
        images = update_images(shows)
    elif IMAGES_FILE.exists():
        images = json.loads(IMAGES_FILE.read_text(encoding="utf-8"))

    DOCS_DIR.mkdir(exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for key, city in CITIES.items():
        city_shows = [s for s in shows if s["city"] == key]
        new_ics = build_ics(key, city_shows, stamp)
        path = DOCS_DIR / city["file"]
        # only rewrite when something other than the timestamp changed
        if path.exists():
            old = re.sub(r"DTSTAMP:\S+", "", path.read_text(encoding="utf-8"))
            if old == re.sub(r"DTSTAMP:\S+", "", new_ics):
                print(f"{city['name']}: {len(city_shows)} shows (unchanged)")
                continue
        path.write_bytes(new_ics.encode("utf-8"))
        print(f"{city['name']}: {len(city_shows)} shows")

    export = []
    for s in sorted(shows, key=lambda s: (s["start"], s["title"])):
        export.append({
            "city": CITIES[s["city"]]["name"], "title": s["title"],
            "venue": s["venue"], "hood": s["hood"],
            "start": s["start"].isoformat(),
            "end": (s["end"] or s["start"]).isoformat(),
            "start_known": s["start_known"],
            "open_end": s["open_end"], "stars": s["stars"],
            "tags": [t for t in s["tags"]
                     if not re.fullmatch(r"new[\s!\-ish]*", t, re.I)],
            "note": s["note"], "show_link": s["show_link"],
            "instagram": s["instagram"], "post_title": s["post_title"],
            "image": images.get(s["show_link"], ""),
            "hours": s["hours"], "hours_text": open_days_text(s["hours"]),
            "post_link": s["post_link"],
        })
    new_json = json.dumps(export, ensure_ascii=False, indent=1)
    jpath = DOCS_DIR / "shows.json"
    if not jpath.exists() or jpath.read_text(encoding="utf-8") != new_json:
        jpath.write_text(new_json, encoding="utf-8")

    report = ["Lines in the New York and Los Angeles sections that had no dates",
              "and were left out of the calendars:", ""] + problems
    (ROOT / "skipped-lines.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(f"{len(problems)} line(s) skipped; see skipped-lines.txt")


if __name__ == "__main__":
    main()
