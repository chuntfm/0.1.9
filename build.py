#!/usr/bin/env python3
"""Build script for chunt15.org static site."""

import json
import os
import random
import re
import shutil
import urllib.request
from datetime import datetime, timezone
from html import escape
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader
from markdown_it import MarkdownIt

try:
    import rjsmin
except ImportError:
    rjsmin = None

try:
    import csscompressor
except ImportError:
    csscompressor = None


ROOT = Path(__file__).parent
DIST = ROOT / "dist"
TEMPLATES = ROOT / "templates"
STATIC = ROOT / "static"

CONTENT_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FRONT_MATTER = re.compile(r"\A---[ \t]*\n(?:(.*?)\n)?---[ \t]*(?:\n|\Z)", re.S)
URL_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")

# Written at a content page's old addresses (redirect_from)
REDIRECT_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Moved to {href}</title>
<meta name="robots" content="noindex">
<link rel="canonical" href="{url}">
<meta http-equiv="refresh" content="0; url={href}">
</head>
<body><a href="{href}">{href}</a></body>
</html>
"""


def apply_env_overrides(config, prefix="SITE"):
    """Recursively override config values from environment variables.

    Convention: SITE__THEME__LIGHT__BG overrides config["theme"]["light"]["bg"].
    Double underscores separate nesting levels.
    """
    def _cast(env_val, original):
        if isinstance(original, bool):
            return env_val.lower() in ("true", "1", "yes")
        if isinstance(original, int):
            try:
                return int(env_val)
            except ValueError:
                return env_val
        if isinstance(original, float):
            try:
                return float(env_val)
            except ValueError:
                return env_val
        return env_val

    def _walk(d, parts):
        for key, value in d.items():
            current = parts + [key.upper()]
            env_key = "__".join(current)
            if isinstance(value, dict):
                _walk(value, current)
            elif isinstance(value, list):
                for i, item in enumerate(value):
                    if isinstance(item, dict):
                        _walk(item, current + [str(i)])
                    else:
                        item_env = "__".join(current + [str(i)])
                        env_val = os.environ.get(item_env)
                        if env_val is not None:
                            value[i] = _cast(env_val, item)
            else:
                env_val = os.environ.get(env_key)
                if env_val is not None:
                    d[key] = _cast(env_val, value)

    _walk(config, [prefix])


def fetch_json(url, timeout=5):
    """Fetch and parse JSON from a URL. Returns parsed data or None on failure."""
    try:
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception as e:
        print(f"Warning: failed to fetch {url}: {e}")
        return None


STREAM_CHANNELS = {"default": 1, "jukebox": 2}


def resolve_stream_urls(config):
    """Replace each configured stream URL with the API's default stream for its channel.

    A channel keeps its site.yaml URL when the API does not answer.
    """
    base = config.get("api", {}).get("base")
    streams = config.get("streams") or {}
    if not base:
        return
    for key, channel_id in STREAM_CHANNELS.items():
        if not streams.get(key):
            continue
        channel = fetch_json(f"{base}/fm/channels/{channel_id}")
        items = channel.get("streams") if isinstance(channel, dict) else None
        source = "site.yaml"
        if isinstance(items, list) and items:
            chosen = next((s for s in items if isinstance(s, dict) and s.get("default")), items[0])
            url = chosen.get("url") if isinstance(chosen, dict) else None
            if isinstance(url, str) and url.startswith(("http://", "https://")):
                streams[key] = url
                source = "API"
        print(f"Stream {key}: {streams[key]} (from {source})")


def fetch_skegness_temperature(url):
    """Fetch current temperature from Open-Meteo. Returns celsius or None."""
    data = fetch_json(url)
    if data and "current" in data:
        return data["current"].get("temperature_2m")
    return None


def temperature_to_bg(temp_c, base_hex):
    """Map temperature to a light-mode background in shades of light grey.

    0C or below: base color unchanged.
    35C or above: max grey shift (all channels -20).
    Linear interpolation in between.
    """
    base_hex = base_hex.lstrip("#")
    base_r, base_g, base_b = int(base_hex[0:2], 16), int(base_hex[2:4], 16), int(base_hex[4:6], 16)

    if temp_c is None or temp_c <= 0:
        return f"#{base_r:02x}{base_g:02x}{base_b:02x}"

    t = min(temp_c / 35.0, 1.0)
    shift = round(20 * t)
    r = max(base_r - shift, 0)
    g = max(base_g - shift, 0)
    b = max(base_b - shift, 0)
    return f"#{r:02x}{g:02x}{b:02x}"


def resolve_logo(config, now=None):
    """Pick the header logo for this build.

    config["logo"] holds a default and a list of scheduled overrides:

        logo:
          default: "images/web/logos/chuntfm_eye.svg"
          overrides:
            - name: "pirate"
              src: "images/web/logos/chuntfm_pirate.svg"
              from: "2026-11-02T00:00:00Z"
              until: "2026-11-09T00:00:00Z"
              invert_dark: true   # optional, default true

    An override is active when from <= now < until (both ISO 8601, UTC).
    The first active override wins; config["logo"]["force"] (env:
    SITE__LOGO__FORCE) selects an override by name regardless of time.
    Returns {"name", "src", "invert_dark"}; src is resolved by logo_url().
    """
    cfg = config.get("logo") or {}
    now = _parse_utc(now) if now else datetime.now(timezone.utc)
    chosen = {"name": "default", "src": cfg.get("default", "images/web/logos/chuntfm_eye.svg"), "invert_dark": True}
    force = cfg.get("force") or ""

    for ov in cfg.get("overrides") or []:
        if force:
            if ov.get("name") == force:
                chosen = {"name": ov["name"], "src": ov["src"], "invert_dark": ov.get("invert_dark", True)}
                break
            continue
        start = _parse_utc(ov["from"])
        end = _parse_utc(ov["until"])
        if end <= start:
            raise ValueError(f"logo override {ov.get('name')!r}: until must be after from")
        if start <= now < end:
            chosen = {"name": ov.get("name", ov["src"]), "src": ov["src"], "invert_dark": ov.get("invert_dark", True)}
            break
    else:
        if force:
            raise ValueError(f"logo.force={force!r} matches no override")

    return chosen


def resolve_title(config, now=None):
    """Pick the site title swap for this build.

    config["title"]["overrides"] is a list of entries:

        title:
          overrides:
            - name: "yunk"
              enabled: true          # optional, default true
              title: "YunkFM"        # fixed name, or
              pick_from: ["A", "B"]  # one picked at random per page load
              from: "2026-12-02T00:00:00Z"   # optional
              until: "2026-12-05T00:00:00Z"  # optional

    An enabled entry is active when from <= now < until (ISO 8601, UTC);
    a missing bound is open. The first active entry wins.
    Returns that entry, or None to keep config["site"]["title"].
    """
    cfg = config.get("title") or {}
    now = _parse_utc(now) if now else datetime.now(timezone.utc)
    chosen = None

    for entry in cfg.get("overrides") or []:
        if not entry.get("enabled", True):
            continue
        label = entry.get("name", "?")
        if ("title" in entry) == ("pick_from" in entry):
            raise ValueError(f"title override {label!r}: set exactly one of title or pick_from")
        if "pick_from" in entry and not entry["pick_from"]:
            raise ValueError(f"title override {label!r}: pick_from is empty")
        start = _parse_utc(entry["from"]) if entry.get("from") else None
        end = _parse_utc(entry["until"]) if entry.get("until") else None
        if start and end and end <= start:
            raise ValueError(f"title override {label!r}: until must be after from")
        active = (start is None or start <= now) and (end is None or now < end)
        if active and chosen is None:
            chosen = entry

    return chosen


def _parse_utc(value):
    """Parse an ISO 8601 timestamp; naive values are taken as UTC."""
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def logo_url(src, assets, local):
    """Resolve a logo src: absolute URLs and root-relative paths pass through,
    "static/..." is served from this site's own static dir, anything else is
    relative to the assets base."""
    if src.startswith(("http://", "https://", "/")):
        return src
    if src.startswith("static/"):
        return f"{local}/{src[len('static/'):]}"
    return f"{assets}/{src}"


def minify_js(text):
    """Minify JavaScript if rjsmin is available."""
    if rjsmin:
        return rjsmin.jsmin(text)
    return text


def minify_css(text):
    """Minify CSS if csscompressor is available."""
    if csscompressor:
        return csscompressor.compress(text)
    return text


def generate_sitemap(config, paths):
    """Generate a sitemap.xml from page paths ("" = homepage)."""
    site_url = config.get("site", {}).get("url", "").rstrip("/")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">')
    for path in paths:
        loc = f"{site_url}/{path + '/' if path else ''}"
        lines.append(f"  <url><loc>{loc}</loc><lastmod>{now}</lastmod></url>")
    lines.append("</urlset>")
    return "\n".join(lines)


def split_front_matter(text, source):
    """Split a Markdown file into its YAML header (dict) and body.

    The header is optional; without one the dict is empty.
    """
    text = text.replace("\r\n", "\n")
    if not text.startswith("---"):
        return {}, text
    m = FRONT_MATTER.match(text)
    if not m:
        raise ValueError(f"{source}: YAML header needs a closing '---' line")
    try:
        meta = yaml.safe_load(m.group(1) or "") or {}
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" in header line {mark.line + 1}" if mark else ""
        raise ValueError(
            f"{source}: YAML header is not valid{where} ({getattr(e, 'problem', None) or e}). "
            "Text with a colon in it needs quotes."
        ) from None
    if not isinstance(meta, dict):
        raise ValueError(f"{source}: YAML header must be a list of fields")
    return meta, text[m.end():]


def page_url(url, prefix):
    """Resolve a relative URL against the page's folder; others pass through."""
    if not url or url.startswith(("/", "#", "?")) or URL_SCHEME.match(url):
        return url
    return prefix + url


