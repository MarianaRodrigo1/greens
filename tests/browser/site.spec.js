const { test, expect } = require('@playwright/test');

for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
  test(`navigation and content at ${viewport.width}px`, async ({ page }) => {
    await page.setViewportSize(viewport);
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
    await page.goto('/');
    await expect(page).toHaveTitle(/Green’s/);
    await expect(page.locator('html')).toHaveClass(/js/);
    await expect(page.locator('[data-open-pill]')).not.toBeEmpty();
    if (viewport.width < 600) {
      const toggle = page.locator('[data-menu-toggle]');
      await toggle.click();
      await expect(toggle).toHaveAttribute('aria-expanded', 'true');
      await page.keyboard.press('Escape');
      await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    }
    await page.locator('[data-season="summer"]').click();
    await expect(page.locator('[data-panel="summer"]')).toBeVisible();
    await page.locator('.shot').first().click();
    await expect(page.locator('[data-lightbox]')).toBeVisible();
    await expect(page.locator('[data-lightbox-img]')).toHaveJSProperty('complete', true);
    await page.locator('[data-lightbox-close]').click();
    await expect(page.locator('[data-lightbox]')).not.toBeVisible();
    expect(await page.locator('img').evaluateAll(imgs => imgs.filter(i => !i.loading || i.loading !== 'lazy').every(i => i.complete && i.naturalWidth > 0))).toBe(true);
    await page.goto('/politica-de-privacidade.html');
    await expect(page).toHaveTitle(/Política de privacidade/);
    expect(errors).toEqual([]);
  });
}

test('booking keeps the existing mailto contract without sending a message', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('[data-booking]')).toHaveAttribute('action', 'mailto:geral@greenbar.pt');
  await expect(page.locator('[name="data"]')).toHaveAttribute('min', /\d{4}-\d{2}-\d{2}/);
});
