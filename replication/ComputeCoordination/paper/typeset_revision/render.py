"""Typeset a Markdown revision and verify its course page limit and PDF text."""

import argparse
from html import escape
from html.parser import HTMLParser
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unicodedata

import fitz
from markdown_it import MarkdownIt


HERE = Path(__file__).resolve().parent
MARKDOWN = MarkdownIt('commonmark', {'html': False}).enable('table')
PAGE_LIMIT = 8


def chromium_path(explicit):
    candidates = [explicit] if explicit else [
        shutil.which(name) for name in ('msedge', 'google-chrome', 'chromium', 'chromium-browser')
    ] + [
        Path(os.environ.get(location, 'C:/Program Files')) / relative
        for location in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA')
        for relative in ('Microsoft/Edge/Application/msedge.exe', 'Google/Chrome/Application/chrome.exe')
    ]
    for candidate in filter(None, candidates):
        if Path(candidate).is_file():
            return str(Path(candidate).resolve())
    raise FileNotFoundError('Install Microsoft Edge or Chromium, or provide --browser.')


def render_blocks(tokens):
    html = MARKDOWN.renderer.render(tokens, MARKDOWN.options, {})
    html = re.sub(r'(<p><img\b.*?</p>)\s*(<p><strong>Figure 1\.</strong>.*?</p>)',
                  r'<div class="figure-block">\1\2</div>', html, flags=re.DOTALL)

    def wrap_table(match):
        table = match.group()
        headers = len(re.findall(r'<th[ >]', table.split('</tr>', 1)[0]))
        variant = ' wide' if headers >= 6 or any(label in table.split('</tr>', 1)[0] for label in
                    ('Decision study', 'Fully correct / assigned', 'Local configuration')) else ''
        return f'<div class="table-block{variant}">{table}</div>'

    return re.sub(r'<table>.*?</table>', wrap_table, html, flags=re.DOTALL)


def make_html(source, columns):
    tokens = MARKDOWN.parse(source.read_text(encoding='utf-8-sig'))
    headings = [
        (index, token.tag, tokens[index + 1].content)
        for index, token in enumerate(tokens)
        if token.type == 'heading_open' and token.level == 0
    ]
    if not headings or headings[0][:2] != (0, 'h1'):
        raise ValueError('The manuscript needs one opening H1 title.')
    title = headings[0][2]
    abstract = next(i for i, _, name in headings if name.casefold() == 'abstract')
    body = next(i for i, tag, _ in headings if i > abstract and tag == 'h2')
    back = next(i for i, _, name in headings if name.casefold() == 'references')
    if not 3 <= abstract < body < back:
        raise ValueError('Expected a title, abstract, main sections, and references in that order.')
    byline = render_blocks(tokens[3:abstract])
    front = render_blocks(tokens[:3]) + '<div class="byline">' + byline + '</div>'
    variant = ' columns' if columns == 2 else ''
    parts = [front, *(f'<section class="{cls}">{render_blocks(tokens[start:stop])}</section>'
                      for cls, start, stop in [('abstract', abstract, body),
                                               ('body' + variant, body, back),
                                               ('back', back, None)])]
    body_html = '\n'.join(parts)
    css = (HERE / 'paper.css').read_text(encoding='utf-8')
    source_base = escape(source.parent.as_uri().rstrip('/') + '/', quote=True)
    html = f'''<!doctype html>
<html lang="en"><meta charset="utf-8"><title>{escape(title)}</title>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src file: data:">
<base href="{source_base}"><style>{css}</style><body>{body_html}</body></html>'''
    return html, body_html