def render_page(md, body, prefix, source):
    """Render a page's Markdown into its title, intro and sections.

    A top-level # on the first line is the title, each top-level ## starts a
    section with its heading as the label, smaller headings stay in the text.
    Relative link and image URLs are made absolute.
    Returns (title_html, title_text, intro_html, [{"label", "html"}]);
    the title parts are None without a #.
    """
    tokens = md.parse(body)
    for token in tokens:
        for child in token.children or []:
            if child.type == "image":
                child.attrSet("src", page_url(child.attrGet("src"), prefix))
            elif child.type == "link_open":
                child.attrSet("href", page_url(child.attrGet("href"), prefix))

    def inline(token):
        return md.renderer.renderInline(token.children, md.options, {})

    title_html = title_text = None
    if tokens and tokens[0].type == "heading_open" and tokens[0].tag == "h1":
        title_html = inline(tokens[1])
        title_text = "".join(c.content for c in tokens[1].children if c.type in ("text", "code_inline")).strip()
        tokens = tokens[3:]

    current = {"label": None, "tokens": []}
    parts = [current]
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token.type == "heading_open" and token.level == 0 and token.tag in ("h1", "h2"):
            if token.tag == "h1":
                raise ValueError(f"{source}: only one # heading, on the first line of the text")
            current = {"label": inline(tokens[i + 1]), "tokens": []}
            parts.append(current)
            i += 3
            continue
        current["tokens"].append(token)
        i += 1

    def render(part):
        return md.renderer.render(part["tokens"], md.options, {})

    sections = [{"label": p["label"], "html": render(p)} for p in parts[1:]]
    return title_html, title_text, render(parts[0]), sections


