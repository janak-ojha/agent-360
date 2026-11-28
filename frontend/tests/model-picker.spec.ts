import {expect,test,type Page} from '@playwright/test';

async function register(page:Page) {
  await page.goto('/');
  await page.getByRole('button',{name:'Sign up',exact:true}).click();
  await page.getByLabel('Your name').fill('Model Tester');
  await page.getByLabel('Email address').fill(`picker-${Date.now()}@example.test`);
  await page.getByLabel('Password',{exact:true}).fill('test-password-123');
  await page.getByRole('button',{name:'Create workspace',exact:true}).click();
}
const report={enabled:true,providers:[
  {provider:'groq',model:'test-groq-model',configured:true,disabled:false,busy:false,retry_after_seconds:0,reason:'ready',rate_limits:[
    {kind:'tokens',window:'minute',limit:8000,remaining:6000,remaining_percent:75,stale:false,reset_after_seconds:30,observed_at:'2026-11-28T00:00:00+00:00'},
    {kind:'requests',window:'day',limit:1000,remaining:900,remaining_percent:90,stale:false,reset_after_seconds:3600,observed_at:'2026-11-28T00:00:00+00:00'}]},
  {provider:'gemini',model:'test-gemini-model',configured:true,disabled:false,busy:false,retry_after_seconds:0,reason:'ready',rate_limits:[]},
]};

test('model picker displays reported window quotas and selects the next request model',async ({page})=>{
  await page.route('**/api/v1/llm/providers',route=>route.fulfill({json:report}));
  await register(page);
  await page.getByRole('button',{name:'Choose chat model',exact:true}).click();
  const dialog=page.getByRole('dialog',{name:'Model selection and quota'});
  await expect(dialog).toContainText('75% remaining');
  await expect(dialog).toContainText('90% remaining');
  await expect(dialog).toContainText('Unknown');
  await expect(dialog).toContainText('Reset in 30s');
  await expect(dialog.getByRole('progressbar',{name:'Groq tokens remaining percentage'})).toHaveAttribute('value','75');
  await page.screenshot({path:'/tmp/agent360-model-quota.png',fullPage:true});
  await dialog.getByRole('radio',{name:'Groq',exact:true}).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Choose chat model',exact:true})).toContainText('Groq');
  await page.getByLabel('Message your agent').fill('Hello from model picker');
  await page.getByRole('button',{name:'Send message',exact:true}).click();
  await expect(page.getByRole('alert')).toContainText('External LLMs are disabled');
  const runs=await (await page.request.get('/api/v1/runs')).json();
  expect(runs[0].config.model).toBe('groq');
  const agents=await (await page.request.get('/api/v1/agents')).json();
  expect(agents[0].model).toBe('mock-local');
});

test('mobile quota shows unknown when reports expire and can select Gemini',async ({page})=>{
  await page.setViewportSize({width:390,height:844});
  const expired=structuredClone(report);
  expired.providers[0].rate_limits=[];
  await page.route('**/api/v1/llm/providers',route=>route.fulfill({json:expired}));
  await register(page);
  await page.getByRole('button',{name:'Choose chat model',exact:true}).click();
  const dialog=page.getByRole('dialog',{name:'Model selection and quota'});
  await expect(dialog.locator('.quota-unknown')).toHaveCount(2);
  await expect(dialog.getByRole('progressbar')).toHaveCount(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)).toBe(false);
  await page.screenshot({path:'/tmp/agent360-model-quota-mobile.png',fullPage:true});
  await dialog.getByRole('radio',{name:'Gemini',exact:true}).click();
  await expect(page.getByRole('button',{name:'Choose chat model',exact:true})).toContainText('Gemini');
});
