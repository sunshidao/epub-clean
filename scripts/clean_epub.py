#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""clean_epub.py — 把 PDF 转出的逐行断句 EPUB 重排为正常段落结构。

用法:
    python clean_epub.py input.epub [-o output.epub]

处理内容:
    1. 逐行断句合并为段落（依据句末标点、行宽、特殊行模式）
    2. 识别并保留表格行、脚注、诗句出处
    3. 清理页码、目录残页、乱码引号
    4. 按章节标题重建目录（NCX）
    5. 重写 OPF / CSS 并打包为标准 EPUB

依赖: beautifulsoup4, lxml
"""
import argparse
import html
import os
import re
import shutil
import tempfile
import warnings
import zipfile

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
from lxml import etree

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

CJK = r"\u4e00-\u9fa5"
H1 = re.compile(r"^第[一二三四五六七八九十百零〇]+章")
H2 = re.compile(r"^第[一二三四五六七八九十百零〇]+节")
H3 = re.compile(r"^[一二三四五六七八九十]+、")
H1_SPECIAL = re.compile(r"^(参考文献|附\s*录|后\s*记|致\s*谢|结\s*语|摘\s*要|内容摘要|Abstract|ABSTRACT)$")
SPACED_CJK = re.compile(rf"^[{CJK}](?: [{CJK}])+$")
NUM_ONLY = re.compile(r"^[\d\s.．\-－—%％,，、()（）/]+$")
DATE_RANGE = re.compile(r"\d{4}\s*[.．\-－]\s*\d{1,2}(?!\d)")
FOOTNOTE = re.compile(r"^[①-⑳](?![、，。；：])")
END_PUNCT = tuple("。！？…”』」）】")
PUNCT_ANY = "，。！？；：、“”‘’（）《》…—"
TOC_DOT = re.compile(r"[.…]{3,}")
PUNCT_ONLY = re.compile(r"^[，。！？；：、”’）】…—]{1,2}$")
CITE_ONLY = re.compile(r"^（[^（）]{1,24}，\s*\d{4}[a-z]?）$")
CITE_TAIL = re.compile(r"^[”’]?（[^（）]{1,24}，\s*\d{4}[a-z]?）$")
CITE_PREFIX = re.compile(r"^（[^（）]{1,24}，\s*\d{4}[a-z]?）")
TABLE_CAP = re.compile(r"^表\s*\d+[\s—\-－.．]*\d*")
ATTR_NAME = re.compile(rf"^[{CJK}]{{2,4}}：$")
LABEL = re.compile(rf"^[^，。；、]{{2,6}}[：:]\s*[^，。；、]{{1,18}}$")


def ends_sentence(t):
    return t.rstrip().endswith(END_PUNCT)


def norm_spaced(raw):
    if SPACED_CJK.fullmatch(raw):
        raw = raw.replace(" ", "")
    if raw.startswith("\u201a"):
        raw = "“" + raw[1:]
    raw = re.sub(r"„{2,}", "……", raw)
    raw = re.sub(r"(?<![A-Za-z])'", "”", raw)
    return raw


def clean_heading(t):
    m = re.match(rf"^(第[一二三四五六七八九十百零〇]+[章节])\s*(.*)$", t)
    if m:
        prefix, rest = m.group(1), m.group(2)
        rest = re.sub(rf"(?<=[{CJK}])\s+(?=[{CJK}])", "", rest).strip()
        return (prefix + " " + rest).strip()
    return re.sub(rf"(?<=[{CJK}])\s+(?=[{CJK}])", "", t).strip()


def strong_table(raw, t):
    if len(raw) <= 12 and NUM_ONLY.fullmatch(raw) and re.search(r"\d", raw) and len(raw) >= 6:
        return True
    if len(raw) <= 22 and DATE_RANGE.search(raw):
        return True
    if len(raw) <= 13 and SPACED_CJK.fullmatch(raw):
        return True
    if raw.startswith("资料来源"):
        return True
    if len(raw) <= 22 and raw.rstrip().endswith("—"):
        return True
    return False


def find_opf(root):
    cont = os.path.join(root, "META-INF", "container.xml")
    tree = etree.parse(cont)
    ns = {"c": "urn:oasis:names:tc:opendocument:xmlns:container"}
    return os.path.join(root, tree.xpath("//c:rootfile", namespaces=ns)[0].get("full-path"))


def read_meta(opf_tree):
    ns = {"opf": "http://www.idpf.org/2007/opf", "dc": "http://purl.org/dc/elements/1.1/"}
    def first(xp):
        r = opf_tree.xpath(xp, namespaces=ns)
        return r[0].text.strip() if r and r[0].text else ""
    return {
        "title": first("//dc:title"),
        "creator": first("//dc:creator"),
        "language": first("//dc:language") or "zh",
        "identifier": first("//dc:identifier[@id='uuid_id']") or first("//dc:identifier"),
    }


def extract(epub, dst):
    with zipfile.ZipFile(epub) as z:
        z.extractall(dst)


def load_lines(src_root, opf_path):
    ns = {"opf": "http://www.idpf.org/2007/opf"}
    opf_tree = etree.parse(opf_path)
    opf_dir = os.path.dirname(opf_path)
    manifest = {}
    for i in opf_tree.xpath("//opf:manifest/opf:item", namespaces=ns):
        manifest[i.get("id")] = i.get("href")
    spine = [manifest[r.get("idref")] for r in opf_tree.xpath("//opf:spine/opf:itemref", namespaces=ns)]

    lines = []
    for href in spine:
        if href.endswith("titlepage.xhtml"):
            continue
        path = os.path.join(opf_dir, href)
        soup = BeautifulSoup(open(path, encoding="utf-8").read(), "lxml")
        for p in soup.find_all("p"):
            inner = p.decode_contents().replace("&nbsp;", "&#160;").strip()
            text = p.get_text().strip()
            if p.find("img"):
                lines.append({"raw": "", "text": "", "html": inner, "img": True})
                continue
            if not text:
                continue
            if text.startswith("\u201a"):
                inner = inner.replace("\u201a", "“", 1)
            if "<" not in inner:
                inner = norm_spaced(inner)
            lines.append({"raw": text, "text": norm_spaced(text), "html": inner, "img": False})
    return opf_tree, spine, lines


def build_blocks(lines):
    blocks = []
    state = {"buf_text": "", "buf_html": "", "buf_kind": "p", "last_len": 0,
             "skip_toc": False, "mode_table": False, "in_refs": False, "dropped": 0}

    def flush():
        if state["buf_text"]:
            blocks.append({"kind": state["buf_kind"], "text": state["buf_text"], "html": state["buf_html"]})
        state["buf_text"], state["buf_html"], state["buf_kind"], state["last_len"] = "", "", "p", 0

    def append_prev(snippet, snippet_html):
        if state["buf_text"]:
            state["buf_text"] += snippet
            state["buf_html"] += snippet_html
            return True
        for b in reversed(blocks):
            if b["kind"] in ("p", "tb", "fn", "attr"):
                b["text"] += snippet
                b["html"] += snippet_html
                return True
        return False

    for i, ln in enumerate(lines):
        if ln["img"]:
            flush()
            state["mode_table"] = False
            blocks.append({"kind": "img", "text": "", "html": ln["html"]})
            continue

        t = ln["text"]
        raw = ln["raw"]

        if not state["skip_toc"] and re.fullmatch(r"目\s*录", t):
            state["skip_toc"] = True
            continue
        if state["skip_toc"]:
            nxt = lines[i + 1]["text"] if i + 1 < len(lines) else ""
            if H1.match(t) and not TOC_DOT.search(nxt):
                state["skip_toc"] = False
            else:
                continue

        if re.fullmatch(r"\d{1,4}", t):
            prev = lines[i - 1]["text"] if i > 0 else ""
            nxt = lines[i + 1]["text"] if i + 1 < len(lines) else ""
            if len(prev) > 12 and len(nxt) > 12:
                state["dropped"] += 1
                continue
            flush()
            blocks.append({"kind": "tb", "text": t, "html": ln["html"]})
            continue

        if PUNCT_ONLY.fullmatch(t) or CITE_ONLY.fullmatch(t):
            if append_prev(t, ln["html"]):
                state["last_len"] = len(t)
                continue

        if TABLE_CAP.match(t) and len(t) <= 60:
            flush()
            state["mode_table"] = True
            blocks.append({"kind": "tb", "text": t, "html": ln["html"]})
            continue

        nxt = lines[i + 1]["text"] if i + 1 < len(lines) else ""
        if t.startswith("资料来源"):
            flush()
            state["mode_table"] = False
            blocks.append({"kind": "tb", "text": t, "html": ln["html"]})
            continue
        if ATTR_NAME.fullmatch(t) and nxt.startswith("《"):
            flush()
            state["buf_text"], state["buf_html"], state["last_len"] = t, ln["html"], len(t)
            state["buf_kind"] = "attr"
            continue

        if H1.match(t) or H1_SPECIAL.match(t):
            flush()
            state["mode_table"] = False
            ht = clean_heading(t)
            state["in_refs"] = "参考文献" in ht
            blocks.append({"kind": "h1", "text": ht, "html": ""})
            continue

        if state["in_refs"] and (re.match(rf"^[{CJK}]{{2,4}}(?:等|主编)?，\s*\d{{4}}", t)
                                 or re.match(r"^[A-Z][A-Za-z\-'’]+,\s*[A-Z]", t)):
            flush()
        if H2.match(t):
            flush()
            state["mode_table"] = False
            blocks.append({"kind": "h2", "text": clean_heading(t), "html": ""})
            continue
        if H3.match(t) and len(t) <= 40 and not ends_sentence(t):
            flush()
            state["mode_table"] = False
            blocks.append({"kind": "h3", "text": clean_heading(t), "html": ""})
            continue

        if FOOTNOTE.match(t) and len(t) <= 45:
            flush()
            state["mode_table"] = False
            state["buf_text"], state["buf_html"], state["last_len"] = t, ln["html"], len(t)
            state["buf_kind"] = "fn"
            continue

        if LABEL.match(t):
            flush()
            state["mode_table"] = False
            blocks.append({"kind": "tb", "text": t, "html": ln["html"]})
            continue

        if strong_table(raw, t):
            state["mode_table"] = True
        if state["mode_table"]:
            nxt_len = len(lines[i + 1]["text"]) if i + 1 < len(lines) else 0
            if not strong_table(raw, t):
                if len(t) >= 16 and (nxt_len >= 16 or ends_sentence(t)):
                    state["mode_table"] = False
                elif ends_sentence(t) and len(t) > 12:
                    state["mode_table"] = False
            if state["mode_table"]:
                flush()
                blocks.append({"kind": "tb", "text": t, "html": ln["html"]})
                continue

        if (blocks and blocks[-1]["kind"] == "tb" and len(t) <= 14
                and not any(c in t for c in "。！？；")):
            flush()
            blocks.append({"kind": "tb", "text": t, "html": ln["html"]})
            continue

        short_verse = (len(t) <= 14 and state["last_len"] <= 14
                       and not any(c in t for c in PUNCT_ANY)
                       and not any(c in state["buf_text"] for c in PUNCT_ANY))
        if state["buf_text"] and not ends_sentence(state["buf_text"]) and not short_verse:
            sep = " " if (state["buf_text"][-1].isascii() and state["buf_text"][-1].isalnum()
                          and t[0].isascii() and t[0].isalnum()) else ""
            state["buf_text"] += sep + t
            state["buf_html"] += sep + ln["html"]
            state["last_len"] = len(t)
            if state["buf_text"].endswith("》") and "：" in state["buf_text"]:
                flush()
        else:
            flush()
            state["buf_text"], state["buf_html"], state["last_len"] = t, ln["html"], len(t)

    flush()

    merged = []
    for b in blocks:
        if merged and b["kind"] == "p":
            prev = merged[-1]
            if prev["kind"] in ("p", "tb", "fn", "attr"):
                txt = b["text"]
                if txt and txt[0] in "。，、；：" and prev["text"].endswith(("”", "’", "》", "）", "」")):
                    prev["text"] += txt
                    prev["html"] += b["html"]
                    continue
                if PUNCT_ONLY.fullmatch(txt) or CITE_TAIL.fullmatch(txt):
                    prev["text"] += txt
                    prev["html"] += b["html"]
                    continue
                m = CITE_PREFIX.match(txt)
                if m and len(txt) > m.end() and "<" not in b["html"]:
                    prev["text"] += m.group(0)
                    prev["html"] += html.escape(m.group(0))
                    b["text"] = txt[m.end():]
                    b["html"] = html.escape(b["text"])
        merged.append(b)
    return merged, state["dropped"]


def group_chapters(blocks, max_size=90000, split_at=45000):
    groups, cur = [], {"title": None, "blocks": []}
    for b in blocks:
        if b["kind"] == "h1":
            if cur["blocks"] or cur["title"]:
                groups.append(cur)
            cur = {"title": b["text"], "blocks": [b]}
        else:
            cur["blocks"].append(b)
    groups.append(cur)

    final = []
    for g in groups:
        if sum(len(b["text"]) for b in g["blocks"]) <= max_size:
            final.append(g)
            continue
        part, size = {"title": g["title"], "blocks": []}, 0
        for b in g["blocks"]:
            if b["kind"] == "h2" and size > split_at:
                final.append(part)
                part, size = {"title": b["text"], "blocks": []}, 0
            part["blocks"].append(b)
            size += len(b["text"])
        final.append(part)
    return final


CSS = """body { margin: 0 6pt; line-height: 1.7; }
p { margin: 0 0 0.45em 0; text-indent: 2em; text-align: justify; }
h1 { font-size: 1.45em; text-align: center; margin: 1.6em 0 1em; line-height: 1.4; font-weight: bold; }
h2 { font-size: 1.15em; margin: 1.4em 0 0.6em; text-indent: 0; line-height: 1.5; }
h3 { font-size: 1em; margin: 1.1em 0 0.4em; text-indent: 0; font-weight: bold; }
p.tb { text-indent: 0; margin: 0.1em 0; font-size: 0.92em; }
p.fn { text-indent: 0; margin: 0.2em 0; font-size: 0.88em; }
p.attr { text-indent: 0; text-align: right; margin: 0.2em 0 0.8em 0; font-size: 0.92em; }
img { max-width: 100%; }
"""


def write_chapters(final, text_dir, css_rel):
    toc, files, sid = [], [], 0
    for idx, g in enumerate(final, start=1):
        name = "front.xhtml" if g["title"] is None else f"ch{idx:02d}.xhtml"
        body = []
        for b in g["blocks"]:
            if b["kind"] in ("h1", "h2", "h3"):
                sid += 1
                anchor = f"s{sid}"
                body.append(f'<{b["kind"]} id="{anchor}">{html.escape(b["text"])}</{b["kind"]}>')
                if b["kind"] in ("h1", "h2"):
                    toc.append({"file": name, "anchor": anchor, "title": b["text"],
                                "level": 1 if b["kind"] == "h1" else 2})
            elif b["kind"] == "img":
                body.append(b["html"])
            elif b["kind"] in ("tb", "fn", "attr"):
                body.append(f'<p class="{b["kind"]}">{b["html"]}</p>')
            else:
                body.append(f'<p>{b["html"]}</p>')
        title = g["title"] or "扉页"
        doc = ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
               '<html xmlns="http://www.w3.org/1999/xhtml">\n<head>\n'
               f'<title>{html.escape(title)}</title>\n'
               f'<link href="{css_rel}" rel="stylesheet" type="text/css"/>\n'
               '</head>\n<body>\n' + "\n".join(body) + "\n</body>\n</html>\n")
        with open(os.path.join(text_dir, name), "w", encoding="utf-8") as fh:
            fh.write(doc)
        files.append(name)
    return toc, files


def write_opf(opf_path, meta, files, text_dir, opf_dir, has_cover):
    rel = os.path.relpath(text_dir, opf_dir).replace("\\", "/")
    prefix = "" if rel == "." else rel + "/"
    items = []
    spine_refs = []
    if has_cover:
        items.append('<item id="cover" href="cover.jpeg" media-type="image/jpeg"/>')
        spine_refs.append('<itemref idref="cover"/>')
    for i, name in enumerate(files, start=1):
        items.append(f'<item id="f{i}" href="{prefix}{name}" media-type="application/xhtml+xml"/>')
        spine_refs.append(f'<itemref idref="f{i}"/>')
    items.append('<item id="css" href="stylesheet.css" media-type="text/css"/>')
    items.append('<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>')

    creator_attr = f' opf:file-as="{html.escape(meta["creator"])}" opf:role="aut"' if meta["creator"] else ""
    creator_tag = f'<dc:creator{creator_attr}>{html.escape(meta["creator"])}</dc:creator>\n' if meta["creator"] else ""
    opf = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uuid_id">\n'
           '<metadata xmlns:opf="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
           f'<dc:language>{html.escape(meta["language"])}</dc:language>\n'
           f'<dc:title>{html.escape(meta["title"])}</dc:title>\n'
           + creator_tag +
           f'<dc:identifier id="uuid_id">{html.escape(meta["identifier"])}</dc:identifier>\n'
           + ('<meta name="cover" content="cover"/>\n' if has_cover else '') +
           '</metadata>\n<manifest>\n' + "\n".join(items) + '\n</manifest>\n'
           '<spine toc="ncx">\n' + "\n".join(spine_refs) + '\n</spine>\n'
           '</package>\n')
    open(opf_path, "w", encoding="utf-8").write(opf)


def write_ncx(opf_dir, toc, meta):
    navs = []
    for i, e in enumerate(toc, start=1):
        navs.append(f'<navPoint id="n{i}" playOrder="{i}"><navLabel><text>{html.escape(e["title"])}</text></navLabel>'
                    f'<content src="{e["file"]}#{e["anchor"]}"/></navPoint>')
    ncx = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1" xml:lang="zh">\n'
           f'<head><meta name="dtb:uid" content="{html.escape(meta["identifier"])}"/>'
           '<meta name="dtb:depth" content="2"/><meta name="dtb:totalPageCount" content="0"/>'
           '<meta name="dtb:maxPageNumber" content="0"/></head>\n'
           f'<docTitle><text>{html.escape(meta["title"])}</text></docTitle>\n<navMap>\n'
           + "\n".join(navs) + '\n</navMap>\n</ncx>\n')
    open(os.path.join(opf_dir, "toc.ncx"), "w", encoding="utf-8").write(ncx)


def pack(build_dir, out_epub):
    if os.path.exists(out_epub):
        os.remove(out_epub)
    with zipfile.ZipFile(out_epub, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for root, _dirs, fs in os.walk(build_dir):
            for fn in fs:
                full = os.path.join(root, fn)
                arc = os.path.relpath(full, build_dir).replace("\\", "/")
                if arc == "mimetype":
                    continue
                z.write(full, arc, compress_type=zipfile.ZIP_DEFLATED)


def main():
    ap = argparse.ArgumentParser(description="把逐行断句的 EPUB 重排为正常段落结构")
    ap.add_argument("input", help="输入 EPUB 路径")
    ap.add_argument("-o", "--output", help="输出 EPUB 路径（默认在原文件名后加（整理版））")
    args = ap.parse_args()

    out_epub = args.output or os.path.splitext(args.input)[0] + "（整理版）.epub"

    tmp = tempfile.mkdtemp(prefix="epubclean_")
    try:
        build = os.path.join(tmp, "build")
        extract(args.input, build)

        opf_path = find_opf(build)
        opf_dir = os.path.dirname(opf_path)
        opf_tree, spine, lines = load_lines(build, opf_path)
        meta = read_meta(opf_tree)
        print("原始行数:", len(lines))

        text_dir = os.path.dirname(os.path.join(opf_dir, spine[0])) if spine else opf_dir
        os.makedirs(text_dir, exist_ok=True)

        blocks, dropped = build_blocks(lines)
        print("合并后块数:", len(blocks), "| 丢弃页码:", dropped)
        print("段落字符数:", sum(len(b["text"]) for b in blocks if b["kind"] == "p"))

        final = group_chapters(blocks)
        for href in spine:
            p = os.path.join(opf_dir, href)
            if os.path.exists(p):
                os.remove(p)
        css_rel = os.path.relpath(os.path.join(opf_dir, "stylesheet.css"), text_dir).replace("\\", "/")
        open(os.path.join(opf_dir, "stylesheet.css"), "w", encoding="utf-8").write(CSS)

        toc, files = write_chapters(final, text_dir, css_rel)
        has_cover = os.path.exists(os.path.join(opf_dir, "cover.jpeg")) or any(
            "cover" in f.lower() for f in os.listdir(opf_dir))
        write_opf(opf_path, meta, files, text_dir, opf_dir, has_cover)
        write_ncx(opf_dir, toc, meta)

        for f in [opf_path] + [os.path.join(text_dir, n) for n in files]:
            etree.parse(f)

        pack(build, out_epub)
        print("目录条目:", len(toc))
        print("输出:", out_epub, os.path.getsize(out_epub), "bytes")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
