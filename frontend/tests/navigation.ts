import {type Page} from '@playwright/test';

export async function navigate(page: Page, name: string | RegExp) {
  const toggle = page.getByRole('button', {name:'Open navigation',exact:true});
  const sidebar = page.locator('.sidebar');
  if (await toggle.isVisible() && !(await sidebar.evaluate(el => el.classList.contains('open')))) await toggle.click();
  const settings = page.locator('.workspace-settings');
  if (!(await settings.evaluate(el => el.hasAttribute('open')))) await settings.locator('summary').click();
  await settings.getByRole('button', {name,exact: typeof name === 'string'}).click();
}
