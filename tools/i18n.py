#!/usr/bin/env python3
"""Translated copies of the site, e.g. /zh/ for Simplified Chinese.

The English pages stay the source. Their text is cut into units (a heading, a paragraph,
a table cell, an alt text...) and each unit's translation is kept in i18n/<lang>.json,
keyed by the English text. When an English page changes, only the changed units need a
new translation.

  python3 tools/i18n.py extract zh      # add new English units to i18n/zh.json (keeps translations)
  python3 tools/i18n.py todo zh         # list units still without a translation
  python3 tools/i18n.py apply zh f.txt  # merge translations ("<id> <text>" per line, or a JSON {id: text})
  python3 tools/i18n.py check zh        # translations whose tags or links differ from the English
  python3 tools/i18n.py build zh        # write zh/... pages, language links, sitemap

Untranslated units fall back to English in the built pages, and `build` says how many.
Needs beautifulsoup4 and lxml (pip install beautifulsoup4 lxml).
"""
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

ROOT = Path(__file__).resolve().parent.parent
SITE = "https://mtnath.com"

# English page file -> its URL path
PAGES = {
    "index.html": "/",
    "tour/index.html": "/tour/",
    "start/index.html": "/start/",
    "instructions/index.html": "/instructions/",
    "methods/index.html": "/methods/",
    "legal/index.html": "/legal/",
}
IN_SITEMAP = ["/", "/start/", "/instructions/", "/methods/", "/legal/"]

LANGS = {
    "zh": {
        "html_lang": "zh-Hans",
        "hreflang": "zh-Hans",
        "switch_label": "中文",
        "back_label": "English",
        "note": "本页为英文原文的中文译本。MTNATH 应用目前只有英文界面，因此文中的按钮和菜单名称保留英文。",
        "note_legal": "本页为英文原文的中文译本，仅供参考；如两种版本有任何不一致，以英文版本为准。",
        # Fixed strings inside the Tour page script: (English JS, translated JS)
        "tour_js": [
            ("SHOTS.length + ' screens in ' + tools.length + ' tools'",
             "SHOTS.length + ' 个界面，涵盖 ' + tools.length + ' 个工具'"),
            ("lab = kind === 'phone' ? 'Phone' : 'Computer'", "lab = kind === 'phone' ? '手机' : '电脑'"),
            (">Full size</a>", ">查看原图</a>"),
            ("', ' + lab.toLowerCase() + ' screen, scrollable\"", "'，' + lab + '界面，可滚动\""),
            ("' on a ' + lab.toLowerCase()", "'（' + lab + '）'"),
        ],
    },
}

BLOCK = set("""address article aside blockquote body dd details dialog div dl dt fieldset figcaption figure
footer form h1 h2 h3 h4 h5 h6 header hr li main nav ol p pre section table tbody thead tfoot tr td th ul
summary caption html head label button""".split())
SKIP = {"script", "style", "svg", "noscript", "pre", "template"}
ATTRS = ("alt", "title", "aria-label", "placeholder")
SKIP_CLASS = {"lang"}  # the language switch itself


def uid(text):
    return hashlib.sha1(text.encode()).hexdigest()[:10]


def has_words(text):
    return re.search(r"[A-Za-z]", text) is not None


def parse(path):
    return BeautifulSoup(path.read_text(encoding="utf-8"), "lxml")


def has_block(tag):
    return any(isinstance(d, Tag) and d.name in BLOCK for d in tag.descendants)


def skipped(tag):
    return tag.name in SKIP or SKIP_CLASS & set(tag.get("class") or [])


def units(soup):
    """Yield (kind, text, apply) for every translatable piece; apply(translation) writes it in place."""
    head = soup.head
    if head and head.title and head.title.string:
        t = head.title
        yield "text", t.string.strip(), lambda tr, t=t: t.string.replace_with(tr)
    for m in soup.find_all("meta", attrs={"name": "description"}):
        yield "text", m["content"].strip(), lambda tr, m=m: m.__setitem__("content", tr)
    for el in soup.body.find_all(True):
        if any(skipped(p) for p in [el, *el.parents] if isinstance(p, Tag)):
            continue
        for a in ATTRS:
            v = el.get(a)
            if isinstance(v, str) and has_words(v):
                yield "text", v.strip(), lambda tr, el=el, a=a: el.__setitem__(a, tr)
    yield from _walk(soup.body)


def _walk(el):
    if skipped(el):
        return
    if not has_block(el):
        html = el.decode_contents()
        if has_words(el.get_text()):
            yield "html", html.strip(), lambda tr, el=el, html=html: _replace_inner(el, html, tr)
        return
    run = []
    for child in list(el.children) + [None]:
        inline = child is not None and not isinstance(child, Comment) and (
            isinstance(child, NavigableString) or (child.name not in BLOCK and not skipped(child) and not has_block(child)))
        if inline:
            run.append(child)
            continue
        if run:
            html = "".join(str(n) for n in run)
            if has_words(BeautifulSoup(html, "lxml").get_text()):
                yield "html", html.strip(), lambda tr, run=run, html=html: _replace_run(run, html, tr)
            run = []
        if isinstance(child, Tag):
            yield from _walk(child)


