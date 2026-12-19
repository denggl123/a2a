/* Explicit preview and mount: discovery never executes an upstream tool. */
(() => {
  'use strict';
  const parent=document.getElementById('sell');if(!parent)return;
  const section=document.createElement('section');section.className='panel';
  section.innerHTML='<h2>'+I18N.t('integrations.heading')+'</h2><p class="sub">'+I18N.t('integrations.intro')+'</p><label>'+I18N.t('integrations.endpoint')+'<input id="mcpEndpoint" placeholder="http://127.0.0.1:8000/mcp"></label><label>'+I18N.t('integrations.account')+'<select id="mcpAccount"><option value="">'+I18N.t('integrations.account_none')+'</option></select></label><button id="mcpPreview">'+I18N.t('integrations.preview_btn')+'</button><label>'+I18N.t('integrations.tool')+'<select id="mcpTool"></select></label><label><input type="checkbox" id="mcpListed">'+I18N.t('integrations.list_now')+'</label><button id="mcpMount" disabled>'+I18N.t('integrations.mount_btn')+'</button><p id="mcpState" aria-live="polite"></p>';
  parent.append(section);const el=id=>document.getElementById(id);let preview=null,accountRef=null;
  async function accounts(){const state=await request('/v1/runtime');const chosen=el('mcpAccount').value;el('mcpAccount').replaceChildren(new Option(I18N.t('integrations.account_none'),''),...(state.accounts||[]).map(a=>new Option(a.label||a.account_id,a.account_id)));el('mcpAccount').value=chosen;}
  for(const id of ['mcpEndpoint','mcpAccount'])el(id).addEventListener('change',()=>{preview=null;el('mcpMount').disabled=true;el('mcpTool').replaceChildren();});
  el('mcpPreview').onclick=async()=>{el('mcpPreview').disabled=true;el('mcpMount').disabled=true;try{const endpoint=el('mcpEndpoint').value.trim();accountRef=el('mcpAccount').value||null;preview=await request('/v1/integrations/mcp/preview',{endpoint,account_ref:accountRef});if(endpoint!==el('mcpEndpoint').value.trim()||accountRef!==(el('mcpAccount').value||null)){preview=null;return;}el('mcpTool').replaceChildren(...preview.tools.map((t,i)=>new Option(t.card.name,String(i))));el('mcpMount').disabled=!preview.tools.length;el('mcpState').textContent=I18N.t('integrations.found',{count:preview.tools.length});}catch(e){preview=null;el('mcpState').textContent=e.message;}finally{el('mcpPreview').disabled=false;}};
  el('mcpMount').onclick=async()=>{if(!preview)return;el('mcpMount').disabled=true;try{const tool=preview.tools[Number(el('mcpTool').value)];const result=await request('/v1/bindings/http',{card:tool.card,endpoint:preview.endpoint,protocol:'mcp',account_ref:accountRef,listed:el('mcpListed').checked});el('mcpState').textContent=I18N.t('integrations.mounted',{service_id:result.service_id});await refresh();}catch(e){el('mcpState').textContent=e.message;}finally{el('mcpMount').disabled=!preview;}};
  document.querySelectorAll('.navbtn').forEach(b=>b.addEventListener('click',()=>{if(b.dataset.page==='sell')accounts().catch(e=>{el('mcpState').textContent=e.message;});}));
  const protocol=el('protocol');if(protocol)protocol.add(new Option(I18N.t('integrations.protocol_option'),'mcp'));
  const source=el('sourceCard'), url=el('endpoint'), previewButton=el('a2aPreview');
  if(!source || !url || !protocol || !previewButton)return;
  const result=el('a2aPreviewState');
  let revision=0, suggested='';
  function invalidate(event){
    revision++;
    if(event?.target!==url && suggested && url.value===suggested)url.value='';
    suggested='';
    result.textContent='';
    el('a2aCardPreview').hidden=protocol.value!=='a2a' || !source.value.trim();
  }
  source.addEventListener('input',invalidate);
  url.addEventListener('input',invalidate);
  protocol.addEventListener('change',invalidate);
  invalidate();
  previewButton.onclick=async()=>{
    const requestRevision=revision;
    previewButton.disabled=true;
    try{
      const card=JSON.parse(source.value);
      const endpoint=card?.supportedInterfaces ? '' : url.value.trim();
      const info=await request('/v1/integrations/a2a/preview',{card,endpoint});
      if(requestRevision!==revision)return;
      if(url.value!==info.endpoint)suggested=info.endpoint;
      url.value=info.endpoint;
      result.textContent=I18N.t('integrations.a2a_selected',{version:info.protocol_version,url:info.endpoint})
        +(info.tenant_configured ? ' '+I18N.t('integrations.a2a_tenant') : '');
    }catch(error){
      if(requestRevision===revision)result.textContent=error.message;
    }finally{
      previewButton.disabled=false;
    }
  };
})();
