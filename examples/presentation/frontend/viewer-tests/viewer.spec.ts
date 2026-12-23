import { expect, test } from "@playwright/test";
import type { Page, Route } from "@playwright/test";

const executions = [
  { id: "exec-amber", graph: "purchase", version: "2", status: "WAITING", revision: 4, lastActivity: "2026-12-16T10:15:00Z" },
  { id: "exec-blue", graph: "purchase", version: "2", status: "COMPLETED", revision: 2, lastActivity: "2026-12-15T10:15:00Z" },
];
const ref = { key: "amount", entity: "order", scope: "purchase" };
const detail = {
  ...executions[0], currentNode: "review", waitingFor: "DATA",
  diagram: {
    nodes: [
      { id: "start", diagramId: "start-id", initial: true, state: "COMPLETED" },
      { id: "review", diagramId: "review-id", state: "CURRENT" },
    ],
    transitions: [{ source: "start-id", target: "review-id", conditional: false }],
  },
  fields: [{ ref, value: 42 }, { ref: { ...ref, key: "note" }, value: null }],
};
const attempt = {
  id: "attempt:1", type: "attempt", timestamp: "2026-12-16T10:15:00Z", actor: "agent",
  name: "provide_data", outcome: "conflict", revision: null, operationId: "op-1",
  confirmedRevision: null, expectedRevision: 3, actualRevision: 4, fields: [ref],
};
const committed = {
  id: "event:4:0", type: "committed", timestamp: "2026-12-16T10:14:00Z", actor: "human",
  name: "field_provided", outcome: "committed", revision: 4, operationId: "op-2",
  confirmedRevision: 4, expectedRevision: null, actualRevision: null, fields: [ref],
};

async function mockViewer(page: Page, options: { unavailable?: boolean; linked?: boolean } = {}) {
  const requests: URL[] = [];
  await page.route("**/api/viewer/**", async (route: Route) => {
    const url = new URL(route.request().url());
    requests.push(url);
    let body: object;
    if (url.pathname === "/api/viewer/executions") {
      const status = url.searchParams.get("status");
      body = { items: executions.filter(item => !status || item.status === status), nextCursor: null };
    } else if (url.pathname.endsWith("/activity")) {
      const type = url.searchParams.get("type");
      const cursor = url.searchParams.get("cursor");
      const currentAttempt = options.linked ? { ...attempt, outcome: "committed", confirmedRevision: 4, operationId: "op-2" } : attempt;
      const items = options.unavailable ? [committed] : type === "committed" ? [committed] :
        type === "attempts" ? [currentAttempt] : cursor ? [committed] : [currentAttempt];
      body = { items, nextCursor: !options.unavailable && type === "all" && !cursor ? "next" : null,
        revision: 4, traceState: options.unavailable ? "unavailable" : "available", refreshRequired: false };
    } else {
      body = detail;
    }
    await route.fulfill({ json: body });
  });
  return requests;
}

test("listado abre el detalle y conserva los filtros al volver", async ({ page }) => {
  await mockViewer(page);
  await page.goto("/viewer.html");
  await expect(page.getByRole("heading", { name: "Ejecuciones" })).toBeVisible();
  await page.getByLabel("Estado").selectOption("WAITING");
  await page.getByRole("button", { name: "Aplicar filtros" }).click();
  await expect(page.getByRole("link", { name: "exec-amber" })).toBeVisible();
  await expect(page.getByRole("link", { name: "exec-blue" })).toHaveCount(0);
  await page.getByRole("link", { name: "exec-amber" }).click();
  await expect(page.getByRole("tab", { name: "Actividad" })).toHaveAttribute("aria-selected", "true");
  await expect(page).toHaveURL(/execution=exec-amber/);
  await page.getByRole("button", { name: "Volver a ejecuciones" }).click();
  await expect(page.getByLabel("Estado")).toHaveValue("WAITING");
  await expect(page.getByRole("link", { name: "exec-amber" })).toBeVisible();
});

test("actividad pagina solo al pedirlo y reinicia al cambiar el filtro", async ({ page }) => {
  const requests = await mockViewer(page);
  await page.goto("/viewer.html?execution=exec-amber");
  await expect(page.getByText("Conflicto", { exact: true })).toBeVisible();
  expect(requests.filter(url => url.searchParams.has("cursor"))).toHaveLength(0);
  await page.getByRole("button", { name: "Cargar más" }).click();
  await expect(page.getByText("Campo aportado")).toBeVisible();
  await page.getByRole("button", { name: "Cambios guardados" }).click();
  await expect(page.getByText("Campo aportado")).toBeVisible();
  expect(requests.filter(url => url.searchParams.get("type") === "committed" && url.searchParams.has("cursor"))).toHaveLength(0);
  await page.getByRole("button", { name: "Intentos" }).click();
  await expect(page.getByText("Conflicto", { exact: true })).toBeVisible();
});

test("grafo y datos responden al teclado en pantalla estrecha", async ({ page }) => {
  await mockViewer(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/viewer.html?execution=exec-amber");
  const activity = page.getByRole("tab", { name: "Actividad" });
  await activity.focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("tab", { name: "Grafo" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("list", { name: "Nodos y estados" })).toContainText("review");
  await page.keyboard.press("End");
  await expect(page.getByRole("tab", { name: "Datos" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByText("42", { exact: true })).toBeVisible();
  await expect(page.getByText("null", { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test("historial confirmado disponible cuando fallan las trazas", async ({ page }) => {
  await mockViewer(page, { unavailable: true });
  await page.goto("/viewer.html?execution=exec-amber");
  await expect(page.getByText("Las trazas no están disponibles.", { exact: false })).toBeVisible();
  await expect(page.getByText("Campo aportado")).toBeVisible();
});

test("una confirmación lleva a los cambios guardados de su revisión", async ({ page }) => {
  const requests = await mockViewer(page, { linked: true });
  await page.goto("/viewer.html?execution=exec-amber");
  await page.getByRole("button", { name: /r4/ }).click();
  await expect(page.getByRole("button", { name: "Cambios guardados" })).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText("Campo aportado")).toBeVisible();
  await expect(page.locator(".linked-event")).toHaveCount(1);
  expect(requests.some(url => url.searchParams.get("type") === "committed" && url.searchParams.get("revision") === "4")).toBe(true);
});
