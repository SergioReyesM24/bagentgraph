const themeKey = 'bagentgraph-docs-theme';
const codeLanguages: Record<string, string> = { python: 'Python', sh: 'Shell' };

export function initDocs() {
  const root = document.documentElement;
  const theme = document.querySelector<HTMLButtonElement>('.theme-toggle');
  theme?.setAttribute('aria-pressed', String(root.dataset.theme === 'dark'));
  theme?.addEventListener('click', () => {
    const next = root.dataset.theme === 'dark' ? 'light' : 'dark';
    root.dataset.theme = next;
    theme?.setAttribute('aria-pressed', String(next === 'dark'));
    try {
      localStorage.setItem(themeKey, next);
    } catch {}
  });

  const sidebar = document.querySelector<HTMLElement>('.sidebar');
  const menu = document.querySelector<HTMLButtonElement>('.menu-toggle');
  const setMenu = (open: boolean) => {
    document.body.classList.toggle('menu-open', open);
    menu?.setAttribute('aria-expanded', String(open));
  };
  menu?.addEventListener('click', () => {
    const open = !document.body.classList.contains('menu-open');
    setMenu(open);
    if (open) sidebar?.querySelector<HTMLAnchorElement>('[aria-current="page"]')?.focus();
  });
  document.addEventListener('keydown', ({ key }) => {
    if (key === 'Escape' && document.body.classList.contains('menu-open') && !document.querySelector('dialog[open]')) {
      setMenu(false);
      menu?.focus();
    }
  });
  sidebar?.addEventListener('click', (event) => {
    if (event.target instanceof Element && event.target.closest('a')) setMenu(false);
  });
  document.addEventListener('click', ({ target }) => {
    if (target instanceof Element && !target.closest('.site-header, .sidebar, dialog')) setMenu(false);
  });
  window.matchMedia('(min-width: 1024px)').addEventListener('change', ({ matches }) => {
    if (matches) setMenu(false);
  });

  const toc = Array.from(document.querySelectorAll<HTMLAnchorElement>('.toc-link')).map((link) => ({
    link,
    heading: document.getElementById(decodeURIComponent(link.hash.slice(1))),
  }));
  if (toc.length) {
    const updateOutline = () => {
      const active = toc.findLast(({ heading }) => heading && heading.getBoundingClientRect().top <= 150);
      toc.forEach(({ link }) => {
        if (link === active?.link) link.setAttribute('aria-current', 'location');
        else link.removeAttribute('aria-current');
      });
    };
    window.addEventListener('scroll', updateOutline, { passive: true });
    updateOutline();
  }

  const { copy = 'Copy code' } = document.body.dataset;
  const pageCopy = document.querySelector<HTMLButtonElement>('.copy-page');
  if (pageCopy) {
    bindCopy(pageCopy, pageCopy.textContent?.trim() ?? '', async () => {
      const response = await fetch(pageCopy.dataset.markdown ?? '');
      if (!response.ok) throw new Error('Markdown unavailable');
      return response.text();
    });
  }

  const template = document.querySelector<HTMLTemplateElement>('#copy-button');
  for (const code of document.querySelectorAll<HTMLElement>('.article-body pre > code')) {
    const button = template?.content.querySelector('button')?.cloneNode(true);
    const pre = code.parentElement;
    if (!(button instanceof HTMLButtonElement) || !pre) continue;
    bindCopy(button, copy, () => code.textContent?.trimEnd() ?? '');
    const frame = document.createElement('div');
    frame.className = 'code-frame';
    const toolbar = document.createElement('div');
    toolbar.className = 'code-toolbar';
    const language = pre.dataset.language;
    if (language) {
      const label = document.createElement('span');
      label.textContent = codeLanguages[language] ?? language;
      toolbar.append(label);
    }
    toolbar.append(button);
    pre.before(frame);
    frame.append(toolbar, pre);
  }
}

function bindCopy(button: HTMLButtonElement, label: string, text: () => string | Promise<string>) {
  const { copied = 'Copied', copyError = 'Could not copy' } = document.body.dataset;
  const visibleLabel = button.querySelector('span');
  const setLabel = (value: string) => {
    button.title = value;
    button.setAttribute('aria-label', value);
    if (visibleLabel) visibleLabel.textContent = value;
  };
  setLabel(label);
  let reset: number | undefined;
  button.addEventListener('click', async () => {
    window.clearTimeout(reset);
    let message = copied;
    try {
      if (!navigator.clipboard) throw new Error('Clipboard unavailable');
      const value = text();
      if (typeof value === 'string') {
        await navigator.clipboard.writeText(value);
      } else if (typeof ClipboardItem === 'function') {
        const content = value.then((markdown) => new Blob([markdown], { type: 'text/plain' }));
        await navigator.clipboard.write([new ClipboardItem({ 'text/plain': content })]);
      } else {
        await navigator.clipboard.writeText(await value);
      }
    } catch {
      message = copyError;
    }
    setLabel(message);
    button.dataset.feedback = message;
    reset = window.setTimeout(() => {
      setLabel(label);
      delete button.dataset.feedback;
    }, 1600);
  });
}
