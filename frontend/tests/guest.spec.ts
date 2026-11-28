import {expect, test} from '@playwright/test';

test('chat directly before login and open account options from sidebar', async ({page}) => {
  await page.route('**/api/v1/guest/chat', async route => {
    const body = route.request().postDataJSON();
    expect(body.messages.at(-1).content).toBe('Help me plan my day');
    await route.fulfill({json:{content:'Let’s start with your top three priorities.'}});
  });
  await page.goto('/');
  await expect(page.getByRole('heading', {name:'What can I help you with?'})).toBeVisible();
  await expect(page.getByLabel('Email address')).toHaveCount(0);
  await page.getByLabel('Message Agent-360').fill('Help me plan my day');
  await page.getByRole('button',{name:'Send message',exact:true}).click();
  await expect(page.locator('.guest-message.assistant')).toContainText('top three priorities');
  await page.getByRole('button',{name:'Log in',exact:true}).click();
  await expect(page.getByLabel('Email address')).toBeVisible();
  await expect(page.getByLabel('Your name')).toHaveCount(0);
  await page.getByRole('button',{name:'Back to guest chat'}).click();
  await expect(page.locator('.guest-message.assistant')).toContainText('top three priorities');
  await page.getByRole('button',{name:'Sign up',exact:true}).click();
  await expect(page.getByLabel('Your name')).toBeVisible();
  await page.keyboard.press('Escape');
  await page.screenshot({path:'/tmp/agent360-guest-desktop.png',fullPage:true});
  await page.getByRole('button',{name:'New chat',exact:true}).click();
  await expect(page.locator('.guest-message')).toHaveCount(0);
});

test('mobile guest chat and recoverable provider error', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await page.route('**/api/v1/guest/chat', route => route.fulfill({status:503,json:{detail:'Providers are temporarily unavailable'}}));
  await page.goto('/');
  await page.getByLabel('Message Agent-360').fill('Hello');
  await page.getByLabel('Message Agent-360').press('Enter');
  await expect(page.getByRole('alert')).toContainText('Providers are temporarily unavailable');
  await expect(page.getByLabel('Message Agent-360')).toHaveValue('Hello');
  await expect(page.getByRole('button',{name:'Log in',exact:true})).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)).toBe(false);
  await page.screenshot({path:'/tmp/agent360-guest-mobile.png',fullPage:true});
});
