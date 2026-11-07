import datetime
import json

import httpx

from frame_art import pipeline
from frame_art.sources import reframed

SITE = reframed.SITE
CDN = "https://cdn.reframed.gallery/originals/"
TODAY = datetime.date(2026, 11, 7)


def sitemap(*paths: str) -> str:
    locs = "".join(f"<url><loc>{SITE}{p}</loc></url>" for p in paths)
    return f'<?xml version="1.0"?><urlset>{locs}</urlset>'


def page(data: dict) -> str:
    return (
        '<html><head><script type="application/ld+json">'
        f"{json.dumps(data)}</script></head><body></body></html>"
    )


def artwork(name, artist, created, file, medium=None, sized=True) -> str:
    d = {
        "@type": "VisualArtwork",
        "name": name,
        "artist": {"@type": "Person", "name": artist},
        "contentUrl": CDN + file,
        "description": f"{name}, by {artist}.",
        "width": {"@type": "Distance", "name": "3840px"},
        "height": {"@type": "Distance", "name": "2160px"},
    }
    if not sized:
        del d["width"], d["height"]
    if created is not None:
        d["dateCreated"] = created
    if medium:
        d["artMedium"] = medium
    return page(d)


def person(name, death) -> str:
    d = {"@type": "Person", "name": name, "birthDate": "1800"}
    if death is not None:
        d["deathDate"] = death
    return page(d)


class FakeHttp:
    def __init__(self, pages: dict[str, str]):
        self.pages, self.calls = pages, []
        self.sizes: dict[str, tuple[int, int]] = {}

    def probe_image_size(self, url: str) -> tuple[int, int] | None:
        self.calls.append(url)
        return self.sizes.get(url)

    def get_text(self, url: str, **kw) -> str:
        self.calls.append(url)
        if url not in self.pages:
            req = httpx.Request("GET", url)
            raise httpx.HTTPStatusError(
                "404", request=req, response=httpx.Response(404, request=req)
            )
        return self.pages[url]


PAGES = {
    f"{SITE}/sitemap.xml": sitemap(
        "/collections",
        "/collections/autumn",
        "/claude-monet",
        "/claude-monet/haystacks",
        "/claude-monet/undated",
        "/lewis-hine/child-laborer",
        "/andy-warhol/soup",
        "/nasa/earthrise",
        "/john-sloan/late",
    ),
    f"{SITE}/claude-monet": person("Claude Monet", "1926"),
    f"{SITE}/claude-monet/haystacks": artwork(
        "Haystacks, end of Summer", "Claude Monet", "1891",
        "Claude%20Monet%20-%20Haystacks%20-%20reframed.jpg",
    ),
    f"{SITE}/claude-monet/undated": artwork("Undated", "Claude Monet", None, "u.jpg"),
    f"{SITE}/lewis-hine": person("Lewis Hine", "1940"),
    f"{SITE}/lewis-hine/child-laborer": artwork(
        "Child laborer", "Lewis Hine", "1908", "hine.jpg", medium="Photograph"
    ),
    f"{SITE}/andy-warhol": person("Andy Warhol", "1987"),
    f"{SITE}/andy-warhol/soup": artwork("Soup", "Andy Warhol", "1962", "w.jpg"),
    f"{SITE}/nasa": person("NASA", None),
    f"{SITE}/nasa/earthrise": artwork("Earthrise", "NASA", "1968", "n.jpg"),
    # Dead long enough, but this work is too recent for the US.
    f"{SITE}/john-sloan": person("John Sloan", "1951"),
    f"{SITE}/john-sloan/late": artwork("Late", "John Sloan", "1940", "s.jpg"),
}  # fmt: skip


def crawl(tmp_path, pages=PAGES, limit=100):
    http = FakeHttp(pages)
    src = reframed.Reframed(tmp_path, today=TODAY)
    return list(src.iter_works(http, limit)), http


def test_takes_only_works_dated_and_by_artists_dead_long_enough(tmp_path):
    works, _ = crawl(tmp_path)
    assert [w.key for w in works] == [
        "reframed:claude-monet.haystacks",
        "reframed:lewis-hine.child-laborer",
    ]


def test_work_fields(tmp_path):
    works, _ = crawl(tmp_path)
    monet, hine = works
    assert (monet.title, monet.artist, monet.date, monet.kind) == (
        "Haystacks, end of Summer", "Claude Monet", "1891", "painting",
    )  # fmt: skip
    assert monet.image_url == CDN + "Claude%20Monet%20-%20Haystacks%20-%20reframed.jpg"
    assert (monet.width, monet.height) == (3840, 2160)
    assert monet.page_url == f"{SITE}/claude-monet/haystacks"
    assert monet.description == "Haystacks, end of Summer, by Claude Monet."
    assert hine.kind == "photograph"


def test_a_date_range_counts_by_its_latest_year():
    assert reframed.latest_year("1925-1931") == 1931
    assert reframed.latest_year("c. 1891") == 1891
    assert reframed.latest_year("unknown") is None


def test_second_crawl_reads_only_the_sitemap(tmp_path):
    crawl(tmp_path)
    works, http = crawl(tmp_path)
    assert len(works) == 2
    assert http.calls == [f"{SITE}/sitemap.xml"]


def test_a_failed_page_is_skipped_and_tried_again_next_crawl(tmp_path):
    pages = dict(PAGES)
    del pages[f"{SITE}/lewis-hine/child-laborer"]
    works, _ = crawl(tmp_path, pages)
    assert [w.key for w in works] == ["reframed:claude-monet.haystacks"]
    works, http = crawl(tmp_path)
    assert len(works) == 2
    assert f"{SITE}/lewis-hine/child-laborer" in http.calls


def test_a_missing_size_is_read_off_the_image_once(tmp_path):
    pages = {
        f"{SITE}/sitemap.xml": sitemap("/claude-monet/tall"),
        f"{SITE}/claude-monet": person("Claude Monet", "1926"),
        f"{SITE}/claude-monet/tall": artwork(
            "Tall", "Claude Monet", "1890", "t.jpg", sized=False
        ),
    }
    http = FakeHttp(pages)
    src = reframed.Reframed(tmp_path, today=TODAY)
    assert list(src.iter_works(http, 10)) == []  # the probe failed: skipped
    http.sizes[CDN + "t.jpg"] = (2160, 3840)
    (w,) = src.iter_works(http, 10)
    assert (w.width, w.height) == (2160, 3840)
    http.calls.clear()
    assert len(list(src.iter_works(http, 10))) == 1
    assert http.calls == [f"{SITE}/sitemap.xml"]


def test_limit_counts_only_works_taken(tmp_path):
    works, _ = crawl(tmp_path, limit=1)
    assert [w.key for w in works] == ["reframed:claude-monet.haystacks"]


def test_thumbnails_and_previews_are_resized_by_the_cdn(tmp_path):
    (w, _), _ = crawl(tmp_path)
    resized = "https://cdn.reframed.gallery/cdn-cgi/image/width={}/originals/"
    name = "Claude%20Monet%20-%20Haystacks%20-%20reframed.jpg"
    assert pipeline.thumb_url(w) == resized.format(400) + name
    assert pipeline.preview_url(w) == resized.format(1920) + name
