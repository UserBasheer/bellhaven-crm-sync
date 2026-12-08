"""Scrape every Bellhaven community from the public website.

Two sources are crawled, because the directory alone is incomplete:
  1. /communities?page=N  (follow "Next" until it stops)
  2. every /communities/<slug> link found on the home page
     (e.g. a newly acquired community announced in a banner but not yet in the directory)
Each detail page is then parsed for name, address, care offerings, administrator, phone.
"""
import json
import re
import sys
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

import config

DETAIL_RE = re.compile(r"^/communities/[a-z0-9-]+$")


def _soup(session, url):
    r = session.get(url, timeout=30)
    r.raise_for_status()
    return BeautifulSoup(r.text, "html.parser")


def discover_slugs(session, base):
    slugs, sources = [], {}

    def add(href, source):
        if DETAIL_RE.match(href) and href not in sources:
            slugs.append(href)
            sources[href] = source

    # 1. paginated directory
    url, seen_pages = urljoin(base, "/communities"), set()
    while url and url not in seen_pages:
        seen_pages.add(url)
        soup = _soup(session, url)
        for a in soup.select(".card h3 a[href]"):
            add(a["href"], "directory")
        nxt = next((a for a in soup.find_all("a", href=True) if "Next" in a.get_text()), None)
        url = urljoin(base, nxt["href"]) if nxt else None

    # 2. any community linked from the home page but missing from the directory
    for a in _soup(session, base + "/").find_all("a", href=True):
        add(a["href"], "homepage")

    return slugs, sources


def parse_detail(soup):
    fields = {}
    for dt in soup.select("dl.detail dt"):
        fields[dt.get_text(strip=True)] = dt.find_next_sibling("dd")

    addr_lines = list(fields["Address"].stripped_strings)  # ["1120 W Main St", "Owosso, MI 48867"]
    street = addr_lines[0]
    city, state_zip = addr_lines[-1].rsplit(",", 1)
    state, zip_code = state_zip.split()

    return {
        "name": soup.h1.get_text(strip=True),
        "street": street,
        "city": city.strip(),
        "state": state,
        "zip": zip_code,
        "care_offerings": [b.get_text(strip=True) for b in fields["Care Offerings"].select(".badge")],
        "administrator": fields["Administrator"].get_text(strip=True) if "Administrator" in fields else "",
        "phone": fields["Phone"].get_text(strip=True) if "Phone" in fields else "",
    }


def scrape(base=None):
    base = base or config.BASE_URL
    session = requests.Session()
    slugs, sources = discover_slugs(session, base)
    locations = []
    for href in slugs:
        loc = parse_detail(_soup(session, urljoin(base, href)))
        loc["slug"] = href.rsplit("/", 1)[-1]
        loc["url"] = urljoin(base, href)
        loc["found_via"] = sources[href]
        locations.append(loc)
    return locations


if __name__ == "__main__":
    locs = scrape()
    json.dump(locs, sys.stdout, indent=2)
    print(f"\n# {len(locs)} locations scraped", file=sys.stderr)
