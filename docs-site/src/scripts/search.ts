interface SearchPage {
  language: string;
  href: string;
  title: string;
  description: string;
  headings: string;
  body: string;
}

function normalize(value: string) {
  return value.normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase();
}

function score(terms: string[], page: SearchPage) {
  const title = normalize(page.title);
  const summary = normalize(`${page.headings} ${page.description}`);
  const body = normalize(page.body);
  let match = 0;
  for (const term of terms) {
    if (title.includes(term)) match += 8;
    else if (summary.includes(term)) match += 4;
    else if (body.includes(term)) match += 1;
    else return 0;
  }
  return match;
}

export function initSearch() {
  const dialog = document.querySelector<HTMLDialogElement>('.search-dialog');
  const trigger = document.querySelector<HTMLButtonElement>('.search-trigger');
  const input = dialog?.querySelector<HTMLInputElement>('input');
  const results = dialog?.querySelector<HTMLUListElement>('.search-results');
  const feedback = dialog?.querySelector<HTMLElement>('.search-empty');
  if (!dialog || !trigger || !input || !results || !feedback) return;

  const source = dialog.dataset.index ?? '';
  let index: Promise<SearchPage[]> | undefined;
  let update = 0;
  const render = async () => {
    const version = ++update;
    const terms = normalize(input.value.trim()).split(/\s+/).filter(Boolean);
    results.replaceChildren();
    feedback.hidden = false;
    feedback.textContent = terms.length ? dialog.dataset.loading ?? '' : dialog.dataset.help ?? '';
    if (!terms.length) return;
    try {
      index ??= fetch(source).then(async (response) => {
        if (!response.ok) throw new Error('Search index unavailable');
        const pages: SearchPage[] = await response.json();
        return pages.filter(({ language }) => language === document.documentElement.lang);
      });
      const pages = await index;
      if (version !== update) return;
      const matches = pages.map((page) => ({ page, score: score(terms, page) }))
        .filter((match) => match.score > 0)
        .sort((a, b) => b.score - a.score)
        .slice(0, 8);
      for (const { page } of matches) {
        const item = document.createElement('li');
        const link = document.createElement('a');
        const title = document.createElement('strong');
        const description = document.createElement('span');
        link.className = 'search-result';
        link.href = page.href;
        title.textContent = page.title;
        description.textContent = page.description;
        link.append(title, description);
        item.append(link);
        results.append(item);
      }
      feedback.hidden = matches.length > 0;
      feedback.textContent = matches.length ? '' : dialog.dataset.empty ?? '';
    } catch {
      index = undefined;
      if (version === update) feedback.textContent = dialog.dataset.error ?? '';
    }
  };

  const open = () => {
    if (!dialog.open) {
      dialog.showModal();
      if (input.value) void render();
    }
    input.focus();
  };
  trigger.addEventListener('click', open);
  dialog.querySelector('.search-close')?.addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });
  input.addEventListener('input', render);
  dialog.querySelector('form')?.addEventListener('submit', (event) => {
    event.preventDefault();
    results.querySelector<HTMLAnchorElement>('a')?.click();
  });
  dialog.addEventListener('keydown', (event) => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    const links = Array.from(results.querySelectorAll('a'));
    if (!links.length) return;
    const selected = links.findIndex((link) => link === document.activeElement);
    if (document.activeElement !== input && selected === -1) return;
    event.preventDefault();
    const next = event.key === 'ArrowDown' ? selected + 1 : selected - 1;
    if (next === -1 || next === links.length) input.focus();
    else (links[next] ?? links.at(-1))?.focus();
  });
  const mac = /Mac|iPhone|iPad/.test(navigator.userAgent);
  const shortcut = trigger.querySelector('kbd');
  if (mac && shortcut) shortcut.textContent = '⌘ K';
  document.addEventListener('keydown', (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      open();
    }
  });
}
