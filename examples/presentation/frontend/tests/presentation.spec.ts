import { expect, test } from "@playwright/test";

test("edita el campo compartido, muestra el aviso de Vida y confirma solo Hogar", async ({ page }) => {
  await page.goto("/");
  const birth = page.getByLabel("Fecha de nacimiento");
  const home = page.getByRole("region", { name: "Hogar", exact: true });
  const life = page.getByRole("region", { name: "Vida", exact: true });
  await expect(birth).toHaveCount(1);
  await birth.fill("1955-05-01");
  await page.getByRole("button", { name: "Guardar datos" }).click();
  await expect(page.getByText("Vida. Revisa los datos para este producto.")).toBeVisible();
  await expect(home.getByRole("button", { name: "Confirmar cotización" })).toBeVisible();
  await expect(life.getByRole("button", { name: "Confirmar cotización" })).toHaveCount(0);

  await birth.fill("1985-05-01");
  await page.getByRole("button", { name: "Guardar datos" }).click();
  await expect(life.getByRole("button", { name: "Confirmar cotización" })).toBeVisible();
  await home.getByRole("button", { name: "Confirmar cotización" }).click();
  await expect(home.getByText("Completado")).toBeVisible();
  await expect(life.getByText("Pendiente")).toBeVisible();
  await expect(life.getByRole("button", { name: "Confirmar cotización" })).toBeEnabled();

  const sessionUrl = page.url();
  expect(new URL(sessionUrl).searchParams.get("session")).toBeTruthy();
  await page.reload();
  await expect(page).toHaveURL(sessionUrl);
  await expect(birth).toHaveValue("1985-05-01");
  await expect(home.getByText("Completado")).toBeVisible();
  await expect(life.getByText("Pendiente")).toBeVisible();
});

test("retira a Luis y mantiene los datos y la aprobación de Eva", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Nombre · Eva").fill("Eva");
  await page.getByLabel("Nombre · Luis").fill("Luis");
  await page.getByRole("button", { name: "Guardar datos" }).click();
  const eva = page.getByRole("region", { name: "Eva", exact: true });
  const luis = page.getByRole("region", { name: "Luis", exact: true });
  await expect(luis.getByRole("button", { name: "Validar asegurado" })).toBeVisible();
  await eva.getByRole("button", { name: "Validar asegurado" }).click();
  await expect(eva.getByText("Completado")).toBeVisible();

  await page.getByLabel("Personas aseguradas").fill("Eva, Ana");
  await page.getByRole("button", { name: "Guardar datos" }).click();
  await expect(luis).toHaveCount(0);
  await expect(page.getByLabel("Nombre · Luis")).toHaveCount(0);
  await expect(eva.getByText("Completado")).toBeVisible();
  await expect(page.getByLabel("Nombre · Eva")).toHaveValue("Eva");
});

test("conserva el borrador tras un conflicto sin reenviarlo", async ({ page, request }) => {
  const started = page.waitForResponse(response =>
    response.url().endsWith("/api/sessions") && response.request().method() === "POST");
  await page.goto("/");
  const original = await (await started).json();
  const url = "/api/sessions/" + original.sessionId;
  const birth = page.getByLabel("Fecha de nacimiento");
  await birth.fill("1990-08-03");
  const update = await request.patch(url + "/data", { data: {
    expectedRevision: original.revision,
    changes: [{
      ref: { key: "person.birth_date", entity: "Ana", scope: "application" },
      value: "1985-05-01",
    }],
  } });
  expect(update.ok()).toBeTruthy();
  await page.getByRole("button", { name: "Guardar datos" }).click();
  await expect(page.getByRole("status", { name: "Estado del envío" })).toContainText("La solicitud cambió");
  await expect(birth).toHaveValue("1990-08-03");
  const current = await (await request.get(url)).json();
  expect(current.revision).toBe(original.revision + 1);
  const fields = current.groups.flatMap((group: { fields: { ref: { key: string }; value?: string }[] }) => group.fields);
  expect(fields.find((item: { ref: { key: string } }) => item.ref.key === "person.birth_date").value)
    .toBe("1985-05-01");

  await page.getByRole("button", { name: "Guardar datos" }).click();
  await expect(page.getByRole("status", { name: "Estado del envío" })).toHaveText("Datos guardados.");
});
