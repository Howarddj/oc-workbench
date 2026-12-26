#!/usr/bin/env python3
"""Regenerate ocwb/data/docs.json from OpenCore's Docs/Configuration.tex.

usage: gen_docs.py /path/to/Configuration.tex ocwb/data/docs.json
"""
import json
import re
import sys

SECTIONS = ("ACPI", "Booter", "DeviceProperties", "Kernel", "Misc",
            "NVRAM", "PlatformInfo", "UEFI")


def plain(tex):
    tex = re.sub(r"(?m)^\s*%.*$", "", tex)
    tex = re.sub(r"\\href\{[^}]*\}", "", tex)
    tex = re.sub(r"\\hyperref\[[^\]]*\]", "", tex)
    for _ in range(4):
        tex = re.sub(r"\\(?:text\w+|emph|mbox)\{([^{}]*)\}", r"\1", tex)
    tex = tex.replace("\\textbackslash{}", "\\").replace("\\textbackslash", "\\")
    tex = tex.replace("~", " ").replace("\\ ", " ")
    tex = tex.replace("\\textasciitilde{}", "~").replace("\\textasciitilde", "~")
    tex = re.sub(r"\\item\s*", "\n• ", tex)
    tex = re.sub(r"\\(begin|end)\{[^}]*\}(\[[^\]]*\])?(\{[^}]*\})?", "", tex)
    tex = re.sub(r"\\(tightlist|medskip|bigskip|smallskip|hline|noindent)\b", "", tex)
    tex = re.sub(r"\\([_&%#${}])", r"\1", tex)
    tex = tex.replace("-{}-", "--").replace("{}", "").replace("\\\\", "\n")
    tex = re.sub(r"[ \t]+", " ", tex)
    tex = re.sub(r" ?\n ?", "\n", tex)
    # join hard-wrapped lines, keep paragraphs and bullets
    tex = re.sub(r"(?<!\n)\n(?!\n|•)", " ", tex)
    return re.sub(r"\n{3,}", "\n\n", tex).strip()


def main(source, target):
    text = open(source, encoding="utf-8").read()
    docs = {}
    parts = re.split(r"(?m)^\\(section|subsection|subsubsection)\{([^}]*)\}", text)
    section = None
    for i in range(1, len(parts), 3):
        level, title, body = parts[i:i + 3]
        if level == "section":
            section = title if title in SECTIONS else None
            continue
        if not section or not title.endswith("Properties"):
            continue
        group = title[:-len("Properties")].strip().replace(" ", "")
        prefix = [section] + ([group] if group else [])
        items = re.split(r"(?m)^\\item[ \t]*(?:\\label\{[^}]*\})?\s*\n\s*\\texttt\{([^}]*)\}[^\n]*\n(?:[^\n]*\n){0,2}?(?=\s*\\textbf\{Type\})", body)
        for j in range(1, len(items), 2):
            key = items[j].replace("\\_", "_")
            entry = items[j + 1]
            m = re.search(r"\\textbf\{Description\}:(.*)", entry, re.S)
            desc = m.group(1) if m else ""
            # stop where the enclosing list ends
            depth, end = 0, len(desc)
            for t in re.finditer(r"\\(begin|end)\{(itemize|enumerate)\}", desc):
                depth += 1 if t.group(1) == "begin" else -1
                if depth < 0:
                    end = t.start()
                    break
            head = entry[:m.start()] if m else entry
            entry_doc = {"info": plain(head), "text": plain(desc[:end])[:6000]}
            targets = [prefix]
            if prefix == ["Misc", "Entry"]:
                targets = [["Misc", "Entries"], ["Misc", "Tools"]]
            for target_prefix in targets:
                docs["/".join(target_prefix + [key])] = entry_doc
    with open(target, "w", encoding="utf-8") as f:
        json.dump(docs, f, ensure_ascii=False, indent=0, sort_keys=True)
    print(len(docs), "entries")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