class VisibleText(HTMLParser):
    """Collect Markdown's visible HTML text, including list markers."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.lists = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in ('ol', 'ul'):
            self.lists.append(int(dict(attrs).get('start', '1')) if tag == 'ol' else None)
        if tag == 'li':
            number = self.lists[-1]
            self.parts.append('•' if number is None else f'{number}.')
            if number is not None:
                self.lists[-1] += 1

    def handle_endtag(self, tag):
        if tag in ('ol', 'ul'):
            self.lists.pop()


def canonical(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text))


def verify_pdf(pdf, body_html):
    parser = VisibleText()
    parser.feed(body_html)
    expected = canonical(''.join(parser.parts))
    rendered, main_pages, sizes = [], None, []
    with fitz.open(pdf) as pages:
        for page in pages:
            spans = [span for block in page.get_text('dict')['blocks'] if block['type'] == 0
                     for line in block['lines'] for span in line['spans']]
            # Chromium adds the running page number below the 46 pt bottom margin.
            content = [span for span in spans if span['bbox'][1] < page.rect.height - 40]
            footers = [span['text'] for span in spans if span not in content]
            if footers != [str(page.number + 1)]:
                raise ValueError(f'Page {page.number + 1} has an unexpected footer: {footers}.')
            for span in content:
                x0, y0, x1, y1 = span['bbox']
                if not (54 <= x0 <= x1 <= page.rect.width - 54
                        and 43 <= y0 <= y1 <= page.rect.height - 43):
                    raise ValueError(f'Page {page.number + 1} overflows at {span["text"]!r}: {span["bbox"]}.')
            sizes.extend(span['size'] for span in content)
            page_text = canonical(''.join(span['text'] for span in content))
            if not page_text:
                raise ValueError(f'Page {page.number + 1} is empty.')
            if main_pages is None and page_text.startswith('References'):
                main_pages = page.number
            rendered.append(page_text)
    if main_pages is None or not 1 <= main_pages <= PAGE_LIMIT:
        raise ValueError(f'Expected a separate references page and 1–{PAGE_LIMIT} main pages; found {main_pages}.')
    actual = ''.join(rendered)
    if expected != actual:
        position = next((i for i, pair in enumerate(zip(expected, actual)) if pair[0] != pair[1]),
                        min(len(expected), len(actual)))
        excerpt = slice(max(position - 35, 0), position + 80)
        raise ValueError(f'PDF text differs from Markdown at character {position}:\n'
                         f'Expected: {expected[excerpt]!r}\nActual:   {actual[excerpt]!r}')
    back_pages = len(rendered) - main_pages
    print(f'{main_pages} main pages, {back_pages} reference/appendix pages, {len(rendered)} total.')
    print(f'Markdown and PDF text match. All text fits the margins. Minimum text size: {min(sizes):.1f} pt.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--columns', type=int, choices=(1, 2), default=2)
    parser.add_argument('--browser', help='Path to an installed Chromium or Edge executable')
    parser.add_argument('--check', action='store_true', help='Verify an existing PDF without rerendering')
    options = parser.parse_args()
    source, out = options.source.resolve(), options.out.resolve()
    html, visible = make_html(source, options.columns)
    if options.check:
        verify_pdf(out, visible)
        return
    if out.exists():
        raise FileExistsError(f'Choose a new output path: {out}')
    browser = chromium_path(options.browser)
    with TemporaryDirectory(prefix='dase7506-paper-') as temporary:
        work = Path(temporary)
        html_path, pdf = work / 'paper.html', work / 'paper.pdf'
        html_path.write_text(html, encoding='utf-8')
        process = subprocess.run(
            [browser, '--headless', '--no-sandbox', '--disable-gpu', '--disable-software-rasterizer',
             '--disable-extensions', '--no-first-run', '--disable-background-networking',
             '--no-pdf-header-footer', '--allow-file-access-from-files', f'--user-data-dir={work / "profile"}',
             f'--print-to-pdf={pdf}', html_path.as_uri()],
            capture_output=True, encoding='utf-8', errors='replace', timeout=90, check=False,
        )
        if process.returncode or not pdf.is_file():
            raise RuntimeError(f'Chromium could not produce a PDF.\n{process.stderr[-3000:]}')
        verify_pdf(pdf, visible)
        with out.open('xb') as deliverable, pdf.open('rb') as checked_pdf:
            shutil.copyfileobj(checked_pdf, deliverable)


if __name__ == '__main__':
    main()
