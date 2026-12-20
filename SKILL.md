---
name: epub-clean
description: "Fixes EPUBs converted from PDF that split text into one-line paragraphs: merges lines into paragraphs, keeps tables and footnotes, rebuilds the TOC. Invoke when user gives a badly segmented EPUB."
---

# EPUB 段落重排（epub-clean）

## 适用场景

PDF 转换而来的 EPUB 常见症状：

- 每个物理行都是独立 `<p>`，一段话被拆成十几行
- 每行平均 10～15 字，阅读时频繁换行
- 目录是从 PDF 排版残留复制来的，点击跳转错乱
- 表格被拆成一行一个单元格，正文被当成表格或反之

本技能把这些书重排为「一段一个 `<p>`、目录可跳转」的标准 EPUB。

## 使用方法

```bash
pip install beautifulsoup4 lxml
python scripts/clean_epub.py 原书.epub -o 整理版.epub
```

不带 `-o` 时输出为 `原书（整理版）.epub`。脚本会自动解包、清洗、重打包，不修改原文件。

## 处理逻辑

1. **逐行分类**：先判定每行属于正文、章节标题、表格行、脚注、诗句出处还是页码。
2. **段落合并**：非句末行进入缓冲区，遇到句末标点（`。！？…”』」）】`）、标题、表格行或特殊模式时输出段落。
3. **表格识别**：`表 X—Y` 标题行进入表格模式，后续短行作为表格行保留，长行或句末行退出。
4. **目录重建**：丢弃原目录残页，按 `第X章` / `第X节` / `一、` 重新生成两级 NCX。
5. **乱码修复**：段首 `‚` 还原为 `“`，`„„` 还原为 `……`，行尾误编码的 `'` 还原为 `”`。
6. **后处理**：孤立标点、`（某某访谈，2009）` 一类引文标记并回相邻段落；以标点开头的段落并回上一段。

## 输出特征

- 正文段落平均 60～100 字，中位 40 字左右
- 首行缩进用 CSS `text-indent: 2em`，不写死字号，阅读器可自由调节
- 无内嵌字体、无绝对定位，微信读书 / Kindle / calibre 均正常

## 已知限制

- 表格不做真实表格重建，只保留为紧凑的逐行样式（`p.tb`）
- 页底脚注会随正文顺序出现，不自动移到章末
- 跨页断开的段落若被页码或脚注打断，可能留下以逗号结尾的段落
- 仅针对中文为主、由 PDF 转换而来的 EPUB；原生排版良好的 EPUB 无需使用
