#!/usr/bin/env python3
"""
Ecommerce News Scraper
Pulls latest articles from multiple ecommerce news sources via RSS feeds
(with HTML fallback), deduplicates, and saves as JSON + Markdown digest.

Usage:
    python3 ecommerce_scraper.py

Dependencies:
    pip install requests beautifulsoup4 lxml
"""

import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}

REQUEST_DELAY = 2  # seconds between requests to be respectful
REQUEST_TIMEOUT = 20
ARTICLES_PER_SOURCE = 5


# ---------------------------------------------------------------------------
# Fetching helpers
# ---------------------------------------------------------------------------

def fetch(url):
    """Fetch a URL, return response text or None on failure."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        return resp.text
    except requests.RequestException as e:
        print(f"  [ERROR] Failed to fetch {url}: {e}")
        return None


def strip_html(text):
    """Remove HTML tags from a string."""
    if not text:
        return ""
    return BeautifulSoup(text, "lxml").get_text(separator=" ", strip=True)


def extract_summary(text, sentences=2):
    """Extract first N sentences from text as a summary."""
    if not text:
        return "No summary available."
    text = re.sub(r"\s+", " ", strip_html(text)).strip()
    parts = re.split(r"(?<=[.!?])\s+", text)
    summary = " ".join(parts[:sentences])
    if summary and summary[-1] not in ".!?":
        summary += "."
    return summary if summary else "No summary available."


# ---------------------------------------------------------------------------
# RSS feed parsing (primary method — more reliable than HTML scraping)
# ---------------------------------------------------------------------------

def parse_rss(xml_text, source_name, base_url, limit=ARTICLES_PER_SOURCE):
    """Parse an RSS/Atom feed and return a list of article dicts."""
    articles = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return articles

    # Handle RSS 2.0
    ns = {"atom": "http://www.w3.org/2005/Atom",
          "content": "http://purl.org/rss/1.0/modules/content/",
          "dc": "http://purl.org/dc/elements/1.1/"}

    items = root.findall(".//item")
    if not items:
        # Try Atom format
        items = root.findall(".//{http://www.w3.org/2005/Atom}entry")

    for item in items[:limit]:
        # RSS 2.0 fields
        title = _text(item, "title") or _text(item, "{http://www.w3.org/2005/Atom}title")
        link = _text(item, "link") or _attr(item, "{http://www.w3.org/2005/Atom}link", "href")
        pub_date = (_text(item, "pubDate") or _text(item, "{http://www.w3.org/2005/Atom}published")
                    or _text(item, "{http://www.w3.org/2005/Atom}updated")
                    or _text(item, "{http://purl.org/dc/elements/1.1/}date"))
        description = (_text(item, "description")
                       or _text(item, "{http://purl.org/rss/1.0/modules/content/}encoded")
                       or _text(item, "{http://www.w3.org/2005/Atom}summary")
                       or _text(item, "{http://www.w3.org/2005/Atom}content"))

        if not title or not link:
            continue

        link = urljoin(base_url, link)
        articles.append({
            "headline": strip_html(title),
            "date": pub_date.strip() if pub_date else "",
            "source": source_name,
            "url": link,
            "summary": extract_summary(description),
        })

    return articles


def _text(element, tag):
    """Get text content of a child element, or empty string."""
    child = element.find(tag)
    return child.text if child is not None and child.text else ""


def _attr(element, tag, attr):
    """Get attribute of a child element."""
    child = element.find(tag)
    return child.get(attr, "") if child is not None else ""


# ---------------------------------------------------------------------------
# HTML scraping (fallback when RSS is unavailable)
# ---------------------------------------------------------------------------

def scrape_html_generic(html_text, source_name, base_url, limit=ARTICLES_PER_SOURCE):
    """Generic HTML article extractor — works across most news sites."""
    soup = BeautifulSoup(html_text, "lxml")
    articles = []

    # Try common article container selectors
    candidates = soup.select("article")
    if not candidates:
        candidates = soup.select("[class*='post'], [class*='article'], [class*='story'], [class*='card']")

    for item in candidates[:limit * 2]:  # grab extras in case some are invalid
        link_tag = item.select_one("a[href]")
        title_tag = item.select_one("h2, h3, h4, .entry-title, .post-title, .feed__title") or link_tag
        if not link_tag or not title_tag:
            continue

        title = title_tag.get_text(strip=True)
        url = link_tag.get("href", "")
        if not title or not url or "/tag/" in url or "/category/" in url:
            continue
        url = urljoin(base_url, url)

        date_tag = item.select_one("time, [class*='date'], [datetime]")
        pub_date = ""
        if date_tag:
            pub_date = date_tag.get("datetime", "") or date_tag.get_text(strip=True)

        desc_tag = item.select_one("p, .excerpt, .post-excerpt, .entry-summary, .feed__description")
        summary = extract_summary(desc_tag.get_text(strip=True) if desc_tag else "")

        articles.append({
            "headline": title,
            "date": pub_date,
            "source": source_name,
            "url": url,
            "summary": summary,
        })
        if len(articles) >= limit:
            break

    return articles


# ---------------------------------------------------------------------------
# Source definitions — RSS feed URL (preferred) + HTML fallback URL
# ---------------------------------------------------------------------------

SOURCES = [
    {
        "name": "Digital Commerce 360",
        "rss_url": "https://www.digitalcommerce360.com/feed/",
        "html_url": "https://www.digitalcommerce360.com/",
        "base_url": "https://www.digitalcommerce360.com/",
    },
    {
        "name": "PYMNTS",
        "rss_url": "https://www.pymnts.com/tag/ecommerce/feed/",
        "html_url": "https://www.pymnts.com/tag/ecommerce/",
        "base_url": "https://www.pymnts.com/",
    },
    {
        "name": "TechCrunch",
        "rss_url": "https://techcrunch.com/tag/e-commerce/feed/",
        "html_url": "https://techcrunch.com/tag/e-commerce/",
        "base_url": "https://techcrunch.com/",
    },
    {
        "name": "Retail Dive",
        "rss_url": "https://www.retaildive.com/feeds/news/",
        "html_url": "https://www.retaildive.com/",
        "base_url": "https://www.retaildive.com/",
    },
]


# ---------------------------------------------------------------------------
# Deduplication and sorting
# ---------------------------------------------------------------------------

def is_duplicate(a, b, threshold=0.65):
    """Check if two articles are likely duplicates based on headline similarity."""
    return SequenceMatcher(
        None, a["headline"].lower(), b["headline"].lower()
    ).ratio() > threshold


def deduplicate(articles):
    """Remove duplicate stories, keeping the first occurrence."""
    unique = []
    for article in articles:
        if not any(is_duplicate(article, existing) for existing in unique):
            unique.append(article)
    return unique


def parse_date_for_sorting(date_str):
    """Parse various date formats for sorting. Returns datetime or fallback."""
    if not date_str:
        return datetime.min

    # Try RFC 2822 (common in RSS feeds)
    try:
        return parsedate_to_datetime(date_str).replace(tzinfo=None)
    except (ValueError, TypeError):
        pass

    formats = [
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%SZ",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d",
        "%B %d, %Y",
        "%b %d, %Y",
        "%b. %d, %Y",
        "%m/%d/%Y",
        "%d %B %Y",
        "%d %b %Y",
    ]
    clean = re.sub(r"[+-]\d{2}:\d{2}$", "", date_str.strip())
    for fmt in formats:
        try:
            return datetime.strptime(clean, fmt)
        except ValueError:
            continue
    return datetime.min


def normalize_date_display(date_str):
    """Normalize a date string for display."""
    dt = parse_date_for_sorting(date_str)
    if dt == datetime.min:
        return date_str if date_str else "Date unavailable"
    return dt.strftime("%B %d, %Y")


# ---------------------------------------------------------------------------
# Output writers
# ---------------------------------------------------------------------------

def save_json(articles, filepath="ecommerce_news.json"):
    """Save articles as JSON."""
    output = {
        "generated_at": datetime.now().isoformat(),
        "total_articles": len(articles),
        "articles": articles,
    }
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    print(f"\nSaved JSON to {filepath}")


def save_markdown(articles, filepath="ecommerce_digest.md"):
    """Save articles as a clean markdown digest."""
    now = datetime.now().strftime("%B %d, %Y at %I:%M %p")
    lines = [
        "# Ecommerce News Digest",
        "",
        f"*Generated on {now}*",
        "",
        "---",
        "",
    ]
    for i, article in enumerate(articles, 1):
        date_display = normalize_date_display(article["date"])
        lines.extend([
            f"## {i}. {article['headline']}",
            "",
            f"**Source:** {article['source']} | **Date:** {date_display}",
            "",
            article["summary"],
            "",
            f"[Read full article]({article['url']})",
            "",
            "---",
            "",
        ])

    lines.append(f"*Total articles: {len(articles)}*\n")

    with open(filepath, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"Saved Markdown to {filepath}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print("=" * 60)
    print("  Ecommerce News Scraper")
    print("=" * 60)

    all_articles = []

    for i, source in enumerate(SOURCES):
        print(f"\n[{i+1}/{len(SOURCES)}] Scraping {source['name']}...")

        articles = []

        # Try RSS feed first
        print(f"  Trying RSS: {source['rss_url']}")
        rss_text = fetch(source["rss_url"])
        if rss_text:
            articles = parse_rss(rss_text, source["name"], source["base_url"])

        # Fall back to HTML scraping
        if not articles:
            print(f"  RSS failed or empty, trying HTML: {source['html_url']}")
            html_text = fetch(source["html_url"])
            if html_text:
                articles = scrape_html_generic(html_text, source["name"], source["base_url"])

        if articles:
            print(f"  Found {len(articles)} article(s)")
            for a in articles:
                headline_preview = a["headline"][:72]
                print(f"    - {headline_preview}{'...' if len(a['headline']) > 72 else ''}")
        else:
            print(f"  No articles found from {source['name']}")

        all_articles.extend(articles)

        # Polite delay between sources
        if i < len(SOURCES) - 1:
            print(f"  Waiting {REQUEST_DELAY}s before next request...")
            time.sleep(REQUEST_DELAY)

    print(f"\n{'=' * 60}")
    print(f"Total articles collected: {len(all_articles)}")

    # Deduplicate
    unique_articles = deduplicate(all_articles)
    removed = len(all_articles) - len(unique_articles)
    if removed:
        print(f"Removed {removed} duplicate(s)")
    print(f"Unique articles: {len(unique_articles)}")

    # Sort by date (newest first)
    unique_articles.sort(key=lambda a: parse_date_for_sorting(a["date"]), reverse=True)

    # Save outputs
    save_json(unique_articles)
    save_markdown(unique_articles)

    print("\nDone!")


if __name__ == "__main__":
    main()
