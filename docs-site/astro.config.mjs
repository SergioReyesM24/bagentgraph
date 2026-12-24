import { defineConfig } from 'astro/config';
import { unified } from '@astrojs/markdown-remark';
import lightTheme from '@shikijs/themes/github-light-default';
import darkTheme from '@shikijs/themes/github-dark-default';

export default defineConfig({
  base: process.env.DOCS_BASE || '/',
  trailingSlash: 'always',
  markdown: {
    shikiConfig: {
      themes: { light: highlightCalls(lightTheme), dark: highlightCalls(darkTheme) },
      defaultColor: false,
    },
    processor: unified({ rehypePlugins: [relativeDocLinks] }),
  },
});

function highlightCalls(theme) {
  return {
    ...theme,
    tokenColors: theme.tokenColors.map((rule) => {
      const scopes = [rule.scope].flat();
      if (!scopes.includes('entity.name.function')) return rule;
      return { ...rule, scope: [...scopes, 'meta.function-call.generic'] };
    }),
  };
}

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
