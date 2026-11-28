import {expect,test,type Page} from '@playwright/test';

async function register(page:Page) {
  await page.goto('/');
  await page.getByRole('button',{name:'Sign up',exact:true}).click();
  await page.getByLabel('Your name').fill('Files Tester');
  await page.getByLabel('Email address').fill(`files-${Date.now()}@example.test`);
  await page.getByLabel('Password',{exact:true}).fill('test-password-123');
  await page.getByRole('button',{name:'Create workspace',exact:true}).click();
}

test('Files opens local picker, sends text in chat, retains on reload and leaves Knowledge empty',async({page})=>{
  await register(page);
  const chooser=page.waitForEvent('filechooser');
  await page.getByRole('button',{name:'Files',exact:true}).click();
  await (await chooser).setFiles({name:'project.md',mimeType:'text/markdown',buffer:Buffer.from('Project Delta uses FastAPI and React.')});
  await expect(page.getByLabel('Pending attachments')).toContainText('project.md');
  await expect(page.getByLabel('Message your agent')).toBeVisible();
  await page.getByLabel('Message your agent').fill('Explain the attached project.');
  await page.getByRole('button',{name:'Send message',exact:true}).click();
  await expect(page.locator('.message.assistant')).toContainText('Project Delta uses FastAPI and React.');
  await expect(page.getByLabel('Pending attachments')).toHaveCount(0);
  await expect(page.getByLabel('Attached files').getByRole('link')).toHaveText('project.md');
  await page.reload();
  await expect(page.getByLabel('Attached files').getByRole('link')).toHaveText('project.md');
  const download=await page.request.get(await page.getByLabel('Attached files').getByRole('link').getAttribute('href') as string);
  expect(await download.text()).toBe('Project Delta uses FastAPI and React.');
  expect(await (await page.request.get('/api/v1/documents')).json()).toEqual([]);
  await page.getByLabel('Message your agent').fill('What framework does it use?');
  await page.getByRole('button',{name:'Send message',exact:true}).click();
  await expect(page.locator('.message.assistant').last()).toContainText('Project Delta uses FastAPI and React.');
});

test('image preview can be removed, chooses Auto, validates unsupported files and fits mobile',async({page})=>{
  await page.setViewportSize({width:390,height:844});
  await register(page);
  const input=page.getByLabel('Attach local files');
  await input.setInputFiles({name:'square.png',mimeType:'image/png',buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/f9sAAAAASUVORK5CYII=','base64')});
  await expect(page.getByRole('img',{name:'Preview of square.png'})).toBeVisible();
  await expect(page.getByRole('button',{name:'Choose chat model'})).toContainText('Auto');
  await expect(page.getByLabel('Pending attachments')).toContainText('Images use Gemini');
  expect(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)).toBe(false);
  await page.screenshot({path:'/tmp/agent360-chat-files-mobile.png',fullPage:true});
  await page.getByRole('button',{name:'Remove square.png'}).click();
  await expect(page.getByLabel('Pending attachments')).toHaveCount(0);
  await input.setInputFiles({name:'test.exe',mimeType:'application/octet-stream',buffer:Buffer.from('fake')});
  await expect(page.getByRole('alert')).toContainText('Choose PNG, JPEG, WebP, PDF');
  await expect(page.getByLabel('Message your agent')).toBeVisible();
});
