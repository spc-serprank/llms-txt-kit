#!/usr/bin/env python3
"""
llms-txt-kit — validate and generate llms.txt files.

`llms.txt` is a proposed standard: a Markdown file at /llms.txt that gives
LLMs a clean, curated map of a site (title, summary, and grouped links) so
assistants can reason about your content without wading through nav, ads,
and JavaScript. https://llmstxt.org

This kit does two jobs:

    validate   check that an llms.txt conforms to the spec
    generate   scaffold a valid llms.txt from a site's sitemap.xml

Zero dependencies. Standard library only.

Usage:
    python3 llms_txt.py validate https://example.com/llms.txt
    python3 llms_txt.py validate ./llms.txt --json
    python3 llms_txt.py generate example.com --limit 40 > llms.txt

MIT License. https://github.com/spc-serprank/llms-txt-kit
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError

__version__ = "1.0.0"

UA = f"llms-txt-kit/{__version__} (+https://github.com/spc-serprank/llms-txt-kit)"
LINK_RE = re.compile(r"^\s*[-*]\s*\[([^\]]+)\]\(([^)]+)\)\s*(?::\s*(.*))?$")


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------
@dataclass
class Finding:
    level: str   # "error" | "warn" | "info"
    line: int
    msg: str


@dataclass
class ValidationResult:
    findings: list[Finding] = field(default_factory=list)
    h1: str | None = None
    summary: str | None = None
    sections: list[str] = field(default_factory=list)
    link_count: int = 0

    @property
    def ok(self) -> bool:
        return not any(f.level == "error" for f in self.findings)

    def add(self, level: str, line: int, msg: str) -> None:
        self.findings.append(Finding(level, line, msg))


def validate(text: str) -> ValidationResult:
    r = ValidationResult()
    lines = text.splitlines()

    # Locate first non-blank line — must be an H1.
    first_idx = next((i for i, ln in enumerate(lines) if ln.strip()), None)
    if first_idx is None:
        r.add("error", 1, "file is empty")
        return r

    first = lines[first_idx].strip()
    if not first.startswith("# ") or first.startswith("## "):
        r.add("error", first_idx + 1,
              "must start with a single H1 title line: '# Site Name'")
    else:
        r.h1 = first[2:].strip()

    seen_urls: dict[str, int] = {}
    in_optional = False
    h1_count = 0
    expecting_summary_after = None  # line index right after H1

    for i, raw in enumerate(lines):
        line = raw.rstrip()
        stripped = line.strip()
        lineno = i + 1

        if stripped.startswith("# ") and not stripped.startswith("## "):
            h1_count += 1
            expecting_summary_after = i
            continue

        # Blockquote summary immediately (allowing blanks) after H1.
        if expecting_summary_after is not None and stripped:
            if stripped.startswith(">"):
                r.summary = stripped.lstrip("> ").strip()
            expecting_summary_after = None

        if stripped.startswith("## "):
            name = stripped[3:].strip()
            r.sections.append(name)
            in_optional = name.lower() == "optional"
            continue

        # Link list items.
        if re.match(r"^\s*[-*]\s", raw):
            m = LINK_RE.match(raw)
            if not m:
                # Looks like a bullet but not a valid [text](url) link.
                if "[" in raw or "http" in raw:
                    r.add("error", lineno,
                          "malformed link item; expected '- [name](url): notes'")
                continue
            name, url, _notes = m.group(1), m.group(2).strip(), m.group(3)
            r.link_count += 1
            if not name.strip():
                r.add("warn", lineno, "link has empty title text")
            parsed = urlparse(url)
            if not parsed.scheme and not url.startswith("/"):
                r.add("warn", lineno, f"relative link '{url}' — prefer absolute URLs")
            if url in seen_urls:
                r.add("info", lineno,
                      f"duplicate URL (first seen line {seen_urls[url]}): {url}")
            else:
                seen_urls[url] = lineno

    if h1_count > 1:
        r.add("error", 1, f"found {h1_count} H1 lines; exactly one is allowed")
    if r.h1 and not r.summary:
        r.add("warn", first_idx + 1,
              "no '>' summary after the H1 — recommended for LLM context")
    if r.link_count == 0:
        r.add("warn", 1, "no link sections found; llms.txt is most useful as a link map")
    if "Optional" not in r.sections and not in_optional:
        r.add("info", 1,
              "no '## Optional' section — consider one for links safe to drop in short contexts")
    return r


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------
class TitleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_title = False
        self.title = ""

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title and len(self.title) < 200:
            self.title += data


def _fetch(url: str, timeout: int = 15) -> str:
    req = Request(url, headers={"User-Agent": UA})
    with urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        return resp.read().decode(charset, errors="replace")


def _discover_sitemap(domain: str) -> str:
    if not domain.startswith(("http://", "https://")):
        domain = "https://" + domain
    base = urlparse(domain)
    root = f"{base.scheme}://{base.netloc}"
    # Try robots.txt Sitemap: directive first, then the default location.
    try:
        robots = _fetch(urljoin(root, "/robots.txt"))
        for ln in robots.splitlines():
            if ln.lower().startswith("sitemap:"):
                return ln.split(":", 1)[1].strip()
    except (URLError, HTTPError, OSError):
        pass
    return urljoin(root, "/sitemap.xml")


def _locs(xml: str) -> list[str]:
    return re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml)


def _resolve_page_urls(xml: str, limit: int) -> list[str]:
    """Return real page URLs, transparently following one level of
    sitemap-index nesting (as used by Yoast/RankMath/most WordPress sites)."""
    is_index = "<sitemapindex" in xml.lower()
    locs = _locs(xml)
    if not is_index:
        return locs
    pages: list[str] = []
    for child in locs:
        if len(pages) >= limit:
            break
        try:
            pages.extend(_locs(_fetch(child)))
        except (URLError, HTTPError, OSError):
            continue
    return pages


def generate(domain: str, limit: int) -> str:
    sitemap_url = _discover_sitemap(domain)
    try:
        xml = _fetch(sitemap_url)
    except (URLError, HTTPError, OSError) as e:
        raise RuntimeError(f"could not read sitemap at {sitemap_url}: {e}")
    urls = _resolve_page_urls(xml, limit)
    if not urls:
        raise RuntimeError(f"no page URLs found via {sitemap_url}")

    host = urlparse(sitemap_url).netloc
    urls = urls[:limit]

    # Group by first path segment as a rough section map.
    groups: dict[str, list[tuple[str, str]]] = {}
    for u in urls:
        path = urlparse(u).path.strip("/")
        section = path.split("/")[0] if path else "Home"
        section = section.replace("-", " ").replace("_", " ").title() or "Home"
        title = ""
        try:
            tp = TitleParser()
            tp.feed(_fetch(u))
            title = tp.title.strip()
        except (URLError, HTTPError, OSError, ValueError):
            title = ""
        title = title or urlparse(u).path.strip("/").split("/")[-1].replace("-", " ").title() or host
        groups.setdefault(section, []).append((title, u))

    out = [f"# {host}", "",
           f"> Curated map of {host} for LLMs and AI search engines. "
           f"Generated by llms-txt-kit; review and edit before publishing.", ""]
    for section in sorted(groups):
        out.append(f"## {section}")
        for title, u in groups[section]:
            out.append(f"- [{title}]({u})")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
class C:
    on = sys.stdout.isatty()
    RED = "\033[31m" if on else ""
    GRN = "\033[32m" if on else ""
    YEL = "\033[33m" if on else ""
    DIM = "\033[2m" if on else ""
    BLD = "\033[1m" if on else ""
    RST = "\033[0m" if on else ""


def _load(target: str) -> str:
    if target.startswith(("http://", "https://")):
        return _fetch(target)
    with open(target, encoding="utf-8", errors="replace") as fh:
        return fh.read()


def cmd_validate(args) -> int:
    try:
        text = _load(args.target)
    except (URLError, HTTPError, OSError) as e:
        print(f"error: could not read {args.target}: {e}", file=sys.stderr)
        return 2
    r = validate(text)

    if args.json:
        print(json.dumps({
            "ok": r.ok, "h1": r.h1, "summary": r.summary,
            "sections": r.sections, "link_count": r.link_count,
            "findings": [f.__dict__ for f in r.findings],
        }, indent=2))
        return 0 if r.ok else 1

    icon = {"error": f"{C.RED}✗{C.RST}", "warn": f"{C.YEL}!{C.RST}", "info": f"{C.DIM}·{C.RST}"}
    print(f"\n{C.BLD}llms.txt validation{C.RST}  {C.DIM}{args.target}{C.RST}")
    print("=" * 60)
    if r.h1:
        print(f"  title    : {r.h1}")
        print(f"  summary  : {'yes' if r.summary else C.YEL + 'missing' + C.RST}")
        print(f"  sections : {len(r.sections)}  ({', '.join(r.sections) or '—'})")
        print(f"  links    : {r.link_count}")
    print("-" * 60)
    for f in r.findings:
        print(f"  {icon[f.level]} L{f.line:<4} {f.msg}")
    if not r.findings:
        print(f"  {C.GRN}✓ clean{C.RST}")
    verdict = f"{C.GRN}VALID{C.RST}" if r.ok else f"{C.RED}INVALID{C.RST}"
    errs = sum(1 for f in r.findings if f.level == "error")
    warns = sum(1 for f in r.findings if f.level == "warn")
    print("-" * 60)
    print(f"  {verdict}  ·  {errs} error(s), {warns} warning(s)\n")
    return 0 if r.ok else 1


def cmd_generate(args) -> int:
    try:
        print(generate(args.domain, args.limit))
    except (RuntimeError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="llms-txt-kit",
                                description="Validate and generate llms.txt files.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("validate", help="validate an llms.txt (URL or file)")
    v.add_argument("target")
    v.add_argument("--json", action="store_true")
    v.set_defaults(func=cmd_validate)

    g = sub.add_parser("generate", help="scaffold an llms.txt from a site's sitemap")
    g.add_argument("domain")
    g.add_argument("--limit", type=int, default=50, help="max URLs to include (default 50)")
    g.set_defaults(func=cmd_generate)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
