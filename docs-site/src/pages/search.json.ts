import type { APIRoute } from 'astro';
import { render } from 'astro:content';
import { docPath, getDocs } from '../lib/docs';

export const GET: APIRoute = async () => {
  const index = await Promise.all((await getDocs()).map(async ({ entry, language, slug }) => {
    const { headings } = await render(entry);
    return {
      language,
      href: docPath(language, slug),
      title: entry.data.title,
      description: entry.data.description,
      headings: headings.map(({ text }) => text).join(' '),
      body: [...(entry.data.lead ?? []), entry.body ?? ''].join('\n'),
    };
  }));
  return Response.json(index);
};
