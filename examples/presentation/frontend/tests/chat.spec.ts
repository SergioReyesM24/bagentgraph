import { expect, test } from "@playwright/test";

test("chat aporta superficie anticipada, observa el formulario y deja la confirmación al usuario", async ({ page }) => {
  await page.goto("/");
  const area = page.getByLabel("Superficie en m²");
  const chat = page.getByRole("region", { name: "Chat de la solicitud" });
  const conversation = chat.getByRole("log");
  const message = chat.getByLabel("Mensaje");
  const send = chat.getByRole("button", { name: "Enviar mensaje" });
  await expect(area).toHaveAttribute("aria-required", "false");
  await message.fill("La vivienda ficticia tiene 140 m².");
  await send.click();
  await expect(conversation).toContainText("He guardado el dato");
  await expect(area).toHaveValue("140");

  await page.getByLabel("Fecha de nacimiento").fill("1945-05-01");
  await page.getByRole("button", { name: "Guardar datos" }).click();
  const home = page.getByRole("region", { name: "Hogar", exact: true });
  const confirm = home.getByRole("button", { name: "Confirmar cotización" });
  await expect(confirm).toBeEnabled();

  await message.fill("¿Qué fecha de nacimiento quedó guardada?");
  await send.click();
  await expect(conversation).toContainText("1945-05-01");
  await message.fill("Confirma el seguro de Hogar");
  await send.click();
  await expect(conversation).toContainText("Confirma la cotización desde el formulario.");
  await expect(home.getByText("Pendiente")).toBeVisible();
  await confirm.click();
  await expect(home.getByText("Completado")).toBeVisible();
});

test("el chat detecta revisión obsoleta y conserva el borrador del formulario", async ({ page, request }) => {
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
      ref: { key: "person.birth_date", entity: "Ana", scope: "application" }, value: "1985-05-01",
    }],
  } });
  expect(update.ok()).toBeTruthy();
  await page.getByLabel("Mensaje").fill("La vivienda tiene 140 m2.");
  await page.getByRole("button", { name: "Enviar mensaje" }).click();
  await expect(page.getByRole("log")).toContainText("La solicitud cambió");
  await expect(birth).toHaveValue("1990-08-03");
  await expect(page.getByLabel("Superficie en m²")).toHaveValue("");
  expect((await (await request.get(url)).json()).revision).toBe(original.revision + 1);
});