def _fragment(html):
    return list(BeautifulSoup("<div>" + html + "</div>", "lxml").body.div.contents)


def _pad(orig, tr):
    lead = orig[: len(orig) - len(orig.lstrip())]
    trail = orig[len(orig.rstrip()):]
    return lead + tr + trail


def _replace_inner(el, orig, tr):
    el.clear()
    for n in _fragment(_pad(orig, tr)):
        el.append(n)


def _replace_run(run, orig, tr):
    first = run[0]
    for n in _fragment(_pad(orig, tr)):
        first.insert_before(n)
    for n in run:
        n.extract()


# --- Tour page script: captions live in a JS array ------------------------------------------

def tour_script(soup):
    for s in soup.find_all("script"):
        if s.string and "const SHOTS" in s.string:
            return s
    return None


def tour_strings(js):
    shots = json.loads(re.search(r"const SHOTS = (\[.*?\]);\n", js, re.S).group(1))
    out = []
    for s in shots:
        out += [s["tool"], s["title"], s["caption"]]
    leads = re.search(r"const LEADS = \{(.*?)\n\};", js, re.S).group(1)
    for k, v in re.findall(r"^\s*'([^']*)': '((?:[^'\\]|\\.)*)'", leads, re.M):
        out += [k, v]
    return out


def tour_translate(js, tr, lang):
    shots_src = re.search(r"const SHOTS = (\[.*?\]);\n", js, re.S).group(1)
    shots = json.loads(shots_src)
    slugs = {}
    for s in shots:
        en_tool = s["tool"]
        s["tool"] = tr(en_tool)
        slugs[s["tool"]] = re.sub(r"[^a-z0-9]+", "-", en_tool.lower()).strip("-")
        s["title"], s["caption"] = tr(s["title"]), tr(s["caption"])
    js = js.replace(shots_src, json.dumps(shots, ensure_ascii=False))

    def lead(m):
        return "%s'%s': '%s'" % (m.group(1), tr(m.group(2)).replace("'", "\\'"), tr(m.group(3)).replace("'", "\\'"))
    head, body = js.split("const LEADS = {", 1)
    leads, rest = body.split("\n};", 1)
    leads = re.sub(r"^(\s*)'([^']*)': '((?:[^'\\]|\\.)*)'", lead, leads, flags=re.M)
    js = head + "const LEADS = {" + leads + "\n};" + rest
    # Section ids stay English (the slug of a Chinese name would be empty).
    old_slug = "const slug = s => s.toLowerCase()"
    assert old_slug in js
    js = js.replace(old_slug, "const SLUGS = %s;\nconst slug = s => SLUGS[s] || s.toLowerCase()" % json.dumps(slugs, ensure_ascii=False))
    for en, other in LANGS[lang]["tour_js"]:
        assert en in js, "tour script changed, update tour_js: " + en
        js = js.replace(en, other)
    old_src = "const src = kind + '/'"
    assert old_src in js
    return js.replace(old_src, "const src = '/tour/' + kind + '/'")


# --- Translation file -------------------------------------------------------------------------

def store_path(lang):
    return ROOT / "i18n" / (lang + ".json")


def load(lang):
    p = store_path(lang)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def save(lang, data):
    p = store_path(lang)
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def collect():
    """All units in page order: list of (page, kind, en)."""
    seen, out = set(), []
    for page in PAGES:
        soup = parse(ROOT / page)
        found = [(k, t) for k, t, _ in units(soup)]
        s = tour_script(soup)
        if s:
            found += [("text", t) for t in tour_strings(s.string)]
        for kind, text in found:
            if text and text not in seen:
                seen.add(text)
                out.append((page, kind, text))
    return out


def cmd_extract(lang):
    old = load(lang)
    new = {}
    for page, kind, en in collect():
        i = uid(en)
        new[i] = {"page": page, "en": en, lang: old.get(i, {}).get(lang, "")}
    gone = [i for i in old if i not in new and old[i].get(lang)]
    save(lang, new)
    done = sum(1 for v in new.values() if v[lang])
    print(f"{len(new)} units, {done} translated, {len(new) - done} to do; {len(gone)} old translations dropped")


def cmd_todo(lang, limit=None):
    n = 0
    for i, v in load(lang).items():
        if not v[lang]:
            print(f"{i}\t[{v['page']}]\t{v['en']}")
            n += 1
            if limit and n >= int(limit):
                break


def cmd_apply(lang, path):
    data = load(lang)
    text = Path(path).read_text(encoding="utf-8")
    if path.endswith(".json"):
        add = json.loads(text)
    else:  # one unit per line: "<id> <translation>"
        add = dict(re.match(r"^([0-9a-f]{10}) (.*)$", l).groups() for l in text.splitlines() if l.strip())
    bad = [k for k in add if k not in data]
    if bad:
        sys.exit("unknown ids: " + ", ".join(bad))
    for k, v in add.items():
        data[k][lang] = v
    save(lang, data)
    print(f"applied {len(add)}")