def _as_list(value):
    """A header value as a list: missing -> [], one item -> [item]."""
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _page_settings(meta, source, inherited):
    """Combine a page's publishing settings with those of its categories.

    A page can only be more hidden than its categories: listed: false
    (category lists) and noindex: true (noindex tag, not in the sitemap) carry
    down, and the from/until window is the overlap of all windows above it.
    """
    for key in ("listed", "noindex"):
        if key in meta and not isinstance(meta[key], bool):
            raise ValueError(f"{source}: {key} must be true or false")
    try:
        start = _parse_utc(meta["from"]) if meta.get("from") is not None else None
        end = _parse_utc(meta["until"]) if meta.get("until") is not None else None
    except (TypeError, ValueError):
        raise ValueError(f"{source}: from and until must be UTC times like 2026-12-01T18:00:00Z") from None
    if start and end and end <= start:
        raise ValueError(f"{source}: until must be after from")
    starts = [t for t in (inherited["from"], start) if t]
    ends = [t for t in (inherited["until"], end) if t]
    return {
        "listed": inherited["listed"] and meta.get("listed", True),
        "noindex": inherited["noindex"] or meta.get("noindex", False),
        "from": max(starts) if starts else None,
        "until": min(ends) if ends else None,
    }


def _address(value, source, field):
    """Normalize an address like "/guides/old/" to "guides/old"; each segment follows CONTENT_NAME."""
    parts = str(value).strip("/").split("/")
    if not all(CONTENT_NAME.match(p) for p in parts):
        raise ValueError(f"{source}: {field} {value!r} is not a valid address "
                         "(lowercase letters, numbers and hyphens, separated by /)")
    return "/".join(parts)


