<h1 align="center">llms-txt-kit</h1>

<p align="center">
  <strong>Validate and generate <code>llms.txt</code> — the Markdown map that tells AI models what your site is.</strong>
</p>

<p align="center">
  <img alt="Python 3.8+" src="https://img.shields.io/badge/python-3.8%2B-blue">
  <img alt="Zero dependencies" src="https://img.shields.io/badge/dependencies-0-brightgreen">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-black">
</p>

---

[`llms.txt`](https://llmstxt.org) is a proposed standard: a Markdown file at `/llms.txt` that gives LLMs and AI search engines a clean, curated map of your site — title, summary, and grouped links — so an assistant can understand your content without parsing nav, ads, and JavaScript. It's to AI what `sitemap.xml` is to crawlers and `robots.txt` is to bots.

This kit does the two things you actually need: **check that yours is valid**, and **scaffold one from your existing sitemap**.

No API keys. No dependencies — just Python.

## Install

```bash
git clone https://github.com/spc-serprank/llms-txt-kit.git
cd llms-txt-kit
```

> Requires Python 3.8+. Standard library only — nothing to `pip install`.

## Usage

### Validate

```bash
python3 llms_txt.py validate https://example.com/llms.txt
python3 llms_txt.py validate ./llms.txt --json
```

```
llms.txt validation  ./llms.txt
============================================================
  title    : Example Co
  summary  : yes
  sections : 2  (Docs, Optional)
  links    : 3
------------------------------------------------------------
  ✓ clean
------------------------------------------------------------
  VALID  ·  0 error(s), 0 warning(s)
```

It checks the rules that actually matter: a single H1 title, an optional `>` summary, well-formed `## Section` groups, valid `- [name](url): notes` link items, absolute URLs, and duplicate detection — with clear error / warning / info levels and a non-zero exit code on failure (handy in CI).

### Generate

```bash
python3 llms_txt.py generate example.com --limit 40 > llms.txt
```

Discovers your sitemap (via `robots.txt` or `/sitemap.xml`), **follows sitemap-index nesting** the way Yoast / RankMath / most WordPress sites are structured, fetches page titles, groups URLs into sections by path, and emits a valid `llms.txt` scaffold. Review, trim, and publish it at `/llms.txt`.

> Generated output is a starting point — it passes this kit's own validator, but a good `llms.txt` is curated, not dumped. Edit it.

## Why

AI assistants increasingly look for `llms.txt` to decide what a site is and which pages to trust. It's early, the tooling is nearly nonexistent, and getting the format wrong means the file is silently ignored. This makes it a two-command job to get right.

## License

MIT © [SEO Pro Check](https://seoprocheck.com) · built by [@spc-serprank](https://github.com/spc-serprank).
