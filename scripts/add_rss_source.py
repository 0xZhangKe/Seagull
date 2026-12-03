#!/usr/bin/env python3
"""Add a feed to an existing OPML category, then commit and push it."""

import argparse
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urljoin
from xml.dom import Node, minidom
from xml.parsers.expat import ExpatError

if __package__:
    from .fetch_rss import DEFAULT_MAX_BYTES, atomic_write, download
    from .generate_catalog import normalize_feed_url
else:
    from fetch_rss import DEFAULT_MAX_BYTES, atomic_write, download
    from generate_catalog import normalize_feed_url


ROOT = Path(__file__).resolve().parents[1]
OPML = ROOT / "opml.xml"


def git(*args, capture=False):
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, text=True,
        stdout=subprocess.PIPE if capture else None,
    ).stdout


def feed_metadata(url):
    root = ET.fromstring(download(url, timeout=30, max_bytes=DEFAULT_MAX_BYTES))
    if root.tag.rsplit("}", 1)[-1] == "feed":
        channel = root
        link = next(
            (node.get("href") for node in root.findall("{*}link")
             if node.get("rel", "alternate") == "alternate" and node.get("href")),
            "",
        )
    else:
        channel = root.find("{*}channel")
        # RSS channels can also contain an Atom self link before their website link.
        link = channel.findtext(channel.tag[:-len("channel")] + "link") if channel is not None else ""
    title = channel.find("{*}title") if channel is not None else None
    name = " ".join("".join(title.itertext()).split()) if title is not None else ""
    if not name:
        raise ValueError("The feed has no title to use as SOURCE_NAME.")
    return name, urljoin(url, link.strip()) if link and link.strip() else ""


def add_source(url, category):
    key = normalize_feed_url(url)
    original = OPML.read_bytes()
    doc = minidom.parseString(original)
    folders = []
    for node in doc.getElementsByTagName("outline"):
        feed_url = node.getAttribute("xmlUrl").strip()
        if feed_url:
            if normalize_feed_url(feed_url) == key:
                print("source exists")
                return
        elif (node.getAttribute("title") or node.getAttribute("text")).strip() == category:
            folders.append(node)
    if len(folders) != 1:
        raise ValueError(f"Expected one category named {category!r}, found {len(folders)}.")

    print(f"RSS URL: {url}\nCategory: {category}", flush=True)
    name, site_url = feed_metadata(url)
    folder = folders[0]
    source = doc.createElement("outline")
    for attr, value in (("text", name), ("title", name), ("type", "rss"), ("xmlUrl", url)):
        source.setAttribute(attr, value)
    if site_url:
        source.setAttribute("htmlUrl", site_url)

    # Reuse the folder's closing indentation, including for nested categories.
    closing = folder.lastChild
    if closing is None or closing.nodeType != Node.TEXT_NODE or closing.data.strip():
        closing = folder.appendChild(doc.createTextNode("\n    "))
    folder.insertBefore(doc.createTextNode(closing.data + "  "), closing)
    folder.insertBefore(source, closing)
    updated = doc.toxml(encoding="UTF-8").replace(b"?>", b"?>\n", 1) + b"\n"
    # The serializer escapes markup but can still emit XML-forbidden control characters.
    try:
        ET.fromstring(updated)
    except ET.ParseError as error:
        raise ValueError(f"Cannot add feed: generated OPML is invalid XML ({error}).") from error

    if git("status", "--porcelain", "--", OPML.name, capture=True) or OPML.read_bytes() != original:
        raise ValueError("opml.xml has changed. Resolve the changes and try again.")
    atomic_write(OPML, updated)
    try:
        git("commit", "--only", "-m", f"add {name}", "--", OPML.name)
    except subprocess.CalledProcessError:
        if OPML.read_bytes() == updated:
            atomic_write(OPML, original)
        raise
    try:
        git("push")
    except subprocess.CalledProcessError as error:
        raise ValueError("The feed was committed locally. Fix the push error and run git push again.") from error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rss_url", help="RSS or Atom feed URL")
    parser.add_argument("category", help="Name of an existing category in opml.xml")
    args = parser.parse_args()
    try:
        lock = ROOT / git("rev-parse", "--git-path", "add-rss-source.lock", capture=True).strip()
        try:
            lock.mkdir()
        except FileExistsError:
            raise ValueError(
                f"Another run holds the lock. If it was interrupted, remove the empty lock directory {lock}."
            ) from None
        try:
            add_source(args.rss_url.strip(), args.category.strip())
        finally:
            lock.rmdir()
    except (OSError, ValueError, ET.ParseError, ExpatError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
