"""Reframed Gallery: paintings and photographs extended by hand to fill a 4K TV.

A free one-person collection (personal use only) of 3840x2160 images, mostly
public-domain works from Wikimedia Commons. It also carries modern work it
can't license, so this fails closed: a work is taken only when its artist's
page gives a death date and the work a date, both old enough to be public
domain. Anything undated stays out.

Every page carries schema.org JSON-LD, so the crawl reads the sitemap and
then each page once; parsed pages are cached, and later crawls fetch only
pages the sitemap has added.
"""

from __future__ import annotations

import datetime
import html
import json
import logging
import re
from collections.abc import Iterator
from pathlib import Path

from ..classify import seasons_for
from ..model import Work
from ..net import Http

log = logging.getLogger(__name__)

SITE = "https://www.reframed.gallery"
# First path segments that are listings, not artists.
LISTINGS = {"collections", "colors", "verticals", "recent", "artists", "next"}
# Life plus 70 years, counted from the January after the death.
DEATH_YEARS = 71
# US copyright: published works enter the public domain after 95 years.
MADE_YEARS = 96
_LD = re.compile(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL)
_LOC = re.compile(r"<loc>([^<]+)</loc>")


def latest_year(text: str | None) -> int | None:
    """The last four-digit year in a date like "1925-1931" or "c. 1891"."""
    years = re.findall(r"\b(1\d{3}|20\d{2})\b", text or "")
    return max(map(int, years)) if years else None


def _ld(text: str) -> dict | None:
    for block in _LD.findall(text):
        try:
            d = json.loads(html.unescape(block))
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("@type") in ("VisualArtwork", "Person"):
            return d
    return None


def _px(d: dict, key: str) -> int | None:
    m = re.match(r"(\d+)px$", str((d.get(key) or {}).get("name", "")))
    return int(m.group(1)) if m else None


class Reframed:
    name = "reframed"
    kind = "painting"  # photographs come through too, marked as such

    def __init__(self, cache_dir: Path, today: datetime.date | None = None):
        self.cache = cache_dir / "reframed" / "pages.json"
        self.today = today or datetime.date.today()
        self.failed: set[str] = set()  # this crawl's failed fetches

    def _load(self) -> dict[str, dict | None]:
        try:
            return json.loads(self.cache.read_text())
        except (OSError, ValueError):
            return {}

    def _save(self, pages: dict[str, dict | None]) -> None:
        self.cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache.with_suffix(".tmp")
        tmp.write_text(json.dumps(pages))
        tmp.replace(self.cache)

    def _page(self, http: Http, pages: dict, path: str) -> dict | None:
        """A page's JSON-LD, fetched once; a failed fetch is retried next crawl."""
        if path in self.failed:
            return None
        if path not in pages:
            try:
                pages[path] = _ld(http.get_text(SITE + path))
            except Exception as ex:  # noqa: BLE001 - skip it, keep crawling
                log.warning("reframed: %s: %s", path, ex)
                self.failed.add(path)
                return None
            if len(pages) % 50 == 0:
                self._save(pages)
        return pages[path]

    def _dead_long_enough(self, http: Http, pages: dict, artist: str) -> bool:
        d = self._page(http, pages, f"/{artist}") or {}
        death = latest_year(d.get("deathDate"))
        return death is not None and death <= self.today.year - DEATH_YEARS

    def iter_works(self, http: Http, limit: int) -> Iterator[Work]:
        paths = []
        for url in _LOC.findall(http.get_text(f"{SITE}/sitemap.xml")):
            path = html.unescape(url).removeprefix(SITE)
            parts = path.strip("/").split("/")
            if len(parts) == 2 and parts[0] not in LISTINGS:
                paths.append(path)
        pages = self._load()
        self.failed.clear()
        taken = 0
        try:
            for path in paths:
                artist, slug = path.strip("/").split("/")
                if not self._dead_long_enough(http, pages, artist):
                    continue
                d = self._page(http, pages, path)
                if (
                    not d
                    or d.get("@type") != "VisualArtwork"
                    or not d.get("contentUrl")
                ):
                    continue
                made = latest_year(d.get("dateCreated"))
                if made is None or made > self.today.year - MADE_YEARS:
                    continue
                if "size" not in d:
                    # Some pages leave the size out; read it off the image once.
                    size = (_px(d, "width"), _px(d, "height"))
                    if not all(size):
                        size = http.probe_image_size(d["contentUrl"])
                        if not size:
                            continue  # tried again next crawl
                    d["size"] = list(size)
                title = d.get("name") or "Untitled"
                photo = (d.get("artMedium") or "").lower() == "photograph"
                yield Work(
                    source=self.name,
                    source_id=f"{artist}.{slug}",
                    title=title,
                    artist=(d.get("artist") or {}).get("name"),
                    date=d.get("dateCreated"),
                    kind="photograph" if photo else "painting",
                    license="Public domain (Reframed edit, personal use)",
                    image_url=d["contentUrl"],
                    width=d["size"][0],
                    height=d["size"][1],
                    page_url=SITE + path,
                    tags=seasons_for(title),
                    description=d.get("description"),
                )
                taken += 1
                if taken >= limit:
                    return
        finally:
            self._save(pages)
