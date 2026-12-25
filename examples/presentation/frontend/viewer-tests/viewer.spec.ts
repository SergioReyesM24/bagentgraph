import { expect, test } from "@playwright/test";
import type { Page, Route } from "@playwright/test";

const executions = [
  { id: "exec-amber", graph: "purchase", version: "2", status: "WAITING", revision: 4, lastActivity: "2026-12-16T10:15:00Z" },
  { id: "exec-blue", graph: "purchase", version: "2", status: "COMPLETED", revision: 2, lastActivity: "2026-12-15T10:15:00Z" },
];
const ref = { key: "amount", entity: "order", scope: "purchase" };
const detail = {
  ...executions[0], currentNode: "review", waitingFor: "DATA",
  topologyState: "available",
  diagram: {
    route: ["start", "review"],
    nodes: [
      { id: "start", diagramId: "start-id", initial: true, state: "COMPLETED" },
      { id: "review", diagramId: "review-id", state: "CURRENT" },
      { id: "manual_review", diagramId: "manual-id", state: "NOT_VISITED" },
    ],
    transitions: [
      { source: "start-id", target: "review-id", conditional: false },
      { source: "review-id", target: "manual-id", conditional: true },
      { source: "manual-id", target: "start-id", conditional: false },
    ],
  },
  fields: [{ ref, value: 42 }, { ref: { ...ref, key: "note" }, value: null }],
};
const blueDetail = {
  ...detail, ...executions[1], currentNode: "start", waitingFor: null,
  fields: [{ ref, value: 80 }],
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

async function mockViewer(page: Page, options: { unavailable?: boolean; linked?: boolean; missingTopology?: boolean } = {}) {
  const requests: URL[] = [];
  await page.route("**/api/viewer/**", async (route: Route) => {
    const url = new URL(route.request().url());
    requests.push(url);
    let body: object;
    if (url.pathname === "/api/viewer/executions") {
      const query = url.searchParams;
      const from = query.get("from");
      const to = query.get("to");
      body = {
        items: executions.filter(item =>
          (!query.get("graph") || item.graph === query.get("graph")) &&
          (!query.get("version") || item.version === query.get("version")) &&
          (!query.get("status") || item.status === query.get("status")) &&
          (!from || item.lastActivity >= from) && (!to || item.lastActivity <= to)),
        nextCursor: null,
      };
    } else if (url.pathname.endsWith("/activity")) {
      const type = url.searchParams.get("type");
      const cursor = url.searchParams.get("cursor");
      const currentAttempt = options.linked ? {
        ...attempt, outcome: "committed", confirmedRevision: 3, expectedRevision: null, actualRevision: null, operationId: "op-2",
      } : attempt;
      const savedEvent = options.linked ? { ...committed, id: "event:3:0", revision: 3, confirmedRevision: 3 } : committed;
      const items = options.unavailable ? [savedEvent] : type === "committed" ? [savedEvent] :
        type === "attempts" ? [currentAttempt] : cursor ? [savedEvent] : [currentAttempt];
      body = { items, nextCursor: !options.unavailable && type === "all" && !cursor ? "next" : null,
        revision: 4, traceState: options.unavailable ? "unavailable" : "available", refreshRequired: false };
    } else {
      const execution = url.pathname.endsWith("/exec-blue") ? blueDetail : detail;
      body = options.missingTopology
        ? { ...execution, topologyState: "unavailable", diagram: null, fields: [] }
        : execution;
    }
    await route.fulfill({ json: body });
  });
  return requests;
}

test("una ejecución sin topología conserva su registro de actividad", async ({ page }) => {
  await mockViewer(page, { missingTopology: true, unavailable: true });
  await page.goto("/viewer.html?execution=exec-amber");
  await expect(page.getByText("La topología de esta versión no está disponible.")).toBeVisible();
  await page.locator("summary", { hasText: "Registro de actividad" }).click();
  await expect(page.getByRole("heading", { name: "Actividad reciente" })).toBeVisible();
  await expect(page.getByText("Campo aportado")).toBeVisible();
});

test("el detalle ocupa su propia vista y al volver conserva los filtros del listado", async ({ page }) => {
  const requests = await mockViewer(page);
  await page.goto("/viewer.html");
  const listing = page.getByRole("region", { name: "Listado" });
  const filters = page.getByRole("form", { name: "Filtrar ejecuciones" });
  const filterToggle = page.locator("summary", { hasText: "Filtros" });
  await expect(page.getByRole("heading", { name: "Ejecuciones" })).toBeVisible();
  await expect(listing.getByRole("row")).toHaveCount(3);
  await expect(filters).toBeHidden();
  await filterToggle.press("Enter");
  await filters.getByLabel("Grafo").fill("purchase");
  await filters.getByLabel("Versión").fill("2");
  const pending = page.getByRole("button", { name: "Pendientes", exact: true });
  await pending.click();
  await filters.getByLabel("Desde (UTC)").fill("2026-12-16");
  await filters.getByLabel("Hasta (UTC)").fill("2026-12-16");
  await filters.getByRole("button", { name: "Aplicar filtros" }).click();
  await expect(filters).toBeHidden();
  await expect(filterToggle).toContainText("4");
  const amber = listing.getByRole("link", { name: "Ver detalle de exec-amber" });
  await expect(amber).toBeVisible();
  await expect(listing.getByRole("link", { name: "Ver detalle de exec-blue" })).toHaveCount(0);
  expect(requests.some(url => url.searchParams.get("graph") === "purchase" &&
    url.searchParams.get("version") === "2" && url.searchParams.get("status") === "WAITING" &&
    url.searchParams.get("from") === "2026-12-16T00:00:00Z" &&
    url.searchParams.get("to") === "2026-12-16T23:59:59.999999Z")).toBe(true);

  const status = listing.getByRole("row").filter({
    has: page.getByRole("link", { name: "Ver detalle de exec-amber" }),
  }).getByRole("cell", { name: "Pendiente" });
  const bounds = await status.boundingBox();
  expect(bounds).not.toBeNull();
  await page.mouse.click(bounds!.x + bounds!.width / 2, bounds!.y + bounds!.height / 2);
  const panel = page.locator("article.execution-panel");
  const graph = panel.getByRole("region", { name: "Grafo de ejecución" });
  const activity = panel.getByRole("heading", { name: "Actividad reciente" });
  const sections = page.getByRole("navigation", { name: "Secciones de ejecución" });
  await expect(graph).toBeInViewport();
  await expect(graph.locator('svg path[data-traversed="true"]')).toHaveCount(1);
  await expect(activity).toBeHidden();
  await expect(panel.getByRole("heading", { name: "Datos guardados" })).toBeHidden();
  await expect(panel.getByRole("heading", { name: "Detalle de ejecución", exact: true })).toBeFocused();
  await expect(page).toHaveURL(/execution=exec-amber/);
  await expect(filters).toBeHidden();
  await expect(listing).toBeHidden();
  await expect(panel.getByRole("list", { name: "Nodos y estados" })).toContainText("review");
  await sections.getByRole("link", { name: "Datos", exact: true }).click();
  await expect(panel.getByText("42", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: /Volver/ }).click();
  await expect(panel).toHaveCount(0);
  await expect(listing).toBeVisible();
  await expect(amber).toBeFocused();
  await expect(pending).toHaveAttribute("aria-pressed", "true");
  await filterToggle.click();
  await expect(filters.getByLabel("Grafo")).toHaveValue("purchase");

  await filters.getByRole("button", { name: "Limpiar" }).click();
  await filterToggle.click();
  const blue = listing.getByRole("link", { name: "Ver detalle de exec-blue" });
  await expect(blue).toBeVisible();
  await blue.click();
  await expect(page).toHaveURL(/execution=exec-blue/);
  await expect(graph).toBeInViewport();
  await sections.getByRole("link", { name: "Datos", exact: true }).click();
  await expect(panel.getByText("80", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: /Volver/ }).click();
  await expect(panel).toHaveCount(0);
  await expect(page).not.toHaveURL(/execution=/);
  await expect(listing).toBeVisible();
  await expect(listing.getByRole("link", { name: "Ver detalle de exec-blue" })).toBeFocused();
});

test("el enlace directo y el historial del navegador conservan la selección", async ({ page }) => {
  await mockViewer(page);
  await page.goto("/viewer.html?execution=exec-amber");
  const panel = page.locator("article.execution-panel");
  await expect(panel.getByRole("region", { name: "Grafo de ejecución" })).toBeInViewport();
  await expect(page.getByRole("heading", { name: "Ejecuciones", exact: true })).toBeHidden();
  await page.getByRole("button", { name: /Volver/ }).click();
  await expect(panel).toHaveCount(0);
  await expect(page).not.toHaveURL(/execution=/);

  await page.getByRole("link", { name: "Ver detalle de exec-blue" }).click();
  await expect(page).toHaveURL(/execution=exec-blue/);
  await page.goBack();
  await expect(page).not.toHaveURL(/execution=/);
  await expect(page.getByRole("link", { name: "Ver detalle de exec-blue" })).toBeVisible();
  await page.goForward();
  await expect(page).toHaveURL(/execution=exec-blue/);
  await expect(page.getByRole("link", { name: "Ver detalle de exec-blue" })).toBeHidden();
  await page.getByRole("button", { name: /Volver/ }).click();
  await expect(panel).toHaveCount(0);
});

test("un enlace directo a datos se resuelve al cargar la ejecución", async ({ page }) => {
  await mockViewer(page);
  await page.goto("/viewer.html?execution=exec-amber#data");
  await expect(page.getByRole("heading", { name: "Datos guardados" })).toBeInViewport();
  await expect(page.getByRole("link", { name: "Ver detalle de exec-amber" })).toBeHidden();
});

test("actualizar consulta la actividad de la revisión que acaba de cargar", async ({ page }) => {
  const requests = await mockViewer(page);
  let releaseDetail = () => {};
  const waitForDetail = new Promise<void>(resolve => { releaseDetail = resolve; });
  let refreshStarted = false;
  await page.route("**/api/viewer/executions/exec-amber", async route => {
    if (!refreshStarted) {
      await route.fallback();
      return;
    }
    await waitForDetail;
    await route.fulfill({ json: { ...detail, revision: 5 } });
  });

  await page.goto("/viewer.html?execution=exec-amber#activity");
  await expect(page.getByRole("region", { name: "Cronología" })).toBeVisible();
  const revisions = () => requests.filter(url => url.pathname.endsWith("/exec-amber/activity"))
    .map(url => url.searchParams.get("revision"));
  expect(revisions()).toEqual(["4"]);

  refreshStarted = true;
  try {
    await page.getByRole("button", { name: "Actualizar ejecución" }).click();
    await expect(page.getByText("Actualizando ejecución…")).toBeVisible();
    expect(revisions()).toEqual(["4"]);
  } finally {
    releaseDetail();
  }
  await expect.poll(revisions).toEqual(["4", "5"]);
});

test("seleccionar un nodo actualiza su inspector en escritorio y móvil", async ({ page }) => {
  await mockViewer(page);
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/viewer.html?execution=exec-amber");
    await page.getByRole("navigation", { name: "Secciones de ejecución" })
      .getByRole("link", { name: "Grafo", exact: true }).click();
    const graph = page.getByRole("region", { name: "Grafo de ejecución" });
    const inspector = page.getByRole("region", { name: "Inspección del nodo seleccionado" });
    const current = graph.getByRole("button", { name: "Inspeccionar nodo review", exact: true });
    await expect(current).toHaveAttribute("aria-pressed", "true");
    await expect(inspector.getByText("review", { exact: true })).toBeVisible();

    const manual = graph.getByRole("button", { name: "Inspeccionar nodo manual_review", exact: true });
    await manual.focus();
    await page.keyboard.press("Enter");
    await expect(manual).toHaveAttribute("aria-pressed", "true");
    await expect(current).toHaveAttribute("aria-pressed", "false");
    await expect(inspector.getByText("manual_review", { exact: true })).toBeVisible();
    await inspector.locator("summary", { hasText: "Transiciones del nodo" }).click();
    await expect(inspector.getByText("Condicional", { exact: true })).toBeVisible();
    await expect(inspector.getByText("start", { exact: true })).toBeVisible();

    if (width === 390) {
      await graph.getByRole("link", { name: "Ver detalle del nodo" }).click();
      await expect(inspector).toBeFocused();
      await expect(inspector).toBeInViewport();
    }
  }
});

