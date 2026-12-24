import { getCollection, type CollectionEntry } from 'astro:content';
import { groups, locales, type Locale } from './labels';

export const repository = 'https://github.com/SergioReyesM24/bagentgraph';
export const brand = 'Business Agent Graph';

export function sitePath(path: string) {
  return `${import.meta.env.BASE_URL.replace(/\/$/, '')}/${path}`;
}

export function docPath(language: Locale, slug: string) {
  return sitePath(`${language}/${slug}/`);
}

export function markdownPath(language: Locale, slug: string) {
  return sitePath(`${language}/${slug}.md`);
}

export type Doc = {
  entry: CollectionEntry<'docs'>;
  language: Locale;
  slug: string;
};

export async function getDocs(): Promise<Doc[]> {
  const docs = (await getCollection('docs')).map((entry) => {
    const [language, slug, ...rest] = entry.id.split('/');
    if (!isLocale(language) || !slug || !/^[a-z0-9-]+$/.test(slug) || rest.length) {
      throw new Error(`Invalid documentation path: ${entry.id}`);
    }
    return { entry, language, slug };
  });

  const translations = new Map(docs.map(({ entry, language, slug }) => [`${language}/${slug}`, entry.data]));
  for (const language of locales) {
    if (!translations.has(`${language}/intro`)) throw new Error(`Missing ${language} introduction`);
  }
  for (const { entry, language, slug } of docs) {
    for (const other of locales) {
      const translated = translations.get(`${other}/${slug}`);
      if (!translated || translated.group !== entry.data.group || translated.order !== entry.data.order) {
        throw new Error(`Missing or mismatched ${other} translation of ${language}/${slug}`);
      }
    }
  }

  return docs.sort((a, b) =>
    groups.indexOf(a.entry.data.group) - groups.indexOf(b.entry.data.group) ||
    a.entry.data.order - b.entry.data.order ||
    a.slug.localeCompare(b.slug),
  );
}

function isLocale(language: string): language is Locale {
  return locales.some((locale) => locale === language);
}