def load_content_pages(config, base_path, now):
    """Read pages from the content repo (config["content"]["path"]), Hugo style.

    pages/<name>.md is a page; pages/<name>/index.md is a page with its own
    files (css, js, images) in that folder; pages/<name>/_index.md makes the
    folder a category whose other .md files and folders are subpages, at any
    depth. Addresses follow the folders. A page needs a # first line or a
    title in its YAML header; see render_page() for the page structure.
    Publishing settings (published, listed, noindex, from, until) in a category apply to
    everything inside it. Drafts are skipped unchecked; every other page is
    checked, and built only inside its from/until window at `now`.
    menu (true = title, or a word) puts a page on the record's pages band, listed or not;
    show_subpages in a category lists its listed children; weight orders both.
    Returns (built page dicts, skipped descriptions, menu entries); empty lists
    without content.
    """
    path = (config.get("content") or {}).get("path") or ""
    content_dir = ROOT / path if path else None
    if content_dir is None or not content_dir.is_dir():
        print(f"Warning: content folder {path or '(not set)'} not found, building without content pages")
        return [], [], []
    pages_dir = content_dir / "pages"
    if not pages_dir.is_dir():
        return [], [], []

    md = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"])
    taken = {p["slug"] for p in config.get("pages", [])} | {"static"}
    found = {}      # address -> page dict, every checked page incl. ones outside their dates
    skipped = []

    def add_page(md_file, address, kind, inherited):
        """Check one page; returns its settings for a category's children, None for a draft."""
        source = f"pages/{md_file.relative_to(pages_dir)}"
        meta, body = split_front_matter(md_file.read_text(encoding="utf-8"), source)
        if "published" in meta and not isinstance(meta["published"], bool):
            raise ValueError(f"{source}: published must be true or false")
        if meta.get("published") is False:
            skipped.append(f"draft {address}")
            return None
        settings = _page_settings(meta, source, inherited)
        if address in found:
            raise ValueError(f"{source}: address /{address}/ is used twice (a .md file and a folder of the same name)")

        folder = md_file.parent
        rel = folder.relative_to(pages_dir).as_posix()
        prefix = f"{base_path}/{rel}/" if rel != "." else f"{base_path}/"
        files = {}
        for key in ("css", "js"):
            listed = _as_list(meta.get(key))
            if listed and folder == pages_dir:
                raise ValueError(f"{source}: {key} needs the folder form, pages/{address}/index.md")
            for f in listed:
                target = (folder / str(f)).resolve()
                if folder.resolve() not in target.parents or not target.is_file() or target.suffix == ".md":
                    raise ValueError(f"{source}: {key} file {f!r} not found in pages/{rel}/")
            files[key] = [prefix + str(f) for f in listed]

        tags = _as_list(meta.get("tags"))
        if not all(isinstance(t, (str, int, float)) and str(t) for t in tags):
            raise ValueError(f"{source}: tags must be a name or a list of names")
        redirects = [_address(r, source, "redirect_from") for r in _as_list(meta.get("redirect_from"))]

        heading, heading_text, intro, sections = render_page(md, body, prefix, source)
        title = str(meta.get("title") or heading_text or "")
        if not title:
            raise ValueError(f"{source}: needs a # heading as the first line of the text, or a title in the header")

        menu = meta.get("menu", False)
        if menu is True:
            menu = title
        elif menu is False or menu is None:
            menu = None
        elif isinstance(menu, (str, int, float)) and str(menu).strip():
            menu = str(menu).strip()
        else:
            raise ValueError(f"{source}: menu must be true, false or the word to show")
        weight = meta.get("weight", 0)
        if isinstance(weight, bool) or not isinstance(weight, (int, float)):
            raise ValueError(f"{source}: weight must be a number")
        show_subpages = meta.get("show_subpages", False)
        if not isinstance(show_subpages, bool):
            raise ValueError(f"{source}: show_subpages must be true or false")
        if show_subpages and kind != "category":
            raise ValueError(f"{source}: show_subpages only works in a category's _index.md")

        # Files that go online with this page: all of a page folder, a category's own files
        if kind == "bundle":
            copy = [f for f in folder.rglob("*") if f.is_file() and f.suffix != ".md"
                    and not any(p.startswith(".") for p in f.relative_to(folder).parts)]
        elif kind == "category":
            copy = [f for f in folder.iterdir() if f.is_file() and f.suffix != ".md" and not f.name.startswith(".")]
        else:
            copy = []

        found[address] = {
            "path": address,
            "title": title,
            "heading": heading or escape(title),
            "intro": intro,
            "sections": sections,
            "description": meta.get("description"),
            "css": files["css"],
            "js": files["js"],
            "listed": settings["listed"],
            "noindex": settings["noindex"],
            "tags": [str(t) for t in tags],
            "redirect_from": redirects,
            "meta": meta,
            "copy": [(f, f"{address}/{f.relative_to(folder).as_posix()}") for f in copy],
            "from": settings["from"],
            "until": settings["until"],
            "menu": menu,
            "weight": weight,
            "show_subpages": show_subpages,
            "subpages": [],
        }
        return settings

    def walk(folder, rel, inherited):
        """Add the pages of pages/ (rel "") or of a category folder."""
        for entry in sorted(folder.iterdir()):
            if entry.name.startswith(".") or entry.name == "_index.md":
                continue
            shown = f"pages/{entry.relative_to(pages_dir).as_posix()}"
            if entry.is_dir() or entry.suffix == ".md":
                name = entry.name if entry.is_dir() else entry.stem
                if not CONTENT_NAME.match(name):
                    raise ValueError(f"{shown}: name must be lowercase letters, numbers and hyphens")
                if not rel and name in taken:
                    raise ValueError(f"{shown}: name {name!r} is already used by the site")
                address = f"{rel}/{name}" if rel else name
            if entry.is_dir():
                index, branch = entry / "index.md", entry / "_index.md"
                if index.is_file() and branch.is_file():
                    raise ValueError(f"{shown}/: has both index.md and _index.md, keep one")
                if branch.is_file():
                    settings = add_page(branch, address, "category", inherited)
                    if settings is not None:
                        walk(entry, address, settings)
                elif index.is_file():
                    extra = [f for f in entry.rglob("*.md") if f != index]
                    if extra:
                        raise ValueError(f"pages/{extra[0].relative_to(pages_dir).as_posix()}: {shown}/ is a "
                                         "single page (index.md); rename index.md to _index.md to give it subpages")
                    add_page(index, address, "bundle", inherited)
                else:
                    raise ValueError(f"{shown}/: needs index.md (one page) or _index.md (a category with subpages)")
            elif entry.suffix == ".md":
                add_page(entry, address, "single", inherited)
            elif not rel:
                raise ValueError(f"{shown}: pages/ holds only .md files and page folders")
            # else: a category's own file, published with the category page

    walk(pages_dir, "", {"listed": True, "noindex": False, "from": None, "until": None})

    # Redirects must not land on a page, a site page or each other
    redirect_owner = {}
    for page in found.values():
        for old in page["redirect_from"]:
            if old.split("/")[0] in taken or old in found or old in redirect_owner:
                other = redirect_owner.get(old)
                what = f"the redirect of /{other}/" if other else "a page"
                raise ValueError(f"pages/{page['path']}: redirect_from /{old}/ clashes with {what}")
            redirect_owner[old] = page["path"]

    built = []
    for page in found.values():
        if page["from"] and now < page["from"]:
            skipped.append(f"scheduled {page['path']}")
        elif page["until"] and now >= page["until"]:
            skipped.append(f"expired {page['path']}")
        else:
            built.append(page)

    # Category lists (show_subpages) and the record menu: built, listed pages by weight, then address
    def order(p):
        return (p["weight"], p["path"])

    for page in built:
        if page["show_subpages"]:
            children = [c for c in built if c["listed"] and c["path"].rpartition("/")[0] == page["path"]]
            page["subpages"] = [{"path": c["path"], "title": c["title"], "description": c["description"]}
                                for c in sorted(children, key=order)]
    menu = [{"path": p["path"], "word": p["menu"]} for p in sorted((p for p in built if p["menu"]), key=order)]
    return built, skipped, menu


