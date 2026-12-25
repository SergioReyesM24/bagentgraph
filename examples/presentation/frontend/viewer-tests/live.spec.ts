import { expect, test } from "@playwright/test";
import { mkdir } from "node:fs/promises";
import { join } from "node:path";

type Pod = { name: string; uid: string };
type Evidence = {
  origin: Pod; survivor: Pod; replacement: Pod; raceWinner: Pod;
  executionA: string; executionB: string; confirmedRevision: number; unchangedB: number;
  viewerChecks: { viewerPod: Pod };
};
type Activity = {
  type: "attempt" | "committed"; name: string; actor: string; outcome: string;
  revision: number | null; confirmedRevision: number | null;
  expectedRevision: number | null; actualRevision: number | null;
};

function required(name: string) {
  const value = process.env[name];
  if (!value) throw new Error(`Missing ${name}. Run this test through the isolated viewer lab.`);
  return value;
}

test("Chromium inspects real executions after a pod replacement", async ({ page, request }) => {
  const evidence = JSON.parse(required("BAGENTGRAPH_LIVE_EVIDENCE")) as Evidence;
  const api = new URL(required("BAGENTGRAPH_VIEWER_API_URL"));
  const token = required("BAGENTGRAPH_VIEWER_TOKEN");
  const stranger = required("BAGENTGRAPH_LIVE_STRANGER_TOKEN");
  if (api.protocol !== "http:" || api.hostname !== "127.0.0.1" || api.pathname !== "/") {
    throw new Error("The live API must be a loopback HTTP origin.");
  }
  expect(new Set([evidence.origin.uid, evidence.survivor.uid, evidence.replacement.uid]).size).toBe(3);
  expect(evidence.viewerChecks.viewerPod).toEqual(evidence.survivor);

  const screenshots = process.env.BAGENTGRAPH_SCREENSHOTS_DIR;
  if (screenshots) await mkdir(screenshots, { recursive: true });
  const capture = async (name: string) => {
    if (screenshots) await page.screenshot({ path: join(screenshots, `${name}.png`), fullPage: true });
  };

  const responses: Promise<void>[] = [];
  const seen = new Set<string>();
  page.on("response", response => {
    const url = new URL(response.url());
    if (!url.pathname.startsWith("/api/viewer/") || response.status() !== 200) return;
    responses.push((async () => {
      expect(response.request().headers()["authorization"]).toBeUndefined();
      expect(response.fromServiceWorker()).toBe(false);
      const body = await response.json() as { pod?: Pod };
      expect(body.pod).toEqual(evidence.survivor);
      if (JSON.stringify(body).includes(token) || JSON.stringify(body).includes(stranger)) {
        throw new Error("A viewer response exposed a lab credential.");
      }
      seen.add(url.pathname);
    })());
  });

  const read = async (path: string) => {
    const response = await page.request.get(`/api/viewer/executions${path}`);
    expect(response.status()).toBe(200);
    const body = await response.json();
    expect(body.pod).toEqual(evidence.survivor);
    return body;
  };

  await page.goto("/viewer.html");
  await expect(page.getByRole("heading", { name: "Ejecuciones" })).toBeVisible();
  const aLink = page.getByRole("link", { name: `Ver detalle de ${evidence.executionA}` });
  const bLink = page.getByRole("link", { name: `Ver detalle de ${evidence.executionB}` });
  await expect(aLink).toBeVisible();
  await expect(bLink).toBeVisible();
  await expect(page.getByRole("row").filter({ has: aLink })).toContainText("Completada");
  await expect(page.getByRole("row").filter({ has: bLink })).toContainText("Completada");
  await capture("01-listado");

  await aLink.click();
  await expect(page).toHaveURL(new RegExp(`execution=${evidence.executionA}(?:&|$)`));
  await expect(page.getByRole("region", { name: "Grafo de ejecución" })).toBeInViewport();
  await expect(aLink).toBeHidden();
  await expect(bLink).toBeHidden();
  await page.getByRole("navigation", { name: "Secciones de ejecución" }).getByRole("link", { name: "Actividad" }).click();
  await expect(page.getByRole("region", { name: "Cronología" })).toBeVisible();
  const detail = await read(`/${evidence.executionA}`) as {
    revision: number; fields: { ref: { key: string }; value: unknown }[];
  };
  expect(detail.revision).toBe(evidence.confirmedRevision);
  const values = Object.fromEntries(detail.fields.map(({ ref, value }) => [ref.key, value]));
  const winningAmount = evidence.raceWinner.uid === evidence.survivor.uid ? 130 : 140;
  expect(values).toEqual({ amount: winningAmount, premium: winningAmount * 2 });

  const activity = await read(`/${evidence.executionA}/activity?limit=100`) as {
    items: Activity[]; traceState: string;
  };
  expect(activity.traceState).toBe("available");
  const conflict = activity.items.find(row => row.type === "attempt" && row.outcome === "conflict");
  expect(conflict).toMatchObject({ revision: null, confirmedRevision: null, expectedRevision: 2, actualRevision: 3 });
  expect(activity.items.filter(row => row.type === "committed" && row.name === "field_updated" && row.revision === 3)).toHaveLength(1);
  expect(activity.items).toContainEqual(expect.objectContaining({
    type: "attempt", actor: "customer", confirmedRevision: evidence.confirmedRevision,
  }));

  for (let pageNumber = 0; pageNumber < 5; pageNumber++) {
    if (await page.getByText("Conflicto", { exact: true }).count()) break;
    const more = page.getByRole("button", { name: "Cargar más" });
    await expect(more).toBeVisible();
    await more.click();
  }
  await expect(page.getByText("Conflicto", { exact: true })).toBeVisible();
  await capture("02-actividad");
  await page.getByRole("button", { name: "Intentos" }).click();
  const chronology = page.getByRole("region", { name: "Cronología" });
  const conflictRow = chronology.getByRole("listitem").filter({ hasText: "Conflicto" });
  await expect(conflictRow).toContainText("r2 → r3");
  await expect(conflictRow.getByRole("button")).toHaveCount(1);
  const human = chronology.getByRole("listitem").filter({ hasText: "customer" }).filter({ hasText: "Confirmado" });
  await expect(human).toBeVisible();
  await human.getByRole("button", { name: "Inspeccionar intento: Ejecutar acción" }).click();
  await page.getByRole("button", { name: "Ver cambios guardados en r4" }).click();
  await expect(page.getByRole("button", { name: "Cambios guardados" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText(/Se resaltan los eventos asociados/)).toBeVisible();

  await page.getByRole("navigation", { name: "Secciones de ejecución" }).locator('a[href="#graph"]').click();
  await expect(page.getByRole("region", { name: "Grafo de ejecución" })).toBeInViewport();
  await expect(page.getByRole("list", { name: "Nodos y estados" })).toContainText("confirmation");
  await capture("03-grafo");
  await page.getByRole("navigation", { name: "Secciones de ejecución" }).locator('a[href="#data"]').click();
  await expect(page.getByRole("row").filter({ hasText: "amount" })).toContainText(String(winningAmount));
  await expect(page.getByRole("row").filter({ hasText: "premium" })).toContainText(String(winningAmount * 2));
  await expect(page.getByText("confirmed_by", { exact: true })).toHaveCount(0);
  await capture("04-datos");

  await page.getByRole("button", { name: /Volver/ }).click();
  await bLink.click();
  const b = await read(`/${evidence.executionB}`) as { revision: number; fields: { ref: { key: string }; value: unknown }[] };
  expect(b.revision).toBe(evidence.unchangedB);
  expect(Object.fromEntries(b.fields.map(({ ref, value }) => [ref.key, value]))).toEqual({ amount: 80, priority: "normal" });
  await page.getByRole("navigation", { name: "Secciones de ejecución" }).locator('a[href="#data"]').click();
  await expect(page.getByRole("row").filter({ hasText: "priority" })).toContainText("normal");

  let foreign;
  try {
    foreign = await request.get(new URL(`/api/viewer/executions/${evidence.executionA}`, api).toString(), {
      headers: { Authorization: `Bearer ${stranger}` },
    });
  } catch {
    throw new Error("The foreign-owner check could not reach the live API.");
  }
  expect(foreign.status()).toBe(404);
  await Promise.all(responses);
  expect(seen).toContain("/api/viewer/executions");
  expect(seen).toContain(`/api/viewer/executions/${evidence.executionA}`);
  expect(seen).toContain(`/api/viewer/executions/${evidence.executionA}/activity`);
  expect(seen).toContain(`/api/viewer/executions/${evidence.executionB}`);
});
