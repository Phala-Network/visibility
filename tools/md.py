"""Render the Markdown that specification/ uses to HTML: md.to_html(text, link=None, shift=0)

Covers what those files contain and no more: headings, paragraphs, bullet and numbered lists, tables, fenced
code, HTML comments (dropped), and inline `code`, **bold**, *emphasis*, [links](target), <https://autolinks> and bare
https links. `link` maps a link target to the one to write; `shift` moves every heading down that many levels;
`prefix` starts every heading's id, so that two documents on one page do not share one.
Standard library only.
"""
import html
import re

_INLINE = re.compile(
    r"`([^`]+)`"                                    # 1 code
    r"|\*\*([^*]+)\*\*"                             # 2 bold
    r"|(?<![\w*])\*([^*\s][^*]*)\*(?![\w*])"         # 3 emphasis
    r"|\[([^\]]+)\]\(([^)\s]+)\)"                   # 4,5 link
    r"|<(https://[^\s>]+)>"                         # 6 autolink
    r"|(?<![\w\"=/])(https://[^\s<)]+[^\s<).,;:])"  # 7 bare link
)


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def inline(text, link=None):
    """One line of text to HTML. Everything that is not markup is escaped."""
    out, last = [], 0
    for match in _INLINE.finditer(text):
        out.append(html.escape(text[last:match.start()], quote=False))
        code, bold, emphasis, label, target, auto, bare = match.groups()
        if code is not None:
            out.append(f"<code>{html.escape(code, quote=False)}</code>")
        elif bold is not None:
            out.append(f"<strong>{inline(bold, link)}</strong>")
        elif emphasis is not None:
            out.append(f"<em>{inline(emphasis, link)}</em>")
        else:
            href = target or auto or bare
            if label is not None and link:
                href = link(href)
            out.append(f'<a href="{html.escape(href)}">{inline(label, link) if label is not None else html.escape(href, quote=False)}</a>')
        last = match.end()
    out.append(html.escape(text[last:], quote=False))
    return "".join(out)


def _cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def to_html(text, link=None, shift=0, prefix=""):
    lines = re.sub(r"<!--.*?-->", "", text, flags=re.S).splitlines()
    out, i = [], 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
        elif line.startswith("```"):
            body = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                body.append(lines[i])
                i += 1
            i += 1
            out.append("<pre><code>" + html.escape("\n".join(body), quote=False) + "</code></pre>")
        elif match := re.match(r"(#{1,6})\s+(.*)", line):
            level = min(6, len(match.group(1)) + shift)
            title = match.group(2).strip()
            out.append(f'<h{level} id="{prefix}{slug(re.sub(r"[`*]", "", title))}">{inline(title, link)}</h{level}>')
            i += 1
        elif line.lstrip().startswith("|") and i + 1 < len(lines) and re.match(r"\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            head = _cells(line)
            i += 2
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(_cells(lines[i]))
                i += 1
            out.append('<div class="scroll"><table><thead><tr>' + "".join(f"<th>{inline(c, link)}</th>" for c in head)
                       + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(f"<td>{inline(c, link)}</td>" for c in row) + "</tr>" for row in rows)
                       + "</tbody></table></div>")
        elif match := re.match(r"(\s*)([-*]|\d+\.)\s+", line):
            tag = "ol" if match.group(2)[0].isdigit() else "ul"
            marker = re.compile(r"\s*(?:\d+\.)\s+" if tag == "ol" else r"\s*[-*]\s+")
            items = []
            while i < len(lines) and lines[i].strip():
                if found := marker.match(lines[i]):
                    items.append(lines[i][found.end():].strip())
                elif lines[i].startswith(" ") and items:
                    items[-1] += " " + lines[i].strip()  # a wrapped line of the item above
                else:
                    break
                i += 1
            out.append(f"<{tag}>" + "".join(f"<li>{inline(item, link)}</li>" for item in items) + f"</{tag}>")
        else:
            block = []
            while i < len(lines) and lines[i].strip() and not re.match(r"(#{1,6}\s|```|\s*([-*]|\d+\.)\s+|\s*\|)", lines[i]):
                block.append(lines[i].strip())
                i += 1
            if not block:  # a line that only looked like the start of another block
                block.append(lines[i].strip())
                i += 1
            out.append(f"<p>{inline(' '.join(block), link)}</p>")
    return "\n".join(out)
