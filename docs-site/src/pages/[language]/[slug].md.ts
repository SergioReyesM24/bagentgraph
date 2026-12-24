import type { APIRoute, GetStaticPaths } from 'astro';
import { getDocs, type Doc } from '../../lib/docs';

export const getStaticPaths = (async () => (await getDocs()).map(({ entry, language, slug }) => ({
  params: { language, slug },
  props: { entry },
}))) satisfies GetStaticPaths;

export const GET: APIRoute<{ entry: Doc['entry'] }> = ({ props: { entry } }) => {
  const body = [`# ${entry.data.title}`, ...(entry.data.lead ?? []), entry.body?.trim()].filter(Boolean);
  return new Response(`${body.join('\n\n')}\n`, {
    headers: { 'Content-Type': 'text/markdown; charset=utf-8' },
  });
};
