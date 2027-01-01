/* Local daemon + actual Chromium UI; synthetic cards, no service calls/payment. */
const {chromium}=require('playwright-core');
const assert=require('node:assert/strict');
const fs=require('fs');
const base=process.env.A2N_NODE_BASE;
if(!/^http:\/\/127\.0\.0\.1:\d+$/.test(base||''))throw Error('isolated loopback only');
(async()=>{
 const candidates=[process.env.A2N_CHROME,chromium.executablePath(),'/usr/bin/chromium','C:/Program Files/Google/Chrome/Application/chrome.exe'].filter(Boolean);
 const executablePath=candidates.find(p=>fs.existsSync(p));
 if(!executablePath)throw Error('No local Chromium executable; set A2N_CHROME');
 const browser=await chromium.launch({executablePath,args:['--no-proxy-server']});
 const page=await browser.newPage({viewport:{width:1440,height:1000}});
 const errors=[],actions=[],checks=[];let tracking=false;
 page.on('pageerror',e=>errors.push(e.message));
 page.on('request',r=>{if(tracking&&/\/v1\/(coord|discovery|points|trades|payment|projections)|\/a2a\//.test(r.url()))actions.push(r.method()+' '+r.url())});
 const check=(name,p)=>{assert(p,name);checks.push(name);console.log('PASS',name)};
 const cards=[
 {name:'Fixture A',url:'http://example.invalid/a',skills:[{id:'echo'}],version:'1.0.0',
  'x-a2n':{price_book:{echo:{ATTO:{}}}}},
 {name:'Fixture B',url:'http://example.invalid/b',skills:[{id:'echo'}],version:'1.0.0',
  'x-a2n':{price_book:{echo:{USD:{}}},payments:{methods:[{method:'evm-native/1',currency:'ATTO',network:'atto:live',asset:'atto'}]}}},
 {name:'Fixture C',url:'http://example.invalid/c',skills:[{id:'echo'}],version:'1.0.0',
  'x-a2n':{price_book:{echo:{USD:{}}},payments:{methods:[{method:'evm-native/1',currency:'ATTO',network:'atto:beta',asset:'atto'},{method:'evm-native/1',currency:'USD',network:'atto:live',asset:'usd'}]}}}
 ];
 const seed=async items=>page.evaluate(items=>{resetDisc();pool=items.map((card,i)=>({card,key:{provider_did:'did:synthetic:'+i,service_id:'fixture-'+i},source:'public-node',headers:{}}));applyDisc()},items);
 try{
  await page.goto(base+'/console');
  await page.waitForFunction(()=>window.A2NDiscovery&&snapshot.node_did);
  await seed(cards);
  const before=await page.evaluate(()=>JSON.stringify(pool));
  tracking=true;
  const open=async()=>{if(!await page.locator('#facets details').evaluate(el=>el.open))await page.locator('#facets details summary').click()};
  const chosen=()=>page.evaluate(()=>found.map(i=>i.card.name).sort());
  await open();
  await page.locator('[data-facet="priceCurrency"][data-val="ATTO"]').click();
  check('price only selects identity A',JSON.stringify(await chosen())==='["Fixture A"]');
  await page.click('#discReset');await open();
  const route=page.locator('[data-facet="paymentRoute"]').filter({hasText:/ATTO.*atto:live/});
  check('only one exact live-ATTO facet exists',await route.count()===1);
  await route.click();
  check('live ATTO selects identity B, not cross-route C',JSON.stringify(await chosen())==='["Fixture B"]');
  await page.click('#discReset');await open();
  check('new selectors added without removing legacy union selector',await page.locator('[data-facet="currency"][data-val="ATTO"]').count()===1);
  await page.locator('[data-facet="currency"][data-val="ATTO"]').click();
  check('legacy union remains all three',JSON.stringify(await chosen())==='["Fixture A","Fixture B","Fixture C"]');
  await page.click('#discReset');
  check('original cards unchanged',before===await page.evaluate(()=>JSON.stringify(pool)));
  await seed([...cards].reverse());await open();
  await page.locator('[data-facet="paymentRoute"]').filter({hasText:/ATTO.*atto:live/}).click();
  check('reordering cards preserves B',JSON.stringify(await chosen())==='["Fixture B"]');
  const assetCard=(name,asset,present)=>{const c=JSON.parse(JSON.stringify(cards[1]));c.name=name;if(present)c['x-a2n'].payments.methods[0].asset=asset;else delete c['x-a2n'].payments.methods[0].asset;return c};
  const variants=[assetCard('Omitted asset',null,false),assetCard('Oversized asset','x'.repeat(513),true),assetCard('Key exceeds budget','x'.repeat(512),true),assetCard('Explicit asset','atto',true),assetCard('Invalid number',42,true)];
  for(const items of [variants,[...variants].reverse()]){
   await seed(items);await open();
   const missing=page.locator('[data-facet="paymentRoute"]').filter({hasText:/ATTO.*atto:live.*(?:Not declared|未声明)/});
   check('omitted-asset route exists exactly once',await missing.count()===1);
   await missing.click();check('omitted-asset selector excludes malformed declarations',JSON.stringify(await chosen())==='["Omitted asset"]');
   await page.click('#discReset');await open();
   const explicit=page.locator('[data-facet="paymentRoute"]').filter({hasText:/ATTO.*atto:live.*atto/});
   check('explicit asset route exists exactly once',await explicit.count()===1);
   await explicit.click();check('explicit asset selector preserves exact identity',JSON.stringify(await chosen())==='["Explicit asset"]');
  }
  await page.setViewportSize({width:390,height:800});
  check('mobile width remains within viewport',await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+2));
  check('no browser runtime errors',errors.length===0);
  check('no filter-related discovery/invocation/payment network request',actions.length===0);
  if(process.env.A2N_RESULT)fs.writeFileSync(process.env.A2N_RESULT,JSON.stringify({synthetic:true,checks,errors,actions},null,2));
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exit(1)});
