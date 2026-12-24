import assert from 'node:assert/strict';
import { readdir, readFile } from 'node:fs/promises';
import test from 'node:test';

const dist = new URL('../dist/', import.meta.url);
const origin = 'https://docs.example.test';
const base = (process.env.DOCS_BASE || '/').replace(/\/$/, '');
const read = (path) => readFile(new URL(path, dist), 'utf8');
const index = JSON.parse(await read('search.json'));

test('every source document is published and searchable in its locale', async () => {
  for (const language of ['en', 'es']) {
    const source = new URL(`../src/content/docs/${language}/`, import.meta.url);
    const slugs = (await readdir(source)).filter((name) => name.endsWith('.md')).map((name) => name.slice(0, -3));
    const pages = index.filter((entry) => entry.language === language);
    assert.deepEqual(pages.map(({ href }) => href).sort(), slugs.map((slug) => `${base}/${language}/${slug}/`).sort());
    for (const page of pages) {
      assert.ok(page.title && page.description && page.body, page.href);
      assert.equal(typeof page.headings, 'string', page.href);
    }
  }
  assert.match(await read('index.html'), new RegExp(`${base}/en/intro/`));
});

test('navigation, translations, article links, and Markdown downloads resolve', async () => {
  const pages = new Map(await Promise.all(index.map(async ({ href, language }) => {
    const path = href.slice(base.length + 1);
    const html = await read(`${path}index.html`);
    return [href, { html, path, language }];
  })));
  for (const [href, { html, path, language }] of pages) {
    assert.ok(html.includes(`<html lang="${language}"`), href);
    assert.equal([...html.matchAll(/<h1(?:>|\s)/g)].length, 1, href);
    assert.equal([...html.matchAll(/aria-current="page"/g)].length, 1, href);
    const translation = href.replace(`${base}/${language}/`, `${base}/${language === 'en' ? 'es' : 'en'}/`);
    assert.ok(html.includes(`href="${translation}" hreflang=`), href);
    const markdown = `${path.slice(0, -1)}.md`;
    assert.ok(html.includes(`<link rel="alternate" type="text/markdown" href="${base}/${markdown}"`), href);
    assert.match(await read(markdown), /^# [^\n]+\n/);
    const footer = html.match(/<footer[^>]*>([\s\S]*?)<\/footer>/)?.[1];
    assert.ok(footer, href);
    assert.match(footer, /class="pagination"/, href);
    assert.doesNotMatch(footer, /href="[^"]*(?:\/edit\/|\.md")/, href);

    for (const [, target] of html.matchAll(/<a\b[^>]*\bhref="([^"]+)"/g)) {
      const url = new URL(target, origin + href);
      if (url.origin !== origin || url.pathname.endsWith('.md')) continue;
      const destination = pages.get(url.pathname);
      assert.ok(destination, `${href} links to missing page ${target}`);
      if (url.hash) {
        assert.ok(destination.html.includes(`id="${decodeURIComponent(url.hash.slice(1))}"`), `${href} links to missing anchor ${target}`);
      }
    }
  }
});

test('Python and shell snippets include distinct syntax colors in both themes', async () => {
  const page = await read('en/quickstart/index.html');
  for (const language of ['python', 'sh']) {
    const snippet = page.match(new RegExp(`<pre\\b[^>]*data-language="${language}"[^>]*>([\\s\\S]*?)</pre>`))?.[1];
    assert.ok(snippet, `Missing ${language} snippet`);
    for (const theme of ['light', 'dark']) {
      const tokens = new Set([...snippet.matchAll(new RegExp(`--shiki-${theme}:(#[\\da-f]{6})`, 'gi'))].map((match) => match[1]));
      assert.ok(tokens.size >= 3, `${language} snippet has insufficient syntax colors in ${theme} mode`);
    }
  }
});

test('Python call sites use the function color without recoloring callback references', async () => {
  const graphs = await read('en/graphs/index.html');
  const quickstart = await read('en/quickstart/index.html');
  const tokenStyle = (html, token) =>
    [...html.matchAll(/<span style="([^"]+)">([^<]*)<\/span>/g)]
      .find(([, , content]) => content.trim() === token)?.[1];
  const functionStyle = tokenStyle(graphs, 'location');
  assert.match(functionStyle, /--shiki-light:#[\da-f]{6};--shiki-dark:#[\da-f]{6}/i);
  for (const name of ['NodeResult', 'Graph', 'Node', 'Transition']) {
    assert.equal(tokenStyle(graphs, name), functionStyle, name);
  }
  assert.equal(tokenStyle(quickstart, 'provide_data'), functionStyle);
  const callback = tokenStyle(graphs, ', location,');
  assert.ok(callback);
  assert.notEqual(callback, functionStyle);
});
