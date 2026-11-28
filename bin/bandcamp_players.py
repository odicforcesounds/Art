#!/usr/bin/env python3
"""
Bring every Bandcamp player on the site into one canonical shape.

Two jobs, both idempotent:

1. Rewrite each existing Bandcamp <iframe> to a single canonical embed:
   album + track, size=small, one bgcol/linkcol pair, minimal=true (which is
   what the 42px-tall .player CSS expects), transparent=true, loaded lazily,
   with a descriptive title and an https fallback link.

2. On every album index page, which until now carried no player at all, add a
   size=large album player (full tracklist) above the article, and the CSS
   rule it needs in that album's own stylesheet.

Run: python3 bin/bandcamp_players.py --dry-run   # report only
     python3 bin/bandcamp_players.py             # write
"""

import argparse
import glob
import os
import re

# One pair of colours, taken from the majority of the existing embeds.
CANON_BG = "333333"
CANON_LINK = "0f91ff"

# Capture the leading indentation so the rewrite keeps the line where it was.
IFRAME = re.compile(
    r"^(?P<indent>[ \t]*)(?P<tag><iframe[^>]*bandcamp\.com/EmbeddedPlayer[^>]*>.*?</iframe>)",
    re.S | re.M,
)
SRC = re.compile(r'src="([^"]*)"')
ANCHOR = re.compile(r'(<a\s[^>]*href=")([^"]*)("[^>]*>)(.*?)(</a>)', re.S)

ALBUM_CSS = """
/* ---- album player : full tracklist, loaded only when scrolled into view ---- */
.center {
  text-align: center;
}

.player-album {
  display: block;
  width: min(100%, 400px);
  /* Bandcamp's stock large embed is 472px tall, which hides the tracklist.
     Artwork is square, so the list gets the room the art width leaves over. */
  height: calc(min(100vw, 400px) + 240px);
  margin: 2rem auto 0;
  border: 0;
}
"""


def params(src):
    """Map the embed path onto its key=value pairs."""
    tail = src.split("EmbeddedPlayer/", 1)[1]
    out = {}
    for part in tail.split("/"):
        if "=" in part:
            key, value = part.split("=", 1)
            out[key] = value
    return out


HEX = re.compile(r"^[0-9a-fA-F]{3}$|^[0-9a-fA-F]{6}$")


def colour(value, fallback):
    """Keep a page's own colour when it is a real hex value, else use the default."""
    return value if value and HEX.match(value) else fallback


def canonical_src(p):
    """Rebuild the embed path in one fixed order, tolerating old typos."""
    bits = [
        "album=" + p["album"],
        "size=small",
        "bgcol=" + colour(p.get("bgcol"), CANON_BG),
        "linkcol=" + colour(p.get("linkcol"), CANON_LINK),
    ]
    # 'minimal' is what makes the small player render as a 42px bar.
    bits.append("minimal=true")
    if p.get("track"):
        bits.append("track=" + p["track"])
    bits.append("transparent=true")
    return "https://bandcamp.com/EmbeddedPlayer/" + "/".join(bits) + "/"


def is_album_player(tag):
    """The large album players are a different shape and are left alone."""
    src = SRC.search(tag).group(1)
    return 'class="player-album"' in tag or "size=large" in src or "track=" not in src


def rebuild_iframe(tag):
    """Return the canonical iframe, keeping the human-readable fallback link."""
    src = SRC.search(tag).group(1)
    p = params(src)

    inner = tag[tag.index(">") + 1:].rsplit("</iframe>", 1)[0]
    anchor = ANCHOR.search(inner)
    if anchor:
        href = anchor.group(2)
        href = "https://" + href[len("http://"):] if href.startswith("http://") else href
        label = anchor.group(4).strip()
        fallback = '%s%s%s%s%s' % (anchor.group(1), href, anchor.group(3), anchor.group(4), anchor.group(5))
        title = label or "Bandcamp player"
    else:
        fallback = inner
        title = "Bandcamp player"

    title = title.replace('"', "&quot;")

    # Some pages size the bar themselves; keep their declaration, otherwise use the base one.
    inline = re.search(r'style="([^"]*)"', tag)
    style = inline.group(1) if inline and re.search(r"(width|height)\s*[:=]", inline.group(1)) else "border: 0;"

    return (
        '<iframe title="%s" class="player" style="%s" loading="lazy" '
        'src="%s" seamless>%s</iframe>' % (title, style, canonical_src(p), fallback)
    )