test("actividad pagina solo al pedirlo y distingue el conflicto del cambio guardado", async ({ page }) => {
  const requests = await mockViewer(page);
  await page.goto("/viewer.html?execution=exec-amber#activity");
  const panel = page.locator("article.execution-panel");
  const chronology = panel.getByRole("region", { name: "Cronología" });
  const inspection = panel.getByRole("region", { name: "Detalle de actividad" });
  await expect(chronology.getByText("Conflicto", { exact: true })).toBeVisible();
  const conflict = chronology.getByRole("listitem").filter({ hasText: "Conflicto" });
  await expect(conflict).toContainText("r3 → r4");
  await expect(conflict.getByRole("button")).toHaveCount(1);
  const inspectConflict = conflict.getByRole("button", { name: /Inspeccionar intento/ });
  await expect(inspectConflict).toHaveAttribute("aria-pressed", "false");
  await inspectConflict.click();
  await expect(inspectConflict).toHaveAttribute("aria-pressed", "true");
  await expect(inspection.getByText("Revisión encontrada")).toBeVisible();
  await expect(conflict.getByText("Revisión encontrada")).toHaveCount(0);
  await expect(conflict.locator("time")).toHaveAttribute("datetime", attempt.timestamp);
  expect(requests.filter(url => url.searchParams.has("cursor"))).toHaveLength(0);
  await panel.getByRole("button", { name: "Cargar más" }).click();
  const event = chronology.getByRole("listitem").filter({ hasText: "Campo aportado" });
  await expect(event).toContainText("r4");
  await expect(event.locator("time")).toHaveAttribute("datetime", committed.timestamp);
  await expect(chronology.getByRole("listitem").nth(0)).toContainText("Conflicto");
  await expect(chronology.getByRole("listitem").nth(1)).toContainText("Campo aportado");
  await expect(inspectConflict).toHaveAttribute("aria-pressed", "true");
  await panel.getByRole("button", { name: "Cambios guardados" }).click();
  await expect(event).toBeVisible();
  await expect(conflict).toHaveCount(0);
  expect(requests.filter(url => url.searchParams.get("type") === "committed" && url.searchParams.has("cursor"))).toHaveLength(0);
  await panel.getByRole("button", { name: "Intentos" }).click();
  await expect(conflict).toBeVisible();
  await expect(event).toHaveCount(0);
  await conflict.getByRole("button", { name: /Inspeccionar intento/ }).click();
  await inspection.getByRole("button", { name: "Ver historial hasta r4" }).click();
  await expect(panel.getByText(/La revisión encontrada no identifica una operación asociada/)).toBeVisible();
  await expect(panel.locator('[data-linked="true"]')).toHaveCount(0);
  await expect(event).toBeVisible();
});