def _tags(html):
    soup = BeautifulSoup("<div>" + html + "</div>", "lxml")
    return Counter((t.name, t.get("href"), t.get("src")) for t in soup.body.div.find_all(True))


def _code(html):
    soup = BeautifulSoup("<div>" + html + "</div>", "lxml")
    return sorted(t.get_text() for t in soup.body.div.find_all("code"))


def cmd_check(lang):
    problems = 0
    for i, v in load(lang).items():
        tr = v[lang]
        if not tr:
            continue
        msgs = []
        if _tags(v["en"]) != _tags(tr):
            msgs.append("tags differ: %s vs %s" % (dict(_tags(v["en"])), dict(_tags(tr))))
        if _code(v["en"]) != _code(tr):
            msgs.append("code differs")
        for pat in (r"\\\(.*?\\\)", r"\\\[.*?\\\]"):  # MathJax must stay as is
            if sorted(re.findall(pat, v["en"], re.S)) != sorted(re.findall(pat, tr, re.S)):
                msgs.append("formula differs")
        if msgs:
            problems += 1
            print(i, "; ".join(msgs))
    print(f"{problems} problem(s)")
    return problems


# --- Build ------------------------------------------------------------------------------------

def localise_url(url, base, lang):
    if not url or url.startswith(("#", "mailto:", "tel:", "data:", "javascript:")) or re.match(r"^[a-z]+://", url):
        return url
    absu = urljoin(SITE + base, url)[len(SITE):] if not url.startswith("/") else url
    path, frag = (absu.split("#", 1) + [""])[:2]
    if path in PAGES.values():
        path = "/" + lang + path
    return path + ("#" + frag if frag else "")


def alt_links(path, lang):
    c = LANGS[lang]
    return ('<link rel="alternate" hreflang="en" href="%s%s">'
            '<link rel="alternate" hreflang="%s" href="%s/%s%s">'
            '<link rel="alternate" hreflang="x-default" href="%s%s">' % (SITE, path, c["hreflang"], SITE, lang, path, SITE, path))


def cmd_build(lang):
    c = LANGS[lang]
    data = load(lang)
    trmap = {v["en"]: v[lang] for v in data.values() if v[lang]}
    missing = Counter()

    for page, path in PAGES.items():
        src = ROOT / page
        # 1) English page: alternates + a switch to the other language (only added once)
        html = src.read_text(encoding="utf-8")
        if 'hreflang="%s"' % c["hreflang"] not in html:
            html = html.replace("</head>", alt_links(path, lang) + "\n</head>", 1)
            switch = '<a class="lang" href="/%s%s" hreflang="%s" lang="%s">%s</a>' % (lang, path, c["hreflang"], c["hreflang"], c["switch_label"])
            bar = html.index('<header class="sitebar">')
            cta = html.index('<a class="cta"', bar)
            html = html[:cta] + switch + html[cta:]
            src.write_text(html, encoding="utf-8")

        # 2) Translated page
        soup = parse(src)

        def tr(en):
            en = en.strip()
            if en in trmap:
                return trmap[en]
            missing[page] += 1
            return en
        for kind, text, apply in list(units(soup)):
            t = tr(text)
            if t != text:
                apply(t)
        s = tour_script(soup)
        if s:
            s.string = tour_translate(s.string, tr, lang)

        soup.html["lang"] = c["html_lang"]
        # Google Fonts are blocked in mainland China and have no Chinese glyphs: use system fonts.
        for l in soup.head.find_all("link"):
            if "fonts.g" in (l.get("href") or ""):
                l.decompose()
        soup.head.append(BeautifulSoup('<link rel="stylesheet" href="/assets/i18n.css">', "lxml").link)
        for el in soup.find_all(["a", "img", "source", "link"]):
            for a in ("href", "src"):
                if el.get(a) and not (el.name == "link" and el.get("rel") == ["alternate"]):
                    el[a] = localise_url(el[a], path, lang)
        sw = soup.find("a", class_="lang")
        sw["href"], sw["hreflang"], sw["lang"] = path, "en", "en"
        sw.string = c["back_label"]
        bar = soup.find("header", class_="sitebar")
        note = c["note_legal"] if path == "/legal/" else c["note"]
        bar.insert_after(BeautifulSoup('<div class="i18n-note"><div class="in">%s</div></div>' % note, "lxml").div)

        out = ROOT / lang / page
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("<!DOCTYPE html>\n" + str(soup.html) + "\n", encoding="utf-8")

    # 3) Sitemap with both languages
    urls = "".join("  <url><loc>%s%s</loc></url>\n  <url><loc>%s/%s%s</loc></url>\n" % (SITE, p, SITE, lang, p) for p in IN_SITEMAP)
    (ROOT / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
                                      '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + urls + "</urlset>\n", encoding="utf-8")
    total = sum(missing.values())
    print("built /%s/: %s" % (lang, "all units translated" if not total else
                              "%d untranslated (shown in English): %s" % (total, dict(missing))))


if __name__ == "__main__":
    cmd, lang, *rest = sys.argv[1:]
    {"extract": cmd_extract, "todo": cmd_todo, "apply": cmd_apply, "check": cmd_check, "build": cmd_build}[cmd](lang, *rest)