def normalize_embeds(path, apply):
    text = open(path, encoding="utf-8").read()
    hits = []

    def sub(m):
        tag = m.group("tag")
        if is_album_player(tag):
            hits.append(False)
            return m.group(0)
        # Four spaces, matching every other body-level child on these pages.
        indent = "    " if m.group("indent") else ""
        new = indent + rebuild_iframe(tag)
        hits.append(m.group(0) != new)
        return new

    new_text = IFRAME.sub(sub, text)
    changed = sum(1 for h in hits if h)
    if apply and changed:
        open(path, "w", encoding="utf-8").write(new_text)
    return len(hits), changed


def album_facts(album_dir):
    """Album id and slug, read back from the album's own track pages."""
    ids, slugs = set(), set()
    for track in glob.glob(album_dir + "tracks/*/index.html"):
        text = open(track, encoding="utf-8").read()
        for m in IFRAME.finditer(text):
            p = params(SRC.search(m.group(0)).group(1))
            if p.get("album"):
                ids.add(p["album"])
            a = ANCHOR.search(m.group(0))
            if a:
                s = re.search(r"/album/([^/\"?]+)", a.group(2))
                if s:
                    slugs.add(s.group(1))
    if len(ids) != 1 or len(slugs) != 1:
        return None
    return ids.pop(), slugs.pop()


def album_name(page):
    text = open(page, encoding="utf-8").read()
    m = re.search(r"<title>(.*?)</title>", text, re.S)
    if not m:
        return None
    return re.sub(r"\s*by\s+Odicforce.*$", "", m.group(1).strip())


def add_album_player(page, apply):
    """Insert a large album player above the article, once."""
    text = open(page, encoding="utf-8").read()
    if "player-album" in text:
        return "already has album player"

    album_dir = os.path.dirname(page) + "/"
    facts = album_facts(album_dir)
    if not facts:
        return "SKIP: could not resolve a single album id/slug"
    album_id, slug = facts
    name = album_name(page) or "OdicforceSounds"

    src = ("https://bandcamp.com/EmbeddedPlayer/album=%s/size=large/bgcol=%s/linkcol=%s"
           "/tracklist=true/transparent=true/" % (album_id, CANON_BG, CANON_LINK))
    block = (
        '  <div class="center">\n'
        '    <iframe title="%s by OdicforceSounds" class="player-album" style="border: 0;" loading="lazy"\n'
        '      src="%s" seamless><a href="https://odicforcesounds.bandcamp.com/album/%s">%s</a></iframe>\n'
        '  </div>\n\n' % (name, src, slug, name)
    )

    anchor = re.search(r"^(\s*)<article", text, re.M)
    if not anchor:
        return "SKIP: no <article> to insert before"
    text = text[:anchor.start()] + block + text[anchor.start():]

    css = album_dir + "index.css"
    if os.path.exists(css):
        sheet = open(css, encoding="utf-8").read()
        if "player-album" not in sheet:
            text_sheet = sheet.rstrip("\n") + "\n" + ALBUM_CSS
            if apply:
                open(css, "w", encoding="utf-8").write(text_sheet)

    if apply:
        open(page, "w", encoding="utf-8").write(text)
    return "added album player (album %s)" % album_id


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    apply = not args.dry_run

    pages = sorted(glob.glob("**/*.html", recursive=True))
    seen = rewritten = 0
    for page in pages:
        n, c = normalize_embeds(page, apply)
        seen += n
        rewritten += c
        if n and c:
            print("normalize  %-70s %d/%d" % (page, c, n))
    print("\nembeds seen: %d   embeds rewritten: %d" % (seen, rewritten))

    print("\nalbum players:")
    for page in sorted(glob.glob("pages/Data/Audio/*/index.html")):
        print("  %-52s %s" % (page, add_album_player(page, apply)))

    if args.dry_run:
        print("\n(dry run: nothing written)")


if __name__ == "__main__":
    main()
