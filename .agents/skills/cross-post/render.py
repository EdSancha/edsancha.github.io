#!/usr/bin/env python3
"""Render a post body as paste-ready HTML for the Substack and LinkedIn editors.

Usage: render.py blog/_posts/YYYY-MM-DD-slug.markdown OUT_DIR

Writes to OUT_DIR:
  substack.html, linkedin.html    the body as HTML (kramdown, same renderer as the site)
  paste-substack.js, paste-linkedin.js
                                  a snippet for the Chrome javascript tool: pastes the
                                  HTML into the focused editor as a synthetic paste event
                                  and returns counts of h2/li/a/hr to check against.

Differences between the variants:
  - Both: links to other edsancha.com posts that have a canonical_url are rewritten to
    that Substack URL, so newsletter readers stay on the newsletter.
  - Substack: the "[Subscribe now](...)" line is dropped (Substack adds its own button).
  - LinkedIn: the Subscribe line is kept, pointing at Substack.
  - Both: `{{ '/path' | relative_url }}` becomes a full https://edsancha.com address.
  - Both: tables become bullet lists ("Swim: 34:54 (6th)"), because neither editor
    takes a table. The column headings this drops are printed as notes.

Run from the repository root. kramdown comes from the site's gems, so run `make install`
once first. Like the Makefile, this uses Homebrew's Ruby when it is installed.
"""
import json
import os
import re
import shutil
import subprocess
import sys

POST_LINK = re.compile(
    r"https?://(?:www\.)?edsancha\.com/blog/(?:[\w-]+/)*(\d{4})/(\d{2})/(\d{2})/([\w-]+)\.html"
)
SUBSCRIBE = re.compile(r"^\[Subscribe now\]\([^)]*\)\s*$", re.M)

# Images and internal links in posts. The pipe would also make kramdown read the line as a table.
RELATIVE_URL = re.compile(r"""\{\{\s*(['"])(/[^'"]*)\1\s*\|\s*relative_url\s*\}\}""")
SITE = "https://edsancha.com"

# Same places the Makefile looks: macOS's own Ruby is too old for the Gemfile.
HOMEBREW_RUBY = ("/opt/homebrew/opt/ruby/bin", "/usr/local/opt/ruby/bin")

PASTE_JS = """const html = %s;
const ed = document.activeElement && document.activeElement.closest('[contenteditable="true"]');
if (!ed) throw new Error('Click into the editor body first');
const dt = new DataTransfer();
dt.setData('text/html', html);
dt.setData('text/plain', ed.innerText || ' ');
ed.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true}));
await new Promise(r => setTimeout(r, 1500));
({expected: %s, got: {h2: ed.querySelectorAll('h2,h3').length, li: ed.querySelectorAll('li').length,
  a: ed.querySelectorAll('a').length, hr: ed.querySelectorAll('hr').length}})
"""


def front_matter_and_body(text):
    parts = text.split("---\n", 2)
    if len(parts) < 3 or parts[0].strip():
        sys.exit("No front matter found")
    return parts[1], parts[2]


def canonical_for(match):
    y, m, d, slug = match.groups()
    for ext in ("markdown", "md"):
        path = f"blog/_posts/{y}-{m}-{d}-{slug}.{ext}"
        if os.path.exists(path):
            fm, _ = front_matter_and_body(open(path, encoding="utf-8").read())
            found = re.search(r'^canonical_url:\s*"?([^"\n]+)"?', fm, re.M)
            return found.group(1) if found else match.group(0)
    return match.group(0)


def bundler_env():
    env = os.environ.copy()
    for path in HOMEBREW_RUBY:
        if os.path.isdir(path):
            env["PATH"] = path + os.pathsep + env.get("PATH", "")
            break
    return env


def kramdown(markdown):
    ruby = "print Kramdown::Document.new(STDIN.read, auto_ids: false).to_html"
    env = bundler_env()
    bundle = shutil.which("bundle", path=env.get("PATH"))
    if not bundle:
        sys.exit("Bundler not found. Install Ruby (macOS: brew install ruby), then run `make install`.")
    out = subprocess.run(
        [bundle, "exec", "ruby", "-EUTF-8:UTF-8", "-rkramdown", "-e", ruby],
        input=markdown, capture_output=True, encoding="utf-8", env=env,
    )
    if out.returncode:
        sys.exit(f"{out.stderr.strip()}\n\nkramdown did not run. Install the site's gems with "
                 "`make install`, then try again from the repository root.")
    # Editors turn whitespace between tags into empty paragraphs.
    return re.sub(r">\s+<", "><", out.stdout).strip()


def table_to_list(table, notes):
    """One <li> per body row: "first: second", then "(third)" or "Heading: value" pairs."""
    head, items = [], []
    for row in re.findall(r"<tr>(.*?)</tr>", table, re.S):
        if "<th" in row:
            head = [c.strip() for c in re.findall(r"<th[^>]*>(.*?)</th>", row, re.S)]
            continue
        # kramdown writes an empty cell as a non-breaking space; strip() removes it.
        cells = [c.strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        text = ": ".join(c for c in cells[:2] if c)
        rest = [(i, c) for i, c in enumerate(cells) if i >= 2 and c]
        if len(cells) == 3 and rest:
            text = f"{text} ({rest[0][1]})" if text else rest[0][1]
        else:
            pairs = [f"{head[i]}: {c}" if i < len(head) and head[i] else c for i, c in rest]
            text = ", ".join(([text] if text else []) + pairs)
        if text:
            items.append(f"<li>{text}</li>")
    dropped = [h for h in (head if len(head) <= 3 else head[:2]) if h]
    notes.append("note: table turned into a list" + (
        "; column headings left out: " + ", ".join(re.sub(r"<[^>]+>", "", h) for h in dropped)
        if dropped else ""))
    return f"<ul>{''.join(items)}</ul>" if items else ""


def tables_to_lists(html, notes):
    return re.sub(r"<table[^>]*>.*?</table>", lambda m: table_to_list(m.group(0), notes), html, flags=re.S)


def counts(html):
    return {tag: len(re.findall(p, html)) for tag, p in
            {"h2": r"<h[23][ >]", "li": r"<li[ >]", "a": r"<a ", "hr": r"<hr"}.items()}


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    post, out_dir = sys.argv[1], sys.argv[2]
    os.makedirs(out_dir, exist_ok=True)
    _, body = front_matter_and_body(open(post, encoding="utf-8").read())
    body = RELATIVE_URL.sub(lambda m: SITE + m.group(2), body)
    body = POST_LINK.sub(canonical_for, body).strip() + "\n"
    variants = {"substack": SUBSCRIBE.sub("", body), "linkedin": body}
    for name, markdown in variants.items():
        notes = []
        html = tables_to_lists(kramdown(markdown), notes)
        with open(os.path.join(out_dir, f"{name}.html"), "w", encoding="utf-8") as f:
            f.write(html)
        with open(os.path.join(out_dir, f"paste-{name}.js"), "w", encoding="utf-8") as f:
            f.write(PASTE_JS % (json.dumps(html), json.dumps(counts(html))))
        print(f"{name}: {counts(html)}")
    print("\n".join(notes), end="\n" if notes else "")  # the same for both variants
    for tag in sorted(set(re.findall(r"\{[{%].*?[}%]\}", body))):
        print("warning: Liquid tag left in the text, replace it by hand:", tag)
    for link in sorted(set(POST_LINK.findall(body))):
        print("warning: edsancha.com post link has no canonical_url:", "/".join(link))


if __name__ == "__main__":
    main()
