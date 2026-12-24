# Business Agent Graph documentation

This Astro project builds the English and Spanish documentation into a static site. It requires Node.js 22.19 or later.

```sh
npm ci
npm run dev
```

Open the URL printed by Astro. Run `npm run check` to check types, `npm test` to build the site and check its routes, or `npm run preview` to serve the built site locally.

## Edit or add a page

Page content lives under [src/content/docs](src/content/docs). Each page has a Markdown file in both `en/` and `es/`. Keep their filename, `group`, and `order` aligned so the language switcher opens the equivalent page. Frontmatter controls the page heading, description, and sidebar label.

```yaml
---
title: Build a workflow
description: Run a graph and update its inputs.
group: guides
order: 50
shortTitle: Build a workflow
---
```

Use an H2 for each main section and H3 for subsections. The site generates the H1, navigation, table of contents, and search index from the content. Link to another page in the same language with `[Quickstart](./quickstart)`. The page source also builds to a downloadable Markdown file.

The introduction uses an optional `lead` list for the paragraphs above its diagram. The diagram and its two links live in [src/components/IntroOverview.astro](src/components/IntroOverview.astro).

Groups are defined in [src/lib/labels.ts](src/lib/labels.ts). The shared layout lives in [src/layouts/DocsLayout.astro](src/layouts/DocsLayout.astro) and the theme in [src/styles.css](src/styles.css).

## Publish a build

Run `npm run build` and serve `dist/` with a static host. Set `DOCS_BASE` before building if the host serves the site under a path such as `/bagentgraph/`.
