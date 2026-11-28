import {expect,test,type Page} from '@playwright/test';
import {navigate} from './navigation';

async function register(page:Page) {
  await page.goto('/');
  await page.getByRole('button',{name:'Sign up',exact:true}).click();
  await page.getByLabel('Your name').fill('Connections Tester');
  await page.getByLabel('Email address').fill(`services-${Date.now()}@example.test`);
  await page.getByLabel('Password',{exact:true}).fill('test-password-123');
  await page.getByRole('button',{name:'Create workspace',exact:true}).click();
  await expect(page.locator('.chat-panel')).toBeVisible();
  await navigate(page,'MCP connections');
}

async function mockServices(page:Page) {
  const services:any[]=['github','gmail','telegram'].map(provider=>({provider,status:'disconnected',identity:null,allow_write:false,connection:null,connect_configured:true}));
  const permissions:any[]=[];const connections:any[]=[];const state={telegramReady:false};
  await page.route('**/api/v1/mcp/services**',async route=>{
    const request=route.request();const path=new URL(request.url()).pathname;
    if(path==='/api/v1/mcp/services'){await route.fulfill({json:services});return;}
    const provider=path.split('/')[5];
    const service=services.find(row=>row.provider===provider);
    if(path.endsWith('/authorize') && provider!=='gmail' && provider!=='telegram'){
      const body=request.postDataJSON();connections.push(body);
      const names=provider==='github'?['list_repositories',...(body.allow_write?['create_issue']:[])]:['bot_info',...(body.allow_write?['send_message']:[])];
      Object.assign(service,{status:'connected',identity:provider==='github'?'octotester':'@test_bot',allow_write:body.allow_write,connection:{id:provider+'-connection',tools:names.map(name=>({name:'mcp_'+name,remote_name:name,enabled:true,description:name,input_schema:{type:'object',properties:name==='create_issue'?{owner:{type:'string'},repo:{type:'string'},title:{type:'string'},body:{type:'string'}}:name==='send_message'?{text:{type:'string'}}:{}}}))}});
      await route.fulfill({json:{authorization_url:'http://localhost:15173/?mcp=github-connected'}});return;
    }
    if(path==='/api/v1/mcp/services/telegram/authorize'){connections.push(request.postDataJSON());await route.fulfill({json:{link_id:'a'.repeat(64),url:'https://t.me/fake_bot?start=fake'}});return;}
    if(path.endsWith('/link/status')){if(state.telegramReady){Object.assign(service,{status:'connected',identity:'@linked_user',allow_write:false,connection:{id:'telegram-connection',tools:[]}});}await route.fulfill({json:{status:state.telegramReady?'connected':'waiting'}});return;}
    if(path.endsWith('/link/cancel')){await route.fulfill({status:204});return;}
    if(path.endsWith('/permissions')){permissions.push(request.postDataJSON());await route.fulfill({json:{saved:true}});return;}
    if(path.endsWith('/check')){await route.fulfill({json:service});return;}
    if(request.method()==='DELETE'){Object.assign(service,{status:'disconnected',identity:null,connection:null});await route.fulfill({status:204});return;}
    if(path.endsWith('/authorize')){await route.fulfill({json:{authorization_url:'http://localhost:15173/?mcp=gmail-cancelled'}});return;}
    await route.abort();
  });
  return {services,permissions,connections,state};
}

test('simple service cards connect GitHub, save permissions, review ordinary fields and disconnect',async({page})=>{
  const {permissions,connections}=await mockServices(page);
  await register(page);
  await expect(page.getByRole('heading',{name:'App connections',exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Approved MCP connections',exact:true})).not.toBeVisible();
  await expect(page.getByLabel('Workspace summary')).toHaveCount(0);
  const github=page.getByRole('article',{name:'GitHub connection'});
  await expect(page.locator('input[type=password]')).toHaveCount(0);
  await github.getByRole('checkbox',{name:/Allow creating issues/}).check();
  await github.getByRole('button',{name:'Connect GitHub',exact:true}).click();
  await expect(github).toContainText('octotester');
  await expect(page.locator('input[type=password]')).toHaveCount(0);
  expect(connections[0]).toEqual({allow_write:true,include_private:false});
  expect(connections[0].allow_write).toBe(true);
  await github.getByText('Permissions and actions',{exact:true}).click();
  await github.getByRole('checkbox',{name:'Create issue',exact:true}).click();
  await expect(github.getByRole('checkbox',{name:'Create issue',exact:true})).toBeChecked();
  await expect(github.getByRole('status')).toContainText('Permissions saved');
  expect(permissions[0].tool_names).toEqual(['mcp_create_issue']);
  await github.getByLabel('Action for GitHub').selectOption('mcp_create_issue');
  await github.getByLabel('Repository owner').fill('octotester');
  await github.getByLabel('Repository name').fill('project');
  await github.getByLabel('Issue title').fill('A clear issue');
  await github.getByLabel('Message body').fill('A clear description');
  await expect(github.getByRole('button',{name:'Review in chat'})).toBeEnabled();
  await page.screenshot({path:'/tmp/agent360-service-cards.png',fullPage:true});
  await github.getByRole('button',{name:'Disconnect',exact:true}).click();
  await github.getByRole('button',{name:'Confirm disconnect',exact:true}).click();
  await expect(github.getByRole('button',{name:'Connect GitHub',exact:true})).toBeVisible();
});

test('mobile Telegram Start linking and Google sign-in need no developer fields',async({page})=>{
  const {state,connections}=await mockServices(page);
  await page.setViewportSize({width:390,height:844});
  await register(page);
  await expect(page.locator('input[type=password]')).toHaveCount(0);
  await expect(page.getByLabel(/access token|client ID|client secret|bot token|chat ID/i)).toHaveCount(0);
  const telegram=page.getByRole('article',{name:'Telegram connection'});
  await telegram.getByRole('button',{name:'Connect Telegram',exact:true}).click();
  const link=telegram.getByRole('region',{name:'Link Telegram'});
  await expect(link.getByRole('link',{name:'Open Telegram'})).toHaveAttribute('href','https://t.me/fake_bot?start=fake');
  await expect(link).toContainText('press Start');
  state.telegramReady=true;
  await link.getByRole('button',{name:"I've pressed Start",exact:true}).click();
  await expect(telegram).toContainText('@linked_user');
  expect(connections[0]).toEqual({allow_write:false});
  const gmail=page.getByRole('article',{name:'Gmail connection'});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth)).toBe(false);
  await page.screenshot({path:'/tmp/agent360-service-cards-mobile.png',fullPage:true});
  await gmail.getByRole('button',{name:'Connect Google',exact:true}).click();
  await expect(page.getByRole('status')).toContainText('Sign-in cancelled');
  await expect(page.getByRole('heading',{name:'App connections',exact:true})).toBeVisible();
});

test('unconfigured services show a simple administrator message without asking clients for keys',async({page})=>{
  const {services}=await mockServices(page);
  services.forEach(service=>service.connect_configured=false);
  await register(page);
  for(const label of ['Connect GitHub','Connect Google','Connect Telegram']){
    await expect(page.getByRole('button',{name:label,exact:true})).toBeDisabled();
  }
  await expect(page.locator('input[type=password]')).toHaveCount(0);
  await expect(page.getByText('This connection is not available yet. Please contact your administrator.',{exact:true})).toHaveCount(3);
  await page.screenshot({path:'/tmp/agent360-simple-connect.png',fullPage:true});
});
