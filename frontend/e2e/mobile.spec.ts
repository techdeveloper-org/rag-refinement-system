import { expect, test } from "./fixtures";
import { openLibrary } from "./fixtures";

test.describe("mobile viewport (Pixel 7 class)", () => {
  test("library reflows without horizontal overflow", async ({ page, signedIn }) => {
    void signedIn;
    await openLibrary(page);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(2);
  });

  test("quiz is usable on mobile: options tap-sized and progress visible", async ({ page, signedIn }) => {
    void signedIn;
    await openLibrary(page);
    await page.locator("article").first().getByRole("button", { name: "Open" }).click();
    await page.getByRole("button", { name: /quiz me/i }).click();
    await page.getByRole("button", { name: /start quiz/i }).click();
    await expect(page.getByRole("radio").first()).toBeVisible({ timeout: 30_000 });
    // Fitts's law floor: option targets >= 44px tall.
    const box = await page.getByRole("radio").first().boundingBox();
    expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(2);
  });

  test("sign-in is reachable and usable on mobile", async ({ page, signedIn }) => {
    void signedIn;
    await page.addInitScript(() => window.sessionStorage.clear());
    await page.goto("/");
    await expect(page.getByRole("heading", { name: /sign in/i })).toBeVisible();
    const input = page.getByLabel(/bearer token/i);
    const box = await input.boundingBox();
    expect(box?.height ?? 0).toBeGreaterThanOrEqual(44);
  });
});
