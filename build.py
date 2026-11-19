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


def generate_sitemap(config, pages):
    """Generate a sitemap.xml from the pages list."""
    site_url = config.get("site", {}).get("url", "").rstrip("/")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    lines = ['<?xml version="1.0" encoding="UTF-8"?>']
    lines.append('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">')
    for page in pages:
        slug = page["slug"]
        loc = f"{site_url}/{slug + '/' if slug else ''}"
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


def load_content_pages(config, base_path):
    """Read pages from the content repo (config["content"]["path"]).

    A page is pages/<name>.md, or pages/<name>/index.md with its own files
    (css, js, images) next to it. It needs a # heading as its first line or a
    title in the YAML header; description, css and js are optional, other
    fields are kept in "meta". See render_page() for the page structure.
    Returns page dicts sorted by name; [] if the content folder is missing.
    """
    path = (config.get("content") or {}).get("path") or ""
    content_dir = ROOT / path if path else None
    if content_dir is None or not content_dir.is_dir():
        print(f"Warning: content folder {path or '(not set)'} not found, building without content pages")
        return []
    pages_dir = content_dir / "pages"
    if not pages_dir.is_dir():
        return []

    md = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"])
    taken = {p["slug"] for p in config.get("pages", [])} | {"static"}
    found = {}
    for entry in sorted(pages_dir.iterdir()):
        if entry.name.startswith("."):
            continue
        if entry.is_dir():
            name, md_file = entry.name, entry / "index.md"
            if not md_file.is_file():
                raise ValueError(f"pages/{name}/: folder needs an index.md")
        elif entry.suffix == ".md":
            name, md_file = entry.stem, entry
        else:
            raise ValueError(f"pages/{entry.name}: pages/ holds only .md files and page folders")
        if name in found:
            raise ValueError(f"pages/{name}: exists both as {name}.md and as {name}/")
        if not CONTENT_NAME.match(name):
            raise ValueError(f"pages/{entry.name}: name must be lowercase letters, numbers and hyphens")
        if name in taken:
            raise ValueError(f"pages/{entry.name}: name {name!r} is already used by the site")

        source = f"pages/{md_file.relative_to(pages_dir)}"
        meta, body = split_front_matter(md_file.read_text(encoding="utf-8"), source)

        prefix = f"{base_path}/{name}/"
        files = {}
        for kind in ("css", "js"):
            listed = meta.get(kind) or []
            listed = [listed] if isinstance(listed, str) else listed
            if listed and not entry.is_dir():
                raise ValueError(f"pages/{entry.name}: {kind} needs the folder form, pages/{name}/index.md")
            for f in listed:
                target = (entry / f).resolve()
                if entry.resolve() not in target.parents or not target.is_file():
                    raise ValueError(f"pages/{name}/index.md: {kind} file {f!r} not found in pages/{name}/")
            files[kind] = [prefix + f for f in listed]

        heading, heading_text, intro, sections = render_page(md, body, prefix, source)
        title = str(meta.get("title") or heading_text or "")
        if not title:
            raise ValueError(f"{source}: needs a # heading as the first line of the text, or a title in the header")

        found[name] = {
            "slug": name,
            "title": title,
            "heading": heading or escape(title),
            "intro": intro,
            "sections": sections,
            "description": meta.get("description"),
            "css": files["css"],
            "js": files["js"],
            "meta": meta,
            "dir": entry if entry.is_dir() else None,
        }
    return list(found.values())


def build():
    # Check if minification is enabled (any non-empty MINIFY env var)
    do_minify = bool(os.environ.get("MINIFY", ""))

    # Read config
    with open(ROOT / "site.yaml") as f:
        config = yaml.safe_load(f)

    # Apply environment variable overrides
    apply_env_overrides(config)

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

    # Content pages from the content repo (read before dist is cleared, so errors keep the old build)
    content_pages = load_content_pages(config, base_path)
    print(f"Content pages: {', '.join(p['slug'] for p in content_pages) or 'none'}")

    # Build client config (exclude sensitive data like email, and the local content path)
    client_config = json.loads(json.dumps(config))
    if "links" in client_config and "email" in client_config["links"]:
        del client_config["links"]["email"]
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

    # Render content pages: dist/{name}/index.html, plus the page folder's own files
    for content_page in content_pages:
        html = env.get_template("pages/content.html").render(
            config=config,
            config_json=config_json,
            current_page=content_page["slug"],
            random_quote=random_quote,
            logo=logo,
            content_page=content_page,
        )
        page_dir = DIST / content_page["slug"]
        if content_page["dir"]:
            shutil.copytree(content_page["dir"], page_dir, ignore=shutil.ignore_patterns("index.md", ".*"))
        else:
            page_dir.mkdir()
        (page_dir / "index.html").write_text(html)

    # Render 404
    page_404 = env.get_template("404.html").render(
        config=config,
        config_json=config_json,
        current_page="404",
        random_quote=random_quote,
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
    sitemap = generate_sitemap(config, pages + content_pages)
    (DIST / "sitemap.xml").write_text(sitemap)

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
