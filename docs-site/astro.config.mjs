import { defineConfig } from 'astro/config';
import { unified } from '@astrojs/markdown-remark';

export default defineConfig({
  base: process.env.DOCS_BASE || '/',
  trailingSlash: 'always',
  markdown: {
    shikiConfig: {
      themes: { light: 'github-light-default', dark: 'github-dark-default' },
      defaultColor: false,
    },
    processor: unified({ rehypePlugins: [relativeDocLinks] }),
  },
});

function relativeDocLinks() {
  return function transform(node) {
    const href = node.properties?.href;
    if (node.tagName === 'a' && typeof href === 'string') {
      const match = /^\.\/([a-z0-9-]+)(?:\.md)?(#[^\s]+)?$/.exec(href);
      if (match) node.properties.href = `../${match[1]}/${match[2] ?? ''}`;
    }
    node.children?.forEach(transform);
  };
}