test("en móvil se leen las ramas y se navega a actividad y datos con teclado", async ({ page }) => {
  await mockViewer(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/viewer.html?execution=exec-amber");
  const panel = page.locator("article.execution-panel");
  const graph = panel.getByRole("region", { name: "Grafo de ejecución" });
  const sections = page.getByRole("navigation", { name: "Secciones de ejecución" });
  await sections.getByRole("link", { name: "Grafo", exact: true }).press("Enter");
  await expect(graph).toBeInViewport();
  const panelBounds = await panel.boundingBox();
  expect(panelBounds).not.toBeNull();
  expect(panelBounds!.x + panelBounds!.width).toBeLessThanOrEqual(390);
  const nodes = graph.getByRole("list", { name: "Nodos y estados" });
  await expect(nodes).toBeVisible();
  const branch = nodes.getByRole("list", { name: "Transiciones desde review" });
  await expect(branch).toContainText("manual_review");
  await expect(branch).toContainText(/condicional/i);
  await expect(nodes.getByRole("list", { name: "Transiciones desde manual_review" })).toContainText("start");
  await sections.locator('a[href="#activity"]').focus();
  await page.keyboard.press("Enter");
  await expect(panel.getByRole("heading", { name: "Actividad reciente" })).toBeInViewport();
  await sections.locator('a[href="#data"]').focus();
  await page.keyboard.press("Enter");
  await expect(panel.getByRole("heading", { name: "Datos guardados" })).toBeInViewport();
  await expect(panel.getByText("42", { exact: true })).toBeVisible();
  await expect(panel.getByText("null", { exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.getByRole("button", { name: /Volver/ }).press("Enter");
  await expect(page.getByRole("heading", { name: "Ejecuciones", exact: true })).toBeInViewport();
  await expect(page).not.toHaveURL(/execution=/);
  await expect(page.getByRole("link", { name: "Ver detalle de exec-amber" })).toBeVisible();
});

test("historial confirmado disponible cuando fallan las trazas", async ({ page }) => {
  await mockViewer(page, { unavailable: true });
  await page.goto("/viewer.html?execution=exec-amber#activity");
  const panel = page.locator("article.execution-panel");
  await expect(panel.getByText("Las trazas no están disponibles.", { exact: false })).toBeVisible();
  await expect(panel.getByText("Campo aportado")).toBeVisible();
});

test("una confirmación lleva a los cambios guardados de su revisión", async ({ page }) => {
  const requests = await mockViewer(page, { linked: true });
  await page.goto("/viewer.html?execution=exec-amber#activity");
  const panel = page.locator("article.execution-panel");
  await panel.getByRole("button", { name: "Inspeccionar intento: Aportar datos" }).click();
  await panel.getByRole("button", { name: "Ver cambios guardados en r3" }).click();
  await expect(panel.getByRole("button", { name: "Cambios guardados" })).toHaveAttribute("aria-pressed", "true");
  await expect(panel.getByText("Campo aportado")).toBeVisible();
  await expect(panel.locator('[data-linked="true"]')).toHaveCount(1);
  expect(requests.some(url => url.searchParams.get("type") === "committed" && url.searchParams.get("revision") === "3")).toBe(true);
  await panel.getByRole("button", { name: "Ver revisión actual" }).click();
  await expect(panel.getByRole("button", { name: "Cambios guardados" })).toHaveAttribute("aria-pressed", "true");
  await expect(panel.locator('[data-linked="true"]')).toHaveCount(0);
  expect(requests.some(url => url.searchParams.get("type") === "committed" && url.searchParams.get("revision") === "4")).toBe(true);
});

test("el detalle en móvil recibe el foco y al cerrarse lo devuelve a la operación", async ({ page }) => {
  await mockViewer(page);
  await page.setViewportSize({ width: 320, height: 800 });
  await page.goto("/viewer.html?execution=exec-amber#activity");
  const row = page.getByRole("button", { name: "Inspeccionar intento: Aportar datos" });
  const detail = page.getByRole("region", { name: "Detalle de actividad" });
  await expect(detail).toBeHidden();
  await row.press("Enter");
  await expect(detail.getByRole("heading", { name: "Detalle de actividad" })).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
  await detail.getByRole("button", { name: "Cerrar detalle de actividad" }).click();
  await expect(detail).toBeHidden();
  await expect(row).toBeFocused();
});
