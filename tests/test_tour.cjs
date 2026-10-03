// Run with Node and Playwright available; uses installed Google Chrome.
const { pathToFileURL } = require('node:url');
const path = require('node:path');
const { chromium } = require('playwright');
(async()=>{
 const browser = await chromium.launch({headless:true, channel:'chrome'});
 const page = await browser.newPage({viewport:{width:1100,height:760}});
 const errors=[]; page.on('pageerror',e=>errors.push(e.message));
 await page.addInitScript(()=>{window.webkit={messageHandlers:{controlz:{postMessage(raw){const {id,command}=JSON.parse(raw); window.calls=(window.calls||[]).concat(command); setTimeout(()=>window.receive({id,result:command==='state'?{events:[],roots:[],actions:[],coverage:[],sessions:[],gaps:[],metrics:{},storage:0,limit:2147483648,runs:[]}:null}),0);}}}};});
 await page.goto(pathToFileURL(path.join(__dirname, '../controlz/ui/index.html')).href);
 await page.locator('#onboarding').waitFor({state:'visible'});
 for(let i=0;i<7;i++){
  await page.locator('#tour-title').waitFor({state:'visible'});
  const box=await page.locator('#tour-card').boundingBox();
  if(box.x<0||box.y<0||box.x+box.width>1100||box.y+box.height>760) throw Error('Card overflow '+i);
  if(i<6) await page.locator('#tour-next').click();
 }
 await page.locator('#tour-back').click();
 if(await page.locator('#tour-count').textContent()!=='6 of 7')throw Error('Back failed');
 await page.locator('#tour-next').click();
 await page.locator('#tour-finish').click();
 await page.reload(); await page.waitForTimeout(650);
 if(await page.locator('#onboarding').isVisible())throw Error('Persistence failed');
 await page.locator('nav [data-view="settings"]').click();
 await page.locator('#replay-tour').click();
 await page.keyboard.press('Meta+k');
 if(await page.locator('#title').textContent()!=='Home')throw Error('Shortcut escaped modal');
 await page.keyboard.press('Escape');
 if(await page.locator('#title').textContent()!=='Settings')throw Error('Origin not restored');
 await page.locator('#replay-tour').click();
 await page.setViewportSize({width:800,height:600});
 await page.locator('#tour-next').click();
 await page.locator('#tour-skip').click();
 const calls=await page.evaluate(()=>window.calls);
 if(calls.some(c=>c!=='state'))throw Error('Unexpected file action');
 if(errors.length)throw Error(errors.join('\n'));
 console.log('PASS: all seven steps, back, persistence, replay, Escape, shortcut isolation, resize, and no file actions.');
 await browser.close();
})().catch(e=>{console.error(e);process.exit(1)});
