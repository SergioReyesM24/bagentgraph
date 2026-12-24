import { defineCollection } from 'astro:content';
import { glob } from 'astro/loaders';
import { z } from 'astro/zod';
import { groups } from './lib/labels';

const docs = defineCollection({
  loader: glob({ pattern: '**/*.md', base: './src/content/docs' }),
  schema: z.object({
    title: z.string().min(1),
    description: z.string().min(1),
    group: z.enum(groups),
    order: z.number().int().nonnegative(),
    shortTitle: z.string().min(1).optional(),
    lead: z.array(z.string().min(1)).optional(),
  }),
});

export const collections = { docs };