def build():
    # Check if minification is enabled (any non-empty MINIFY env var)
    do_minify = bool(os.environ.get("MINIFY", ""))

    # Read config
    with open(ROOT / "site.yaml") as f:
        config = yaml.safe_load(f)

    # Apply environment variable overrides
    apply_env_overrides(config)

    # Stream URLs from the API, site.yaml values as fallback
    resolve_stream_urls(config)

    # Temperature-based light mode background
    temp_url = config.get("build", {}).get("temperature_url")
    temp = fetch_skegness_temperature(temp_url) if temp_url else None
    if temp is not None:
        base_bg = config["theme"]["light"]["bg"]
        print(f"Skegness temperature: {temp}C")
        config["theme"]["light"]["bg"] = temperature_to_bg(temp, base_bg)
    else:
        print("Skegness temperature: unavailable, using default bg")

    # Set up Jinja2
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)))

    # Resolve asset paths
    base_path = config.get("site", {}).get("base_path", "")
    assets_url = config.get("site", {}).get("assets_url", "")
    local = f"{base_path}/static"
    assets = assets_url if assets_url else local

    # Header logo: scheduled overrides resolved at build time
    build_now = os.environ.get("BUILD_NOW")
    logo = resolve_logo(config, _parse_utc(build_now) if build_now else None)
    logo["src"] = logo_url(logo["src"], assets, local)
    print(f"Logo: {logo['name']} ({logo['src']})")

    # Site title: the HTML gets the swap active at build time; the page
    # checks site.title_swaps against the visitor's clock on each load
    title_now = _parse_utc(build_now) if build_now else datetime.now(timezone.utc)
    default_title = config["site"]["title"]
    title = resolve_title(config, title_now)
    if title is None:
        print(f"Title: default ({default_title})")
    elif "title" in title:
        config["site"]["title"] = title["title"]
        print(f"Title: {title.get('name', '?')} ({title['title']})")
    else:
        print(f"Title: {title.get('name', '?')} (random from {len(title['pick_from'])} names)")
    swaps = []
    for entry in (config.get("title") or {}).get("overrides") or []:
        if not entry.get("enabled", True):
            continue
        if entry.get("until") and _parse_utc(entry["until"]) <= title_now:
            continue
        swap = {k: entry[k] for k in ("title", "pick_from") if k in entry}
        for k in ("from", "until"):
            if entry.get(k):
                swap[k] = _parse_utc(entry[k]).strftime("%Y-%m-%dT%H:%M:%SZ")
        swaps.append(swap)
    config["site"]["title_swaps"] = {"default": default_title, "overrides": swaps}

    # Content pages from the content repo (read before dist is cleared, so errors keep the old build)
    content_pages, skipped, content_menu = load_content_pages(config, base_path, title_now)
    built = ", ".join(p["path"] for p in content_pages) or "none"
    print(f"Content pages: {built}" + (f" (skipped: {', '.join(skipped)})" if skipped else ""))

    # Build client config (exclude sensitive data like email, and the local content path)
    client_config = json.loads(json.dumps(config))
    if "links" in client_config and "email" in client_config["links"]:
        del client_config["links"]["email"]
    client_config.pop("title", None)
    client_config.pop("content", None)

    config_json = json.dumps(client_config, indent=2)

    # Fetch archive data at build time
    archive_data = None
    archive_url = config.get("api", {}).get("mixcloud_archive")
    if archive_url:
        archive_data = fetch_json(archive_url)
        if archive_data is not None:
            archive_data.sort(
                key=lambda s: (s.get("info") or {}).get("date", ""),
                reverse=True,
            )

    # Pick a random quote for this build
    quotes = config.get("links", {}).get("quotes", [])
    random_quote = random.choice(quotes) if quotes else None

    # Prepare dist
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir()

    # Render pages
    pages = config.get("pages", [])
    for page in pages:
        slug = page["slug"]
        template_path = page["template"]
        current_page = slug if slug != "" else "home"

        # Pass archive data only to the archive page
        extra = {}
        if slug == "archive" and archive_data is not None:
            extra["archive_data"] = archive_data

        html = env.get_template(template_path).render(
            config=config,
            config_json=config_json,
            current_page=current_page,
            random_quote=random_quote,
            content_menu=content_menu,
            logo=logo,
            **extra,
        )

        if slug == "":
            # Homepage
            (DIST / "index.html").write_text(html)
        else:
            # Subpage: dist/{slug}/index.html
            page_dir = DIST / slug
            page_dir.mkdir(parents=True, exist_ok=True)
            (page_dir / "index.html").write_text(html)

    # Render content pages: dist/{path}/index.html, their own files, and redirects from old addresses
    site_url = config.get("site", {}).get("url", "").rstrip("/")
    for content_page in content_pages:
        html = env.get_template("pages/content.html").render(
            config=config,
            config_json=config_json,
            current_page=content_page["path"],
            random_quote=random_quote,
            content_menu=content_menu,
            logo=logo,
            content_page=content_page,
        )
        page_dir = DIST / content_page["path"]
        page_dir.mkdir(parents=True, exist_ok=True)
        for src, dest in content_page["copy"]:
            (DIST / dest).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, DIST / dest)
        (page_dir / "index.html").write_text(html)
        href = escape(f"{base_path}/{content_page['path']}/")
        for old in content_page["redirect_from"]:
            (DIST / old).mkdir(parents=True, exist_ok=True)
            (DIST / old / "index.html").write_text(REDIRECT_PAGE.format(
                href=href, url=escape(f"{site_url}/{content_page['path']}/")))

    # Render 404
    page_404 = env.get_template("404.html").render(
        config=config,
        config_json=config_json,
        current_page="404",
        random_quote=random_quote,
        content_menu=content_menu,
        logo=logo,
    )
    (DIST / "404.html").write_text(page_404)

    # Render CSS
    css = env.get_template("style.css").render(assets=assets, local=local)

    # Copy static assets
    if STATIC.exists():
        shutil.copytree(STATIC, DIST / "static")

    # Write rendered CSS (overwrites the copy from static)
    if do_minify:
        css = minify_css(css)
    (DIST / "static" / "css" / "style.css").write_text(css)

    # Minify JS files
    if do_minify:
        js_dir = DIST / "static" / "js"
        if js_dir.exists():
            for js_file in js_dir.glob("*.js"):
                js_file.write_text(minify_js(js_file.read_text()))

    # Generate sitemap
    sitemap = generate_sitemap(config, [p["slug"] for p in pages] + [p["path"] for p in content_pages if not p["noindex"]])
    (DIST / "sitemap.xml").write_text(sitemap)

    # Message to LLMs as /llms.txt
    llm_note = config["site"].get("llm_note")
    if llm_note:
        (DIST / "llms.txt").write_text(f"# {default_title}\n\n{llm_note}\n")

    # Copy favicon to root for browser default requests
    favicon = STATIC / "images" / "web" / "favicons" / "favicon.ico"
    if favicon.exists():
        shutil.copy2(favicon, DIST / "favicon.ico")

    # Copy CNAME if present
    cname = ROOT / "CNAME"
    if cname.exists():
        shutil.copy2(cname, DIST / "CNAME")

    print(f"Built site to {DIST}")


if __name__ == "__main__":
    build()
