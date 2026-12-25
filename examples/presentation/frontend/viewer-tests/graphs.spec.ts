import { expect, test } from "@playwright/test";

const amount = { key: "amount", entity: "request", scope: "input" };
const quote = { key: "quote", entity: "request", scope: "output" };
const items = [
  {
    graph: "quote", version: "2",
    diagram: {
      initialNode: "start", inputFields: [amount],
      nodes: [
        { id: "revision_manual", diagramId: "manual", reads: [quote], writes: [] },
        { id: "start", diagramId: "start", initial: true, reads: [amount], writes: [quote] },
        { id: "accept", diagramId: "accept", reads: [], writes: [] },
      ],
      transitions: [
        { source: "start", target: "manual", conditional: true, reads: [amount] },
        { source: "start", target: "accept", conditional: true, reads: [amount] },
      ],
    },
  },
  {
    graph: "review", version: "1",
    diagram: {
      initialNode: "review", inputFields: [],
      nodes: [{ id: "review", diagramId: "review", initial: true, reads: [], writes: [] }],
      transitions: [],
    },
  },
];

test("muestra definiciones y dependencias sin consultar ejecuciones", async ({ page }) => {
  const requests: string[] = [];
  await page.route("**/api/viewer/**", async route => {
    const path = new URL(route.request().url()).pathname;
    requests.push(path);
    await route.fulfill({ json: path === "/api/viewer/graphs" ? { items } : { items: [], nextCursor: null } });
  });

  await page.goto("/viewer.html?view=graphs");
  const nav = page.getByRole("navigation", { name: "Navegación principal" });
  await expect(nav.getByRole("link", { name: "Grafos" })).toHaveAttribute("aria-current", "page");
  const graph = page.getByRole("region", { name: "Grafo de definición" });
  const inspector = page.getByRole("region", { name: "Inspección del nodo seleccionado" });
  const inputs = page.getByRole("region", { name: "Campos de entrada del grafo" });
  const graphInputs = page.locator("summary", { hasText: "Campos de entrada del grafo" });
  await expect(graphInputs.getByText("↘")).toBeVisible();
  await expect(inputs).toBeHidden();
  await graphInputs.press("Enter");
  await expect(inputs.getByRole("columnheader", { name: "Entidad" })).toBeVisible();
  const inputRow = inputs.getByRole("row").filter({ hasText: "amount" });
  await expect(inputRow.getByRole("rowheader", { name: "amount" })).toBeVisible();
  await expect(inputRow.getByRole("cell")).toHaveText(["request", "input"]);
  await expect(inspector.getByText("Nodo inicial")).toBeVisible();
  const fields = inspector.getByRole("region", { name: "Campos del nodo" });
  await expect(fields).toBeHidden();
  await inspector.locator("summary", { hasText: "Campos del nodo" }).click();
  const readRow = fields.getByRole("row").filter({ hasText: "amount" });
  await expect(readRow.getByRole("cell", { name: "Lee" }).getByText("↘")).toHaveAttribute("aria-hidden", "true");
  const outputRow = fields.getByRole("row").filter({ hasText: "quote" });
  await expect(outputRow.getByRole("rowheader")).toContainText("request · output");
  await expect(outputRow.getByRole("cell", { name: "Produce" })).toBeVisible();
  await expect(outputRow.getByRole("cell", { name: "Produce" }).getByText("↗")).toHaveAttribute("aria-hidden", "true");
  await inspector.locator("summary", { hasText: "Rutas de salida" }).click();
  await expect(inspector.getByText("Consulta amount")).toHaveCount(2);
  await expect(inspector.getByText("Condicional", { exact: true })).toHaveCount(2);
  await expect(graph.getByText("Sin visitar")).toHaveCount(0);
  const zoom = graph.getByRole("group", { name: "Zoom del grafo" });
  const initialNode = graph.getByRole("button", { name: "Inspeccionar nodo start" });
  const initialWidth = (await initialNode.boundingBox())?.width ?? 0;
  await zoom.getByRole("button", { name: "Acercar" }).click();
  await expect(zoom.getByRole("button", { name: "Restablecer zoom (125 %)" })).toBeVisible();
  expect((await initialNode.boundingBox())?.width).toBeGreaterThan(initialWidth);
  await zoom.getByRole("button", { name: "Ajustar a la vista" }).click();
  await expect(zoom.getByRole("button", { name: "Restablecer zoom (100 %)" })).toBeVisible();
  await inspector.getByRole("button", { name: "Ir a revision manual" }).press("Enter");
  await expect(graph.getByRole("button", { name: "Inspeccionar nodo revision_manual" })).toHaveAttribute("aria-pressed", "true");
  await expect(inspector.getByRole("heading", { name: "revision manual" })).toBeFocused();
  await expect(inspector.getByText("revision_manual", { exact: true })).toBeVisible();
  await expect(inspector.getByText("Sin transiciones salientes")).toBeVisible();
  const select = page.getByRole("combobox", { name: "Definición" });
  await select.focus();
  await select.press("ArrowDown");
  const options = page.getByRole("listbox");
  await expect(options.getByRole("option", { name: "quote · v2" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(options).toBeHidden();
  await expect(select).toBeFocused();
  await select.press("ArrowDown");
  await expect(options.getByRole("option", { name: "quote · v2" })).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(options.getByRole("option", { name: "review · v1" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(select).toBeFocused();
  await expect(select).toHaveText("review · v1");
  await expect(inspector.getByText("review")).toBeVisible();
  await graphInputs.click();
  await expect(inputs).toContainText("No hay campos de entrada visibles.");
  expect(requests).toEqual(["/api/viewer/graphs"]);

  await nav.getByRole("link", { name: "Ejecuciones" }).click();
  await expect(page.getByRole("heading", { name: "Ejecuciones", level: 1 })).toBeVisible();
  await nav.getByRole("link", { name: "Grafos" }).click();
  await expect(page.getByRole("heading", { name: "Grafos", level: 1 })).toBeVisible();
  await page.goBack();
  await expect(page.getByRole("heading", { name: "Ejecuciones", level: 1 })).toBeVisible();
});

test("permite abrir el catálogo e inspeccionar las ramas en móvil", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/api/viewer/executions", route => route.fulfill({ json: { items: [], nextCursor: null } }));
  await page.route("**/api/viewer/graphs", route => route.fulfill({ json: { items } }));

  await page.goto("/viewer.html");
  await page.getByRole("link", { name: "Grafos" }).click();
  const select = page.getByRole("combobox", { name: "Definición" });
  await select.click();
  await expect(page.getByRole("listbox")).toBeVisible();
  await page.getByRole("option", { name: "quote · v2" }).click();
  const nodes = page.getByRole("list", { name: "Nodos y transiciones" });
  await expect(nodes.getByRole("button").first()).toHaveAccessibleName("Inspeccionar nodo start");
  await expect(nodes.getByRole("list", { name: "Transiciones desde start" })).toContainText("revision manual");
  await nodes.getByRole("button", { name: "Inspeccionar nodo revision_manual" }).click();
  await expect(page.getByRole("region", { name: "Inspección del nodo seleccionado" }))
    .toContainText("revision_manual");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test("ajusta un grafo más ancho que el lienzo", async ({ page }) => {
  const nodes = Array.from({ length: 12 }, (_, index) => ({
    id: `step_${index}`, diagramId: String(index), initial: index === 0, reads: [], writes: [],
  }));
  const transitions = nodes.slice(1).map((node, index) => ({
    source: String(index), target: node.diagramId, conditional: false, reads: [],
  }));
  await page.route("**/api/viewer/graphs", route => route.fulfill({ json: {
    items: [{ graph: "wide", version: "1", diagram: { initialNode: "step_0", inputFields: [], nodes, transitions } }],
  } }));

  await page.goto("/viewer.html?view=graphs");
  const graph = page.getByRole("region", { name: "Grafo de definición" });
  const first = graph.getByRole("button", { name: "Inspeccionar nodo step_0", exact: true });
  const last = graph.getByRole("button", { name: "Inspeccionar nodo step_11", exact: true });
  await expect(first).toBeInViewport();
  await expect(last).not.toBeInViewport();
  await graph.getByRole("button", { name: "Ajustar a la vista" }).click();
  await expect(first).toBeInViewport();
  await expect(last).toBeInViewport();
});
