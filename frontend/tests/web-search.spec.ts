import {expect, test} from '@playwright/test';

const sources = [{number:1,title:'Python documentation',url:'https://docs.python.org/3/',snippet:'Official Python docs'}];

test('guest web toggle sends selection and displays clickable source links',async ({page}) => {
  await page.route('**/api/v1/guest/chat', async route => {
    expect(route.request().postDataJSON().web_search).toBe(true);
    await route.fulfill({json:{content:'Read the official documentation [w1].',web_sources:sources}});
  });
  await page.goto('/');
  const toggle=page.getByRole('button',{name:'Web search',exact:true});
  await expect(toggle).toHaveAttribute('aria-pressed','false');
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-pressed','true');
  await page.getByLabel('Message Agent-360').fill('Python documentation');
  await page.getByRole('button',{name:'Send message',exact:true}).click();
  await expect(page.getByRole('link',{name:'[w1] Python documentation',exact:true})).toHaveAttribute('href','https://docs.python.org/3/');
  await page.screenshot({path:'/tmp/agent360-web-search.png',fullPage:true});
});

test('signed-in mobile chat can turn web search on and off after a search error', async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await page.goto('/');
  await page.getByRole('button',{name:'Sign up',exact:true}).click();
  await page.getByLabel('Your name').fill('Web Tester');
  await page.getByLabel('Email address').fill(`web-${Date.now()}@example.test`);
  await page.getByLabel('Password',{exact:true}).fill('test-password-123');
  await page.getByRole('button',{name:'Create workspace',exact:true}).click();
  const toggle=page.getByRole('button',{name:'Web search',exact:true});
  await toggle.click();
  await page.route('**/api/v1/runs',async route => {
    if (route.request().method()!=='POST') return route.continue();
    expect(route.request().postDataJSON().web_search).toBe(true);
    await route.fulfill({status:503,json:{detail:'Web search is temporarily unavailable'}});
  });
  await page.getByLabel('Message your agent').fill('Python docs');
  await page.getByRole('button',{name:'Send message',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('Web search is temporarily unavailable');
  await expect(page.getByLabel('Message your agent')).toHaveValue('Python docs');
  expect(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)).toBe(false);
  await page.screenshot({path:'/tmp/agent360-web-search-mobile.png',fullPage:true});
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-pressed','false');
  await page.unroute('**/api/v1/runs');
  await page.getByRole('button',{name:'Send message',exact:true}).click();
  await expect(page.locator('.message.assistant')).toContainText('local mock mode');
});
