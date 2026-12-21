import { expect, test } from "@playwright/test";

test("inspecciona la definición, la ejecución y las dependencias de dos productos", async ({ page }) => {
  await page.goto("/?inspect=1");
  const inspector = page.getByRole("region", { name: "Inspector de sesión" });
  await expect(inspector.getByLabel("Instancia")).toBeVisible();

  await page.getByLabel("Fecha de nacimiento").fill("1985-05-01");
  await page.getByRole("button", { name: "Guardar datos" }).click();
  await expect(inspector.getByText("Espera de acción")).toBeVisible();
  await page.getByLabel("Fecha de nacimiento").fill("1955-05-01");
  await page.getByRole("button", { name: "Guardar datos" }).click();
  await expect(inspector.getByText("Espera de acción")).toBeVisible();
  await expect(inspector.getByText("person.birth_date · Ana · application").first()).toBeVisible();
  await inspector.getByLabel("Instancia").selectOption({ label: "Vida" });
  await expect(inspector.getByText("Espera de datos")).toBeVisible();
  await expect(inspector.getByText("Estado del nodo")).toBeVisible();
  const invalidation = inspector.getByRole("region", { name: "Historial de eventos" })
    .getByRole("listitem").filter({ hasText: "Nodo invalidado" }).filter({ hasText: "Vida" });
  await expect(invalidation).toContainText("Cambió una entrada");

  await inspector.getByLabel("Vista").selectOption({ label: "Definición" });
  await expect(inspector.getByText("Estado del nodo")).toHaveCount(0);
  await inspector.getByText("Diagrama Mermaid").click();
  await expect(inspector.getByLabel("Código Mermaid")).toHaveValue(/^flowchart TD/);
});

test("el historial conserva la retirada de un asegurado sin mostrarlo activo", async ({ page }) => {
  await page.goto("/?inspect=1");
  const inspector = page.getByRole("region", { name: "Inspector de sesión" });
  await expect(inspector.getByLabel("Instancia").locator("option").filter({ hasText: "Luis" })).toHaveCount(1);

  await page.getByLabel("Personas aseguradas").fill("Eva, Ana");
  await page.getByRole("button", { name: "Guardar datos" }).click();
  await expect(inspector.getByLabel("Instancia").locator("option").filter({ hasText: "Luis" })).toHaveCount(0);
  const event = inspector.getByRole("region", { name: "Historial de eventos" })
    .getByRole("listitem").filter({ hasText: "Instancia retirada" });
  await expect(event).toContainText("Luis");
});
