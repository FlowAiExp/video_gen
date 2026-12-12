/* FlowAI Commercial Design Studio V3 — Minimalist Borderless Gallery Split-Pane (商品套图 & 亚马逊 A+) */
(function () {
  if (window.DesignStudio) return;

  const REGEN_QUICK_CHIPS = ['主体放大居中', '背景更干净', '光影更暖更自然', '文字更精简', '严格还原细节'];
  const REWRITE_QUICK_CHIPS = ['更极简高级', '突出材质细节', '精简图上文案', '增强真实居家感'];

  const DS = {
    inited: false,
    mode: 'product_set', // 'product_set' | 'aplus'
    view: 'setup',       // 'setup' | 'task'
    catalog: null,
    tasks: [],
    activeTaskId: null,
    activeTask: null,
    historyScope: 'all',
    pollTimer: null,
    pasteBound: false,
    submitting: false,
    aiWriting: false,
    // Setup form state (quiet minimalist defaults)
    images: [],          // [{asset_id, url, name}] max 5, slot 0 = 主视觉
    productName: '',
    sellingPoints: '',
    desiredEffect: '整体感觉简约清爽；色调跟随产品主色；所有图片都不要出现其他品牌、价格或促销字样。',
    planSet: { white_bg: 1, selling_point: 2, scene: 2, closeup: 0, white_bg_closeup: 0 },
    planAplus: {
      hero_banner: 1, core_features: 1, usage_scene: 1, lifestyle_mood: 1, usage_tips: 1,
      model_compare: 0, competitor_compare: 0, spec_table: 0, install_steps: 0,
      brand_story: 0, brand_endorsement: 0, exploded_view: 0, macro_detail: 0, whats_in_box: 0, material_craft: 0,
    },
    tierOpen: { basic: true, needs_info: false, needs_assets: false },
    settingsOpen: false,
    site: 'US',
    language: '英文',
    imageModelCode: '',
    quality: 'high',
    aspectRatio: '1:1',
    resolution: '1K',
    aplusSpec: '970x600',
    executionMode: 'fast', // 'fast' | 'fine'
    // Stage interactive state
    editingUnderstand: false,
    understandDraft: null,
    promptFilter: 'all',
    promptsDraft: [],
    rewriteOpenIdx: null,
    rewriteNote: '',
    rewriteBusyIdx: null,
    regenOpenId: null,
    regenNote: '',
    regenBusyId: null,
    abandonArmed: false,
    abandonTimer: null,
    // Result preview modes
    resultViewMode: 'grid', // 'grid' | 'simulate'
    simGalleryIdx: 0,
    lightboxItemId: null,
    lightboxCompare: false,
    // Library picker cache
    libAssets: [],
    libProducts: [],
    libTab: 'sku',
  };

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function notify(msg) {
    if (typeof window.toast === 'function') { window.toast(msg); return; }
    const t = document.getElementById('toast');
    if (t) {
      t.textContent = msg;
      t.style.display = 'block';
      clearTimeout(t._dst);
      t._dst = setTimeout(() => { t.style.display = 'none'; }, 3200);
    }
  }

  async function req(url, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    if (opts.body && !(opts.body instanceof FormData) && !headers['Content-Type']) {
      headers['Content-Type'] = 'application/json';
    }
    const res = await fetch(url, Object.assign({ credentials: 'same-origin' }, opts, { headers }));
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try { const j = await res.json(); msg = j.detail || j.message || msg; } catch (_) {}
      throw new Error(msg);
    }
    return res.json();
  }

  function curPlan() {
    return DS.mode === 'aplus' ? DS.planAplus : DS.planSet;
  }

  function curPlanTotal() {
    return Object.values(curPlan()).reduce((acc, v) => acc + (Number(v) || 0), 0);
  }

  function siteLabel(code) {
    const s = (DS.catalog?.sites || []).find(x => x.id === code);
    return s ? s.label : code;
  }

  function modelShortLabel(code) {
    const ms = DS.catalog?.image_models || [];
    const hit = ms.find(x => x.code === code) || ms[0];
    if (!hit) return '视觉旗舰引擎';
    return hit.label.split('（')[0];
  }

  function qualityLabel(q) {
    return { standard: '标准', high: '高清', ultra: '精修' }[q] || '高清';
  }

  function aplusSpecLabel(id) {
    const p = (DS.catalog?.aplus_presets || []).find(x => x.id === id);
    return p ? p.label : '970×600';
  }

  function settingsSummaryLine() {
    const parts = [
      siteLabel(DS.site),
      DS.language,
      modelShortLabel(DS.imageModelCode),
      qualityLabel(DS.quality),
    ];
    if (DS.mode === 'aplus') {
      parts.push(aplusSpecLabel(DS.aplusSpec));
    } else {
      parts.push(DS.aspectRatio, DS.resolution);
    }
    parts.push(DS.executionMode === 'fine' ? '精调' : '智能直出');
    return parts.join(' · ');
  }

  // ==================== LIFECYCLE & GLOBAL PASTE ====================
  function bindGlobalPaste() {
    if (DS.pasteBound) return;
    DS.pasteBound = true;
    document.addEventListener('paste', async (e) => {
      const pageEl = document.getElementById('page-design');
      if (!pageEl || !pageEl.classList.contains('active') || DS.view !== 'setup') return;
      const items = Array.from((e.clipboardData && e.clipboardData.items) || []);
      const imgFiles = items.filter(it => it.type && it.type.startsWith('image/')).map(it => it.getAsFile()).filter(Boolean);
      if (imgFiles.length) {
        e.preventDefault();
        await uploadFiles(imgFiles);
      }
    });
  }

  async function init(targetMode) {
    if (targetMode === 'aplus' || targetMode === 'product_set') {
      DS.mode = targetMode;
    }
    bindGlobalPaste();
    if (!DS.catalog) {
      try {
        DS.catalog = await req('/api/v1/design/catalog');
        if (!DS.imageModelCode && DS.catalog.image_models && DS.catalog.image_models.length) {
          DS.imageModelCode = DS.catalog.image_models[0].code;
        }
      } catch (e) {
        notify('加载作图目录失败：' + e.message);
        return;
      }
    }
    DS.inited = true;
    await refreshTaskList(true);
    render();
    startPollIfNeeded();
  }

  async function refreshTaskList(autoResetModeMismatch = false) {
    try {
      const data = await req(`/api/v1/design/tasks?design_mode=${DS.mode}&limit=30`);
      DS.tasks = data.items || [];
      if (autoResetModeMismatch && DS.activeTask && DS.activeTask.design_mode !== DS.mode) {
        DS.activeTaskId = null;
        DS.activeTask = null;
        DS.view = 'setup';
      }
    } catch (_) {}
  }

  async function openTask(taskId) {
    document.getElementById('dsHistoryDrawer')?.classList.remove('open');
    try {
      const t = await req(`/api/v1/design/tasks/${taskId}`);
      DS.activeTaskId = t.id;
      DS.activeTask = t;
      DS.mode = t.design_mode;
      DS.view = 'task';
      DS.editingUnderstand = false;
      DS.rewriteOpenIdx = null;
      DS.regenOpenId = null;
      DS.abandonArmed = false;
      DS.resultViewMode = 'grid';
      DS.simGalleryIdx = 0;
      syncDraftsFromTask(t);
      syncSidebarHighlight();
      render();
      startPollIfNeeded();
    } catch (e) {
      notify('加载任务失败：' + e.message);
    }
  }

  function syncDraftsFromTask(t) {
    const u = t.understanding || {};
    DS.understandDraft = {
      product_identification: u.product_identification || '',
      core_selling_points: [...(u.core_selling_points || [])],
      target_audience: [...(u.target_audience || [])],
      usage_scenarios: [...(u.usage_scenarios || [])],
      visual_compliance_notes: [...(u.visual_compliance_notes || [])],
    };
    const pItems = (t.prompts && t.prompts.items) || [];
    DS.promptsDraft = pItems.map(it => Object.assign({}, it));
  }

  function startPollIfNeeded() {
    clearInterval(DS.pollTimer);
    DS.pollTimer = null;
    if (!DS.activeTaskId || !DS.activeTask) return;
    const st = DS.activeTask.ui_stage;
    if (['understanding', 'prompting', 'generating'].includes(st)) {
      DS.pollTimer = setInterval(async () => {
        const pageEl = document.getElementById('page-design');
        if (!pageEl || !pageEl.classList.contains('active')) return;
        if (!DS.activeTaskId) return;
        try {
          const fresh = await req(`/api/v1/design/tasks/${DS.activeTaskId}`);
          const prevStage = DS.activeTask?.ui_stage;
          DS.activeTask = fresh;
          if (prevStage !== fresh.ui_stage) {
            syncDraftsFromTask(fresh);
            await refreshTaskList(false);
          }
          render();
          if (!['understanding', 'prompting', 'generating'].includes(fresh.ui_stage)) {
            clearInterval(DS.pollTimer);
            DS.pollTimer = null;
          }
        } catch (_) {}
      }, 2600);
    }
  }

  function syncSidebarHighlight() {
    const ps = document.getElementById('navDesignProductSet');
    const ap = document.getElementById('navDesignAplus');
    const isDesignPage = document.getElementById('page-design')?.classList.contains('active');
    if (ps) ps.classList.toggle('active', Boolean(isDesignPage && DS.mode === 'product_set'));
    if (ap) ap.classList.toggle('active', Boolean(isDesignPage && DS.mode === 'aplus'));
    const grp = document.getElementById('treeGrpDesign');
    if (grp) grp.classList.toggle('has-active', Boolean(isDesignPage));
  }

  async function switchMode(m) {
    DS.mode = m === 'aplus' ? 'aplus' : 'product_set';
    DS.view = 'setup';
    DS.activeTaskId = null;
    DS.activeTask = null;
    DS.regenOpenId = null;
    DS.rewriteOpenIdx = null;
    clearInterval(DS.pollTimer);
    DS.pollTimer = null;
    syncSidebarHighlight();
    await refreshTaskList(false);
    render();
  }

  function startNewTask() {
    DS.view = 'setup';
    DS.activeTaskId = null;
    DS.activeTask = null;
    DS.regenOpenId = null;
    DS.rewriteOpenIdx = null;
    clearInterval(DS.pollTimer);
    DS.pollTimer = null;
    render();
  }

  function makeAnotherFromTask() {
    const t = DS.activeTask;
    if (t && t.config) {
      DS.mode = t.design_mode || DS.mode;
      DS.productName = t.config.product_name || '';
      DS.sellingPoints = t.config.selling_points || '';
      DS.desiredEffect = t.config.desired_effect || DS.desiredEffect;
      DS.site = t.config.site || 'US';
      DS.language = t.config.language || '英文';
      DS.quality = t.config.quality || 'high';
      DS.aspectRatio = t.config.aspect_ratio || '1:1';
      DS.resolution = t.config.resolution || '1K';
      DS.aplusSpec = t.config.aplus_spec || '970x600';
      DS.executionMode = t.config.execution_mode || 'fast';
      if (t.config.image_model_code) DS.imageModelCode = t.config.image_model_code;
      if (t.config.output_plan) {
        if (DS.mode === 'aplus') {
          Object.keys(DS.planAplus).forEach(k => { DS.planAplus[k] = Number(t.config.output_plan[k] || 0); });
        } else {
          Object.keys(DS.planSet).forEach(k => { DS.planSet[k] = Number(t.config.output_plan[k] || 0); });
        }
      }
      if (Array.isArray(t.ref_images) && t.ref_images.length) {
        DS.images = t.ref_images.map(r => ({ asset_id: r.asset_id, url: r.url, name: r.name }));
      }
    }
    startNewTask();
    notify('已带入上次参数与商品图，微调后即可生成新版');
  }

  // ==================== IMAGE UPLOAD & LIBRARY PICKER ====================
  async function uploadFiles(fileList) {
    const files = Array.from(fileList || []).filter(f => f && f.type && f.type.startsWith('image/'));
    if (!files.length) { notify('请选择 JPG / PNG / WEBP 图片'); return; }
    let added = 0;
    for (const f of files) {
      if (DS.images.length >= 5) { notify('最多上传 5 张商品图'); break; }
      if (f.size > 10 * 1024 * 1024) { notify(`${f.name} 超过 10MB`); continue; }
      const fd = new FormData();
      fd.append('file', f);
      fd.append('category', 'product');
      try {
        const up = await req('/api/v1/uploads', { method: 'POST', body: fd });
        DS.images.push({ asset_id: up.asset_id, url: up.url, name: up.name || f.name });
        added++;
      } catch (e) {
        notify('上传失败：' + e.message);
      }
    }
    if (added) {
      notify(`已上传 ${added} 张商品参考图`);
      render();
    }
  }

  function makePrimaryImage(idx) {
    if (idx <= 0 || idx >= DS.images.length) return;
    const [picked] = DS.images.splice(idx, 1);
    DS.images.unshift(picked);
    notify('已设为主视觉参考图');
    render();
  }

  function removeImage(idx) {
    DS.images.splice(idx, 1);
    render();
  }

  async function openLibPicker(tab = 'sku') {
    DS.libTab = tab;
    const modal = document.getElementById('dsLibPickerModal');
    if (!modal) return;
    modal.classList.add('open');
    document.getElementById('dsLibPickerBody').innerHTML = '<div style="padding:36px;text-align:center;color:var(--text-muted);">正在加载企业素材与商品 SKU 库...</div>';
    try {
      const [aRes, pRes] = await Promise.all([req('/api/v1/assets?limit=200'), req('/api/v1/products')]);
      DS.libAssets = (aRes.items || []).filter(a => a.kind === 'image');
      DS.libProducts = pRes.items || [];
      renderLibPicker();
    } catch (e) {
      document.getElementById('dsLibPickerBody').innerHTML = `<div style="padding:20px;color:#be123c;">加载失败：${esc(e.message)}</div>`;
    }
  }

  function renderLibPicker() {
    const body = document.getElementById('dsLibPickerBody');
    if (!body) return;
    const pickedIds = new Set(DS.images.map(x => x.asset_id));
    const tabHtml = `
      <div class="tab-bar" style="margin-bottom:12px;">
        <button type="button" class="tab-btn ${DS.libTab==='sku'?'active':''}" onclick="DesignStudio.setLibTab('sku')">商品 SKU 库一键带入（${DS.libProducts.length}）</button>
        <button type="button" class="tab-btn ${DS.libTab==='media'?'active':''}" onclick="DesignStudio.setLibTab('media')">图片素材库选图（${DS.libAssets.length}）</button>
      </div>`;

    if (DS.libTab === 'sku') {
      const cards = DS.libProducts.length
        ? `<div class="sku-pick-grid">${DS.libProducts.map(p => {
            const imgs = (p.image_asset_ids || []);
            const thumb = imgs.length ? `/api/v1/assets/${imgs[0]}/content` : '';
            return `
              <button type="button" class="sku-pick-card" onclick="DesignStudio.applySku('${esc(p.id)}')">
                <div class="sku-pick-thumb">${thumb ? `<img src="${thumb}" />` : 'SKU'}<span class="sku-pick-cnt">${imgs.length}图</span></div>
                <div class="sku-pick-info">
                  <div class="sku-pick-name">${esc(p.name)}</div>
                  <div class="sku-pick-detail">${esc(p.selling_points || p.description || '点击带入商品图、名称与卖点')}</div>
                </div>
              </button>`;
          }).join('')}</div>`
        : '<div style="text-align:center;padding:28px;color:var(--text-muted);">SKU 库暂无商品，可切换至图片素材库或直接上传。</div>';
      body.innerHTML = tabHtml + cards;
      return;
    }

    const grid = DS.libAssets.length
      ? `<div class="lib-pick-grid" style="max-height:360px;">${DS.libAssets.map(a => `
          <div class="lib-pick-item ${pickedIds.has(a.id)?'picked':''}" onclick="DesignStudio.toggleLibAsset('${esc(a.id)}')">
            <img src="${a.url}" loading="lazy" />
            <div style="padding:4px 6px;font-size:10.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(a.title || a.filename)}</div>
            ${pickedIds.has(a.id)?'<span class="badge b-primary" style="position:absolute;top:4px;right:4px;padding:1px 5px;">✓</span>':''}
          </div>`).join('')}</div>`
      : '<div style="text-align:center;padding:28px;color:var(--text-muted);">素材库暂无图片。</div>';
    body.innerHTML = tabHtml + grid + `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-top:12px;padding-top:10px;border-top:1px solid var(--border);">
        <span style="font-size:12px;color:var(--text-sub);">已选 <b>${DS.images.length} / 5</b> 张（第一张自动为主视觉）</span>
        <button type="button" class="btn btn-primary btn-sm" onclick="document.getElementById('dsLibPickerModal').classList.remove('open')">完成</button>
      </div>`;
  }

  function toggleLibAsset(aid) {
    const a = DS.libAssets.find(x => x.id === aid);
    if (!a) return;
    const idx = DS.images.findIndex(x => x.asset_id === aid);
    if (idx >= 0) DS.images.splice(idx, 1);
    else if (DS.images.length < 5) DS.images.push({ asset_id: a.id, url: a.url, name: a.title || a.filename });
    else notify('最多选择 5 张商品图');
    renderLibPicker();
    render();
  }

  function applySku(skuId) {
    const p = DS.libProducts.find(x => x.id === skuId);
    if (!p) return;
    DS.productName = p.name || DS.productName;
    const pts = [p.selling_points, p.description, p.dimensions ? `尺寸规格：${p.dimensions}` : ''].filter(Boolean).join('\n');
    if (pts) DS.sellingPoints = pts;
    const aids = (p.image_asset_ids || []).slice(0, 5);
    if (aids.length) {
      DS.images = aids.map((id, i) => ({ asset_id: id, url: `/api/v1/assets/${id}/content`, name: `${p.name}_${i + 1}` }));
    }
    document.getElementById('dsLibPickerModal')?.classList.remove('open');
    notify(`已带入「${p.name}」（${DS.images.length} 张图）`);
    render();
  }

  function stepCount(key, delta) {
    const plan = curPlan();
    const meta = DS.mode === 'aplus'
      ? (DS.catalog?.aplus_tiers || []).flatMap(t => t.modules).find(m => m.key === key)
      : (DS.catalog?.product_set_slots || []).find(s => s.key === key);
    const maxC = meta ? meta.max_count : 4;
    const cur = Number(plan[key] || 0);
    const next = Math.max(0, Math.min(maxC, cur + delta));
    if (delta > 0 && curPlanTotal() >= 12) {
      notify('单次最多生成 12 张素材');
      return;
    }
    plan[key] = next;
    render();
  }

  // ==================== API WORKFLOW ACTIONS ====================
  async function aiWritePoints() {
    if (DS.aiWriting) return;
    if (!DS.images.length && !DS.productName.trim()) {
      notify('请先上传至少 1 张商品图或填写产品名称');
      document.getElementById('dsProdNameInput')?.focus();
      return;
    }
    DS.aiWriting = true;
    render();
    try {
      const res = await req('/api/v1/design/ai-write-points', {
        method: 'POST',
        body: JSON.stringify({
          design_mode: DS.mode,
          image_asset_ids: DS.images.map(x => x.asset_id),
          product_name: DS.productName,
          site: DS.site,
          language: DS.language,
        }),
      });
      if (res.text) {
        DS.sellingPoints = res.text;
        notify('AI 已提炼核心卖点大纲');
      }
    } catch (e) {
      notify('AI 帮写失败：' + e.message);
    } finally {
      DS.aiWriting = false;
      render();
    }
  }

  async function submitCreateTask() {
    if (DS.submitting) return;
    if (!DS.images.length) { notify('请先上传至少 1 张商品图'); return; }
    if (!DS.productName.trim()) {
      notify('请先填写产品名称');
      document.getElementById('dsProdNameInput')?.focus();
      return;
    }
    const total = curPlanTotal();
    if (total <= 0) { notify('输出清单至少需要 1 张素材'); return; }

    DS.submitting = true;
    render();
    try {
      const idem = 'ds-' + Date.now() + '-' + Math.random().toString(36).slice(2, 8);
      const t = await req('/api/v1/design/tasks', {
        method: 'POST',
        headers: { 'Idempotency-Key': idem },
        body: JSON.stringify({
          design_mode: DS.mode,
          image_asset_ids: DS.images.map(x => x.asset_id),
          product_name: DS.productName.trim(),
          selling_points: DS.sellingPoints.trim(),
          desired_effect: DS.desiredEffect.trim(),
          output_plan: curPlan(),
          site: DS.site,
          language: DS.language,
          image_model_code: DS.imageModelCode,
          quality: DS.quality,
          aspect_ratio: DS.aspectRatio,
          resolution: DS.resolution,
          aplus_spec: DS.aplusSpec,
          execution_mode: DS.executionMode,
        }),
      });
      DS.activeTaskId = t.id;
      DS.activeTask = t;
      DS.view = 'task';
      DS.editingUnderstand = false;
      DS.resultViewMode = 'grid';
      DS.simGalleryIdx = 0;
      syncDraftsFromTask(t);
      await refreshTaskList(false);
      notify(DS.executionMode === 'fine' ? '任务已创建，正在拆解商品卖点...' : '已启动生成，正在理解商品并逐张出图...');
      startPollIfNeeded();
    } catch (e) {
      notify('提交失败：' + e.message);
    } finally {
      DS.submitting = false;
      render();
    }
  }

  async function confirmUnderstanding() {
    if (!DS.activeTaskId) return;
    try {
      const t = await req(`/api/v1/design/tasks/${DS.activeTaskId}/confirm-understanding`, {
        method: 'POST',
        body: JSON.stringify(DS.understandDraft || {}),
      });
      DS.activeTask = t;
      DS.editingUnderstand = false;
      syncDraftsFromTask(t);
      notify('卖点已确认，正在撰写提示词...');
      render();
      startPollIfNeeded();
    } catch (e) {
      notify('确认失败：' + e.message);
    }
  }

  function openRewriteBar(idx) {
    DS.rewriteOpenIdx = DS.rewriteOpenIdx === idx ? null : idx;
    DS.rewriteNote = '';
    render();
    if (DS.rewriteOpenIdx !== null) {
      setTimeout(() => document.getElementById(`dsRwInput_${idx}`)?.focus(), 60);
    }
  }

  async function submitRewritePrompt(idx) {
    const it = DS.promptsDraft[idx];
    if (!it || !DS.activeTaskId || DS.rewriteBusyIdx !== null) return;
    const note = (DS.rewriteNote || '').trim() || '画面更极简高级，主体突出，图上文字精炼';
    DS.rewriteBusyIdx = idx;
    render();
    try {
      const res = await req(`/api/v1/design/tasks/${DS.activeTaskId}/ai-rewrite-prompt`, {
        method: 'POST',
        body: JSON.stringify({
          item_id: it.id,
          slot_label: it.slot_label,
          current_prompt: it.prompt,
          instruction: note,
        }),
      });
      it.prompt = res.prompt;
      it.modified = true;
      DS.rewriteOpenIdx = null;
      DS.rewriteNote = '';
      notify(`#${it.index} 提示词已改写`);
    } catch (e) {
      notify('AI 帮改失败：' + e.message);
    } finally {
      DS.rewriteBusyIdx = null;
      render();
    }
  }

  function addCustomPromptItem() {
    if (DS.promptsDraft.length >= 12) { notify('最多支持 12 条提示词'); return; }
    const isAplus = DS.mode === 'aplus';
    const nextIdx = DS.promptsDraft.length + 1;
    DS.promptsDraft.push({
      id: `item_custom_${Date.now()}`,
      index: nextIdx,
      slot_key: isAplus ? 'usage_scene' : 'scene',
      slot_label: isAplus ? '使用场景图' : '场景图',
      tier: 'basic',
      enabled: true,
      modified: true,
      focus_theme: '自定义补充图',
      layout_note: '商业简约场景构图',
      copy_lines: [],
      prompt: `Commercial lifestyle photography for ${DS.activeTask?.config?.product_name || 'the product'}. Strictly preserve Reference 1 hero product appearance, color, and details. Clean natural daylight, zero watermark.`,
      original_prompt: '',
    });
    render();
  }

  async function confirmPrompts() {
    if (!DS.activeTaskId) return;
    const enabled = DS.promptsDraft.filter(x => x.enabled);
    if (!enabled.length) { notify('请至少保留 1 条提示词'); return; }
    try {
      const t = await req(`/api/v1/design/tasks/${DS.activeTaskId}/confirm-prompts`, {
        method: 'POST',
        body: JSON.stringify({ items: DS.promptsDraft }),
      });
      DS.activeTask = t;
      DS.rewriteOpenIdx = null;
      notify(`已提交 ${enabled.length} 张素材至云端生图...`);
      render();
      startPollIfNeeded();
    } catch (e) {
      notify('提交失败：' + e.message);
    }
  }

  async function clickAbandonTask() {
    if (!DS.activeTaskId) return;
    if (!DS.abandonArmed) {
      DS.abandonArmed = true;
      clearTimeout(DS.abandonTimer);
      DS.abandonTimer = setTimeout(() => { DS.abandonArmed = false; render(); }, 3500);
      render();
      return;
    }
    clearTimeout(DS.abandonTimer);
    DS.abandonArmed = false;
    try {
      await req(`/api/v1/design/tasks/${DS.activeTaskId}/abandon`, { method: 'POST' });
      clearInterval(DS.pollTimer);
      DS.pollTimer = null;
      DS.activeTaskId = null;
      DS.activeTask = null;
      DS.view = 'setup';
      await refreshTaskList(false);
      notify('已放弃任务');
      render();
    } catch (e) {
      notify('操作失败：' + e.message);
    }
  }

  function openRegenBar(itemId) {
    if (DS.regenBusyId) return;
    DS.regenOpenId = DS.regenOpenId === itemId ? null : itemId;
    DS.regenNote = '';
    render();
    if (DS.regenOpenId) {
      setTimeout(() => document.getElementById(`dsRgInput_${itemId}`)?.focus(), 60);
    }
  }

  async function submitRegenerateItem(itemId) {
    if (!DS.activeTaskId || DS.regenBusyId) return;
    const item = ((DS.activeTask?.generation?.items) || []).find(x => x.id === itemId);
    const note = (DS.regenNote || '').trim();
    DS.regenOpenId = null;
    DS.regenBusyId = itemId;
    render();
    notify(`正在重绘「${item?.slot_label || ''}」...`);
    try {
      const res = await req(`/api/v1/design/tasks/${DS.activeTaskId}/items/${itemId}/regenerate`, {
        method: 'POST',
        body: JSON.stringify({ custom_note: note }),
      });
      DS.activeTask = await req(`/api/v1/design/tasks/${DS.activeTaskId}`);
      DS.regenNote = '';
      notify(`已更新至 v${res.item.version}`);
      if (DS.lightboxItemId === itemId) openLightbox(itemId);
    } catch (e) {
      notify('重绘失败：' + e.message);
    } finally {
      DS.regenBusyId = null;
      render();
    }
  }

  async function toggleExcludeItem(itemId, excluded) {
    if (!DS.activeTaskId) return;
    try {
      await req(`/api/v1/design/tasks/${DS.activeTaskId}/items/${itemId}`, {
        method: 'PATCH',
        body: JSON.stringify({ excluded }),
      });
      const items = DS.activeTask?.generation?.items || [];
      const hit = items.find(x => x.id === itemId);
      if (hit) hit.excluded = excluded;
      notify(excluded ? '已跳过该张（导出 ZIP 时不打包）' : '已恢复保留该张');
      render();
    } catch (e) {
      notify('更新失败：' + e.message);
    }
  }

  function exportZip() {
    if (!DS.activeTaskId) return;
    window.open(`/api/v1/design/tasks/${DS.activeTaskId}/export-zip`, '_blank');
  }

  function setHistoryScope(scope) {
    DS.historyScope = scope === 'mine' ? 'mine' : 'all';
    openHistoryDrawer();
  }

  function openHistoryDrawer() {
    const drawer = document.getElementById('dsHistoryDrawer');
    const body = document.getElementById('dsHistoryDrawerBody');
    if (!drawer || !body) return;
    const isAplus = DS.mode === 'aplus';
    const me = window.__flowaiMe || null;
    const isPersonal = Boolean(me && me.org_type === 'personal');
    const scope = isPersonal ? 'all' : DS.historyScope;
    const list = DS.tasks.filter(t => {
      if (scope === 'mine' && me && t.created_by && t.created_by !== me.id) return false;
      return true;
    });
    const scopeBar = !isPersonal ? `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
        <span style="font-size:12px;color:var(--text-muted);">共 ${list.length} 条记录</span>
        <div class="scope-seg">
          <button type="button" class="scope-seg-btn ${scope === 'all' ? 'active' : ''}" onclick="DesignStudio.setHistoryScope('all')">全部</button>
          <button type="button" class="scope-seg-btn ${scope === 'mine' ? 'active' : ''}" onclick="DesignStudio.setHistoryScope('mine')">只看我的</button>
        </div>
      </div>` : '';
    if (!list.length) {
      body.innerHTML = `${scopeBar}<div style="padding:48px 16px;text-align:center;color:var(--text-muted);font-size:13px;">暂无${isAplus ? '亚马逊 A+' : '商品套图'}历史记录</div>`;
    } else {
      body.innerHTML = `${scopeBar}<div style="display:flex;flex-direction:column;gap:8px;">${list.map(t => `
        <button type="button" class="ds-hist-row ${DS.activeTaskId===t.id?'active':''}" onclick="DesignStudio.openTask('${t.id}')">
          <div class="ds-hist-thumb">${t.cover_url ? `<img src="${t.cover_url}" loading="lazy" />` : '<span>图</span>'}</div>
          <div style="flex:1;min-width:0;text-align:left;">
            <div style="font-size:13px;font-weight:700;color:var(--text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(t.name)}</div>
            <div style="font-size:11.2px;color:var(--text-muted);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(t.spec_summary)}${(!isPersonal && t.creator_name) ? ' · ' + esc(t.creator_name) : ''}</div>
          </div>
          <span class="ds-hist-st ${t.status}">${stageLabelZh(t.ui_stage)}</span>
        </button>`).join('')}</div>`;
    }
    drawer.classList.add('open');
  }

  function openInspectDrawer() {
    const t = DS.activeTask;
    if (!t) return;
    const drawer = document.getElementById('dsInspectDrawer');
    const body = document.getElementById('dsInspectDrawerBody');
    if (!drawer || !body) return;
    const u = t.understanding || {};
    const pItems = (t.prompts && t.prompts.items) || [];
    const secList = (arr) => (arr || []).length
      ? `<ul style="margin:4px 0 0 16px;padding:0;font-size:12px;color:var(--text-sub);line-height:1.6;">${arr.map(x => `<li>${esc(x)}</li>`).join('')}</ul>`
      : '<div style="font-size:12px;color:var(--text-muted);">-</div>';
    body.innerHTML = `
      <div style="margin-bottom:16px;">
        <div style="font-size:13px;font-weight:800;color:var(--primary);margin-bottom:8px;">产品理解 · v${u.version || 1}</div>
        <div class="ds-drawer-block"><b>产品识别</b><div style="font-size:12px;color:var(--text-sub);margin-top:3px;">${esc(u.product_identification || '-')}</div></div>
        <div class="ds-drawer-block"><b>核心卖点</b>${secList(u.core_selling_points)}</div>
        <div class="ds-drawer-block"><b>目标人群</b>${secList(u.target_audience)}</div>
        <div class="ds-drawer-block"><b>使用场景</b>${secList(u.usage_scenarios)}</div>
        <div class="ds-drawer-block"><b>视觉与合规要点</b>${secList(u.visual_compliance_notes)}</div>
      </div>
      <div>
        <div style="font-size:13px;font-weight:800;color:var(--primary);margin-bottom:8px;">逐条生图提示词（${pItems.length} 条）</div>
        ${pItems.map(it => `
          <div class="ds-drawer-block">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">
              <b>#${it.index} · ${esc(it.slot_label)}</b>
              <span style="font-size:11px;color:var(--text-muted);">${it.enabled!==false?'已启用':'已跳过'}</span>
            </div>
            <div style="font-size:11.5px;color:var(--text-sub);line-height:1.55;white-space:pre-wrap;">${esc(it.prompt)}</div>
          </div>`).join('')}
      </div>`;
    drawer.classList.add('open');
  }

  function openLightbox(itemId) {
    const it = ((DS.activeTask?.generation?.items) || []).find(x => x.id === itemId);
    if (!it || !it.url) return;
    DS.lightboxItemId = itemId;
    const modal = document.getElementById('dsLightbox');
    if (!modal) return;
    const refUrl = ((DS.activeTask?.ref_images || [])[0] || {}).url || '';
    document.getElementById('dsLightboxTitle').textContent = `#${it.index} · ${it.slot_label} · ${it.width}×${it.height}px · v${it.version || 1}`;
    document.getElementById('dsLightboxImg').src = it.url;
    const refImg = document.getElementById('dsLightboxRefImg');
    if (refImg) refImg.src = refUrl;
    const cmpBtn = document.getElementById('dsLightboxCompareBtn');
    if (cmpBtn) {
      cmpBtn.style.display = refUrl ? 'inline-flex' : 'none';
      cmpBtn.classList.toggle('active', DS.lightboxCompare);
    }
    const stage = document.getElementById('dsLightboxStage');
    if (stage) stage.classList.toggle('comparing', Boolean(DS.lightboxCompare && refUrl));
    const lbPrompt = document.getElementById('dsLightboxPrompt');
    if (lbPrompt) {
      const pTxt = String(it.prompt || '').trim();
      lbPrompt.textContent = pTxt;
      lbPrompt.style.display = pTxt ? '' : 'none';
    }
    const dl = document.getElementById('dsLightboxDownload');
    dl.href = it.url;
    dl.setAttribute('download', `${String(it.index).padStart(2,'0')}_${it.slot_label}_${it.width}x${it.height}.png`);
    modal.classList.add('open');
  }

  function toggleLightboxCompare() {
    DS.lightboxCompare = !DS.lightboxCompare;
    if (DS.lightboxItemId) openLightbox(DS.lightboxItemId);
  }

  function regenFromLightbox() {
    const id = DS.lightboxItemId;
    if (!id) return;
    document.getElementById('dsLightbox')?.classList.remove('open');
    DS.resultViewMode = 'grid';
    openRegenBar(id);
    setTimeout(() => document.getElementById(`dsCard_${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 80);
  }

  function stageLabelZh(st) {
    return {
      understanding: '理解中',
      wait_understand: '待确认卖点',
      prompting: '写提示词中',
      wait_prompts: '待确认提示词',
      generating: '生成中',
      completed: '已完成',
      failed: '失败',
      cancelled: '已放弃',
    }[st] || st;
  }

  // ==================== RENDERERS (SERENE MINIMALIST SPLIT-PANE) ====================
  function renderTopBar() {
    const isAplus = DS.mode === 'aplus';
    const hasTask = DS.view === 'task' && DS.activeTask;
    return `
      <div class="ds-topbar">
        <div class="ds-topbar-l">
          <span class="ds-page-title">${isAplus ? '亚马逊 A+' : '商品套图'}</span>
        </div>
        <div class="ds-topbar-r">
          ${hasTask ? `<button type="button" class="ds-ghost-btn" onclick="DesignStudio.openInspectDrawer()">查看理解与提示词</button>` : ''}
          <button type="button" class="ds-ghost-btn" onclick="DesignStudio.openHistoryDrawer()">历史任务${DS.tasks.length ? ` (${DS.tasks.length})` : ''}</button>
          ${hasTask ? `<button type="button" class="ds-dark-btn sm" onclick="DesignStudio.startNewTask()">+ 新建任务</button>` : ''}
        </div>
      </div>`;
  }

  function renderSetupLeftForm() {
    const isAplus = DS.mode === 'aplus';
    const total = curPlanTotal();
    const cat = DS.catalog || {};

    // Output Plan: Ultra-clean borderless rows with quiet − 1 + steppers
    let outputPlanHtml = '';
    if (!isAplus) {
      outputPlanHtml = (cat.product_set_slots || []).map(s => {
        const val = Number(DS.planSet[s.key] || 0);
        return `
          <div class="ds-plan-row">
            <span class="ds-plan-lbl ${val>0?'on':''}">${esc(s.label)}</span>
            <div class="ds-step-clean">
              <button type="button" onclick="DesignStudio.stepCount('${s.key}',-1)" ${val<=0?'disabled':''}>−</button>
              <span>${val}</span>
              <button type="button" onclick="DesignStudio.stepCount('${s.key}',1)" ${val>=s.max_count?'disabled':''}>+</button>
            </div>
          </div>`;
      }).join('');
    } else {
      outputPlanHtml = (cat.aplus_tiers || []).map(tier => {
        const tierSum = tier.modules.reduce((acc, m) => acc + Number(DS.planAplus[m.key] || 0), 0);
        const isOpen = Boolean(DS.tierOpen[tier.tier]);
        const needWarn = tier.hint && tierSum > 0;
        return `
          <div class="ds-tier-clean">
            <button type="button" class="ds-tier-clean-head" onclick="DesignStudio.toggleTier('${tier.tier}')">
              <span>${esc(tier.label)}${tierSum > 0 ? `<span class="ds-tier-sum"> · ${tierSum}</span>` : ''}</span>
              <span class="ds-tier-arrow">${isOpen ? '收起' : '展开'}</span>
            </button>
            ${needWarn ? `<div class="ds-tier-hint">${esc(tier.hint)}</div>` : ''}
            ${isOpen ? `<div class="ds-tier-list">${tier.modules.map(m => {
              const val = Number(DS.planAplus[m.key] || 0);
              return `
                <div class="ds-plan-row compact">
                  <span class="ds-plan-lbl ${val>0?'on':''}">${esc(m.label)}</span>
                  <div class="ds-step-clean">
                    <button type="button" onclick="DesignStudio.stepCount('${m.key}',-1)" ${val<=0?'disabled':''}>−</button>
                    <span>${val}</span>
                    <button type="button" onclick="DesignStudio.stepCount('${m.key}',1)" ${val>=m.max_count?'disabled':''}>+</button>
                  </div>
                </div>`;
            }).join('')}</div>` : ''}
          </div>`;
      }).join('');
    }

    // Settings accordion (collapsed by default to 1 single calm line!)
    const siteOpts = (cat.sites || []).map(s => `<option value="${s.id}" ${DS.site===s.id?'selected':''}>${esc(s.label)}</option>`).join('');
    const langOpts = (cat.languages || []).map(l => `<option value="${esc(l)}" ${DS.language===l?'selected':''}>${esc(l)}</option>`).join('');
    const modelOpts = (cat.image_models || []).map(m => `<option value="${esc(m.code)}" ${DS.imageModelCode===m.code?'selected':''}>${esc(m.label)}</option>`).join('');
    const specFields = !isAplus
      ? `
        <div>
          <label class="ds-set-lbl">比例</label>
          <select class="ds-soft-input" onchange="DesignStudio.setField('aspectRatio', this.value)">
            ${(cat.product_set_ratios || []).map(r => `<option value="${r.id}" ${DS.aspectRatio===r.id?'selected':''}>${r.label}</option>`).join('')}
          </select>
        </div>
        <div>
          <label class="ds-set-lbl">分辨率</label>
          <select class="ds-soft-input" onchange="DesignStudio.setField('resolution', this.value)">
            ${(cat.resolutions || ['1K','2K','4K']).map(r => `<option value="${r}" ${DS.resolution===r?'selected':''}>${r}</option>`).join('')}
          </select>
        </div>`
      : `
        <div style="grid-column:1 / -1;">
          <label class="ds-set-lbl">亚马逊 A+ 规定像素</label>
          <select class="ds-soft-input" onchange="DesignStudio.setField('aplusSpec', this.value)">
            ${(cat.aplus_presets || []).map(p => `<option value="${p.id}" ${DS.aplusSpec===p.id?'selected':''}>${p.label} · ${esc(p.desc.split('（')[0])}</option>`).join('')}
          </select>
        </div>`;

    return `
      <aside class="ds-left-pane">
        <div class="ds-left-scroll">
          <!-- 1. Product Photos -->
          <div class="ds-block">
            <div class="ds-block-head">
              <span class="ds-block-lbl">产品图 <em class="ds-req">*</em></span>
              <button type="button" class="ds-text-action" onclick="DesignStudio.openLibPicker('sku')">从素材 / SKU 库选</button>
            </div>
            <div class="ds-photo-row"
                 ondragover="event.preventDefault();this.classList.add('dragover')"
                 ondragleave="this.classList.remove('dragover')"
                 ondrop="event.preventDefault();this.classList.remove('dragover');DesignStudio.uploadFiles(event.dataTransfer.files)">
              ${DS.images.map((im, i) => `
                <div class="ds-photo-tile">
                  <img src="${im.url}" alt="" />
                  ${i === 0
                    ? '<span class="ds-photo-main">主图</span>'
                    : `<button type="button" class="ds-photo-setmain" onclick="DesignStudio.makePrimaryImage(${i})">设为主图</button>`}
                  <button type="button" class="ds-photo-del" title="移除" onclick="DesignStudio.removeImage(${i})">×</button>
                </div>`).join('')}
              ${DS.images.length < 5 ? `
                <label class="ds-photo-add" title="上传或拖拽图片，也支持 Ctrl+V 粘贴">
                  <input type="file" accept="image/*" multiple style="display:none;" onchange="DesignStudio.uploadFiles(this.files);this.value=''" />
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
                </label>` : ''}
            </div>
            <div class="ds-muted-hint">已选 ${DS.images.length} / 5 张 · 第一张作为主视觉参考（支持拖拽或 Ctrl+V 粘贴）</div>
          </div>

          <!-- 2. Product Name -->
          <div class="ds-block">
            <div class="ds-block-head"><label class="ds-block-lbl" for="dsProdNameInput">产品名称 <em class="ds-req">*</em></label></div>
            <input type="text" id="dsProdNameInput" class="ds-soft-input" value="${esc(DS.productName)}" placeholder="${isAplus ? '例如：Minimalist Ceramic Aroma Diffuser 陶瓷香薰机' : '例如：Cool Mist Humidifier 2.5L 冷雾加湿器'}" oninput="DesignStudio.setText('productName', this.value)" />
          </div>

          <!-- 3. Selling Points & AI Help Write -->
          <div class="ds-block">
            <div class="ds-block-head">
              <label class="ds-block-lbl" for="dsSpTextarea">商品卖点 &amp; 要求</label>
              <button type="button" class="ds-white-btn" onclick="DesignStudio.aiWritePoints()" ${DS.aiWriting?'disabled':''}>${DS.aiWriting ? '生成中…' : 'AI 帮写'}</button>
            </div>
            <textarea id="dsSpTextarea" class="ds-soft-input ds-soft-ta" rows="5" maxlength="900" placeholder="1. 核心卖点：材质、核心功能与规格参数&#10;2. 适用人群：典型买家与痛点&#10;3. 使用场景：高频使用空间&#10;4. 特殊要求：留空由 AI 看图自动提炼" oninput="DesignStudio.setText('sellingPoints', this.value);const c=document.getElementById('dsSpLen');if(c)c.textContent=this.value.length">${esc(DS.sellingPoints)}</textarea>
            <div class="ds-char-cnt"><span id="dsSpLen">${DS.sellingPoints.length}</span> / 900</div>
          </div>

          <!-- 4. Output Plan -->
          <div class="ds-block">
            <div class="ds-block-head">
              <span class="ds-block-lbl">输出清单</span>
              <span class="ds-muted-cnt">共 ${total} 张</span>
            </div>
            <div class="ds-plan-wrap">${outputPlanHtml}</div>
          </div>

          <!-- 5. Desired Effect -->
          <div class="ds-block">
            <div class="ds-block-head">
              <span class="ds-block-lbl">想要的效果 <span class="ds-opt-tag">可选</span></span>
            </div>
            <textarea class="ds-soft-input ds-soft-ta" rows="2" maxlength="300" oninput="DesignStudio.setText('desiredEffect', this.value);const e=document.getElementById('dsEffLen');if(e)e.textContent=this.value.length">${esc(DS.desiredEffect)}</textarea>
            <div class="ds-char-cnt"><span id="dsEffLen">${DS.desiredEffect.length}</span> / 建议 300</div>
          </div>

          <!-- 6. Quiet 1-Line Collapsible Generation Settings -->
          <div class="ds-settings-quiet">
            <button type="button" class="ds-settings-toggle" onclick="DesignStudio.toggleSettings()">
              <div>
                <div class="ds-block-lbl" style="margin:0;">生成设置</div>
                <div class="ds-settings-sum">${esc(settingsSummaryLine())}</div>
              </div>
              <span class="ds-settings-act">${DS.settingsOpen ? '收起 ⌃' : '展开 ⌄'}</span>
            </button>
            ${DS.settingsOpen ? `
              <div class="ds-settings-drawer">
                <div>
                  <label class="ds-set-lbl">站点</label>
                  <select class="ds-soft-input" onchange="DesignStudio.setSite(this.value)">${siteOpts}</select>
                </div>
                <div>
                  <label class="ds-set-lbl">图上文字语言</label>
                  <select class="ds-soft-input" onchange="DesignStudio.setField('language', this.value)">${langOpts}</select>
                </div>
                <div style="grid-column:1 / -1;">
                  <label class="ds-set-lbl">生图模型</label>
                  <select class="ds-soft-input" onchange="DesignStudio.setField('imageModelCode', this.value)">${modelOpts}</select>
                </div>
                <div>
                  <label class="ds-set-lbl">画质与自检</label>
                  <select class="ds-soft-input" onchange="DesignStudio.setField('quality', this.value)">
                    <option value="standard" ${DS.quality==='standard'?'selected':''}>标准（极速）</option>
                    <option value="high" ${DS.quality==='high'?'selected':''}>高清（推荐 · AI自检）</option>
                    <option value="ultra" ${DS.quality==='ultra'?'selected':''}>精修（最高画质+自愈）</option>
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">执行方式</label>
                  <select class="ds-soft-input" onchange="DesignStudio.setField('executionMode', this.value)">
                    <option value="fast" ${DS.executionMode==='fast'?'selected':''}>智能直出（全自动）</option>
                    <option value="fine" ${DS.executionMode==='fine'?'selected':''}>精调（卖点与提示词两关确认）</option>
                  </select>
                </div>
                ${specFields}
              </div>` : ''}
          </div>
        </div>

        <div class="ds-left-foot">
          <button type="button" class="ds-dark-btn full" onclick="DesignStudio.submitCreateTask()" ${DS.submitting?'disabled':''}>
            ${DS.submitting ? '正在提交…' : `开始生成（共 ${total} 张）`}
          </button>
        </div>
      </aside>`;
  }

  function renderSetupRightShowcase() {
    const isAplus = DS.mode === 'aplus';
    if (!isAplus) {
      const cards = [
        { img: '/assets/design-showcase/set_01_selling.jpg', cap: '01 卖点图' },
        { img: '/assets/design-showcase/set_02_scene1.jpg', cap: '02 场景图' },
        { img: '/assets/design-showcase/set_03_scene2.jpg', cap: '03 场景图' },
        { img: '/assets/design-showcase/set_04_closeup.jpg', cap: '04 特写图' },
      ];
      return `
        <div class="ds-right-pane">
          <div class="ds-showcase-inner">
            <div class="ds-before-strip">
              <img class="ds-before-img" src="/assets/design-showcase/set_input_white.jpg" alt="商品白底原图" />
              <div class="ds-before-meta">
                <div class="ds-before-title">上传 1 张商品白底图</div>
                <div class="ds-before-sub">自动锁定产品造型、材质与主色，整套视觉统一输出</div>
              </div>
            </div>
            <div class="ds-divider-label"><span>AI 生成 ↓</span></div>
            <div class="ds-showcase-grid">
              ${cards.map(c => `
                <figure class="ds-showcase-fig">
                  <div class="ds-showcase-imgbox"><img src="${c.img}" alt="${c.cap}" loading="lazy" /></div>
                  <figcaption>${c.cap}</figcaption>
                </figure>`).join('')}
            </div>
          </div>
        </div>`;
    }

    const banners = [
      { img: '/assets/design-showcase/aplus_01_hero.jpg', cap: '01 首屏主视图 · 970×600 / 1464×600' },
      { img: '/assets/design-showcase/aplus_02_features.jpg', cap: '02 核心卖点展示 · 三列信息模块' },
      { img: '/assets/design-showcase/aplus_03_scene.jpg', cap: '03 使用场景 & 氛围意境 · 无缝详情页拼接' },
    ];
    return `
      <div class="ds-right-pane">
        <div class="ds-showcase-inner aplus">
          <div class="ds-before-strip">
            <img class="ds-before-img" src="/assets/design-showcase/set_input_white.jpg" alt="商品白底原图" />
            <div class="ds-before-meta">
              <div class="ds-before-title">上传 1 张商品实拍图</div>
              <div class="ds-before-sub">严格按亚马逊 A+ 规定像素裁切输出，下载即可直接上传后台</div>
            </div>
          </div>
          <div class="ds-divider-label"><span>AI 生成 ↓</span></div>
          <div class="ds-showcase-aplus-stack">
            ${banners.map(b => `
              <figure class="ds-showcase-fig wide">
                <div class="ds-showcase-imgbox wide"><img src="${b.img}" alt="${b.cap}" loading="lazy" /></div>
                <figcaption>${b.cap}</figcaption>
              </figure>`).join('')}
          </div>
        </div>
      </div>`;
  }

  function renderTaskSplitView() {
    const t = DS.activeTask;
    if (!t) return renderSetupLeftForm() + renderSetupRightShowcase();
    const st = t.ui_stage;
    const isAplus = t.design_mode === 'aplus';

    const step1Cls = st === 'understanding' ? 'active' : (st === 'wait_understand' ? 'paused' : 'done');
    const step2Cls = ['understanding', 'wait_understand'].includes(st) ? '' : (st === 'prompting' ? 'active' : (st === 'wait_prompts' ? 'paused' : 'done'));
    const step3Cls = st === 'generating' ? 'active' : (st === 'completed' ? 'done' : '');

    let leftFooter = '';
    if (st === 'wait_understand') {
      leftFooter = `
        <div style="display:flex;gap:8px;">
          <button type="button" class="ds-white-btn lg ${DS.abandonArmed?'danger':''}" onclick="DesignStudio.clickAbandonTask()">${DS.abandonArmed?'确认放弃？':'放弃'}</button>
          <button type="button" class="ds-dark-btn" style="flex:1;" onclick="DesignStudio.confirmUnderstanding()">确认，撰写提示词 →</button>
        </div>`;
    } else if (st === 'wait_prompts') {
      const enN = DS.promptsDraft.filter(x => x.enabled).length;
      leftFooter = `
        <div style="display:flex;gap:8px;">
          <button type="button" class="ds-white-btn lg ${DS.abandonArmed?'danger':''}" onclick="DesignStudio.clickAbandonTask()">${DS.abandonArmed?'确认放弃？':'放弃'}</button>
          <button type="button" class="ds-dark-btn" style="flex:1;" onclick="DesignStudio.confirmPrompts()">开始生成 (${enN} 张) →</button>
        </div>`;
    } else if (st === 'completed') {
      const activeItems = ((t.generation && t.generation.items) || []).filter(x => x.status === 'succeeded' && !x.excluded);
      leftFooter = `
        <div style="display:flex;flex-direction:column;gap:8px;">
          <button type="button" class="ds-dark-btn full" onclick="DesignStudio.exportZip()" ${activeItems.length?'':'disabled'}>导出全部素材（ZIP · ${activeItems.length} 张）</button>
          <button type="button" class="ds-white-btn full" onclick="DesignStudio.makeAnotherFromTask()">复用参数再做一版</button>
        </div>`;
    } else if (st === 'failed') {
      leftFooter = `<button type="button" class="ds-dark-btn full" onclick="DesignStudio.makeAnotherFromTask()">带入参数重新生成</button>`;
    } else if (['understanding', 'prompting', 'generating'].includes(st)) {
      leftFooter = `<button type="button" class="ds-white-btn full ${DS.abandonArmed?'danger':''}" onclick="DesignStudio.clickAbandonTask()">${DS.abandonArmed?'再次点击确认中止':'中止当前任务'}</button>`;
    }

    let leftBodyNote = '';
    if (st === 'wait_understand') {
      leftBodyNote = '<div class="ds-quiet-note warn">关卡 1 / 2 · 请核对右侧产品理解（可点击编辑），确认后继续编排逐张提示词。</div>';
    } else if (st === 'wait_prompts') {
      const enN = DS.promptsDraft.filter(x => x.enabled).length;
      leftBodyNote = `<div class="ds-quiet-note warn">关卡 2 / 2 · 已启用 ${enN} / ${DS.promptsDraft.length} 张，支持逐条编辑或 AI 帮改。</div>`;
    } else if (st === 'failed') {
      leftBodyNote = `<div class="ds-quiet-note err">${esc(t.error_message || '执行异常，请重新发起')}</div>`;
    } else if (['understanding', 'prompting', 'generating'].includes(st)) {
      const pct = st === 'understanding' ? 22 : (st === 'prompting' ? 46 : Math.min(95, 50 + Math.round(((t.completed_count || 0) / Math.max(1, t.total_count || 1)) * 45)));
      leftBodyNote = `
        <div class="ds-quiet-note">
          <div style="display:flex;justify-content:space-between;margin-bottom:6px;font-weight:600;color:var(--text);">
            <span>${stageLabelZh(st)}</span>
            <span>${st==='generating' ? `${t.completed_count} / ${t.total_count}` : `${pct}%`}</span>
          </div>
          <div class="q-prog-track" style="margin:0;"><div class="q-prog-fill" style="width:${pct}%;"></div></div>
        </div>`;
    }

    const leftPane = `
      <aside class="ds-left-pane">
        <div class="ds-left-scroll">
          <div class="ds-block">
            <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;">
              <span class="ds-hist-st ${t.status}">${stageLabelZh(st)}</span>
              <span style="font-size:11.5px;color:var(--text-muted);">${isAplus ? '亚马逊 A+' : '商品套图'}</span>
            </div>
            <div style="font-size:16px;font-weight:700;color:var(--text);line-height:1.4;">${esc(t.config?.product_name || t.name)}</div>
            <div style="font-size:12px;color:var(--text-muted);margin-top:4px;">${esc(t.spec_summary)}</div>
          </div>

          ${leftBodyNote ? `<div class="ds-block">${leftBodyNote}</div>` : ''}

          <div class="ds-block">
            <div class="ds-block-head"><span class="ds-block-lbl">参考商品图（${(t.ref_images || []).length} 张）</span></div>
            <div class="ds-photo-row">
              ${(t.ref_images || []).map((r, i) => `
                <a href="${r.url}" target="_blank" class="ds-photo-tile">
                  <img src="${r.url}" alt="" />
                  ${i === 0 ? '<span class="ds-photo-main">主图</span>' : ''}
                </a>`).join('')}
            </div>
          </div>

          ${t.config?.selling_points ? `
            <div class="ds-block">
              <div class="ds-block-head"><span class="ds-block-lbl">输入卖点</span></div>
              <div class="ds-soft-readonly">${esc(t.config.selling_points)}</div>
            </div>` : ''}
        </div>
        <div class="ds-left-foot">${leftFooter}</div>
      </aside>`;

    let rightStage = '';
    if (st === 'understanding') {
      rightStage = `<div class="ds-center-wait"><div class="ds-spinner"></div><div class="ds-wait-t">正在多模态识图并提炼产品卖点与色板规范…</div><div class="ds-wait-s">通常需要 8–15 秒</div></div>`;
    } else if (st === 'wait_understand') {
      rightStage = renderStage1Understand();
    } else if (st === 'prompting') {
      rightStage = `<div class="ds-center-wait"><div class="ds-spinner"></div><div class="ds-wait-t">正在逐张编排商业版式与锁形提示词…</div><div class="ds-wait-s">通常需要 10–18 秒</div></div>`;
    } else if (st === 'wait_prompts') {
      rightStage = renderStage2Prompts();
    } else {
      rightStage = renderStage3Results();
    }

    const rightPane = `
      <div class="ds-right-pane">
        <div class="ds-stage-inner">
          <div class="ds-steps-clean">
            <div class="ds-step-node ${step1Cls}"><span class="ds-step-dot">${step1Cls==='done'?'✓':'1'}</span><span>产品理解</span></div>
            <div class="ds-step-rail"></div>
            <div class="ds-step-node ${step2Cls}"><span class="ds-step-dot">${step2Cls==='done'?'✓':'2'}</span><span>提示词</span></div>
            <div class="ds-step-rail"></div>
            <div class="ds-step-node ${step3Cls}"><span class="ds-step-dot">${step3Cls==='done'?'✓':'3'}</span><span>生成素材</span></div>
          </div>
          ${rightStage}
        </div>
      </div>`;

    return leftPane + rightPane;
  }

  function renderStage1Understand() {
    const u = DS.understandDraft || {};
    const rawU = DS.activeTask.understanding || {};
    const warnHtml = (rawU.material_gap_warnings || []).length
      ? `<div class="ds-tier-hint" style="margin-bottom:14px;">${(rawU.material_gap_warnings || []).map(esc).join('；')}</div>` : '';
    const listSec = (title, field) => {
      const arr = u[field] || [];
      return `
        <div class="ds-u-clean">
          <div class="ds-u-lbl">${title}</div>
          ${DS.editingUnderstand
            ? `<textarea class="ds-soft-input ds-soft-ta" rows="3" oninput="DesignStudio.setUnderstandLines('${field}', this.value)">${esc(arr.join('\n'))}</textarea>`
            : `<ul class="ds-u-ul">${arr.map(x => `<li>${esc(x)}</li>`).join('') || '<li>-</li>'}</ul>`}
        </div>`;
    };
    return `
      <div class="ds-stage-sheet">
        <div class="ds-sheet-head">
          <div><b>卖点理解内容</b><span style="font-size:12px;color:var(--text-muted);margin-left:8px;">v${rawU.version || 1}</span></div>
          <button type="button" class="ds-white-btn" onclick="DesignStudio.toggleEditUnderstand()">${DS.editingUnderstand ? '完成编辑' : '编辑内容'}</button>
        </div>
        ${warnHtml}
        <div class="ds-u-clean">
          <div class="ds-u-lbl">产品识别</div>
          ${DS.editingUnderstand
            ? `<textarea class="ds-soft-input ds-soft-ta" rows="2" oninput="DesignStudio.setUnderstandText('product_identification', this.value)">${esc(u.product_identification || '')}</textarea>`
            : `<div style="font-size:13.2px;color:var(--text);line-height:1.65;">${esc(u.product_identification || '-')}</div>`}
        </div>
        ${listSec('核心卖点', 'core_selling_points')}
        ${listSec('目标人群', 'target_audience')}
        ${listSec('使用场景', 'usage_scenarios')}
        ${listSec('视觉与合规要点', 'visual_compliance_notes')}
      </div>`;
  }

  function renderStage2Prompts() {
    const filtered = DS.promptsDraft.map((it, idx) => ({ it, idx })).filter(({ it }) => {
      if (DS.promptFilter === 'enabled') return it.enabled;
      if (DS.promptFilter === 'disabled') return !it.enabled;
      if (DS.promptFilter === 'modified') return it.modified;
      return true;
    });
    return `
      <div class="ds-stage-sheet">
        <div class="ds-sheet-head">
          <b>逐条提示词（共 ${DS.promptsDraft.length} 条）</b>
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
            <select class="ds-soft-input" style="width:auto;padding:4px 9px;font-size:12px;" onchange="DesignStudio.setPromptFilter(this.value)">
              <option value="all" ${DS.promptFilter==='all'?'selected':''}>全部</option>
              <option value="enabled" ${DS.promptFilter==='enabled'?'selected':''}>已启用</option>
              <option value="disabled" ${DS.promptFilter==='disabled'?'selected':''}>已跳过</option>
              <option value="modified" ${DS.promptFilter==='modified'?'selected':''}>已修改</option>
            </select>
            <button type="button" class="ds-white-btn" onclick="DesignStudio.batchTogglePrompts(true)">全选</button>
            <button type="button" class="ds-white-btn" onclick="DesignStudio.batchTogglePrompts(false)">全不选</button>
            <button type="button" class="ds-white-btn" onclick="DesignStudio.addCustomPromptItem()">+ 添加</button>
          </div>
        </div>
        <div style="display:flex;flex-direction:column;gap:14px;">
          ${filtered.map(({ it, idx }) => {
            const rwOpen = DS.rewriteOpenIdx === idx;
            const rwBusy = DS.rewriteBusyIdx === idx;
            return `
              <div class="ds-p-clean ${it.enabled?'':'off'}">
                <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:7px;">
                  <label style="display:inline-flex;align-items:center;gap:7px;cursor:pointer;font-size:13px;font-weight:700;color:var(--text);">
                    <input type="checkbox" ${it.enabled?'checked':''} onchange="DesignStudio.togglePromptEnabled(${idx}, this.checked)" />
                    <span>${String(it.index).padStart(2,'0')} ${esc(it.slot_label)}</span>
                    <span style="font-size:11.2px;font-weight:500;color:var(--text-muted);">${esc(it.spec_label || `${it.target_width}×${it.target_height}`)}</span>
                    ${it.modified ? '<span style="font-size:11px;color:#b45309;font-weight:600;">· 已改</span>' : ''}
                  </label>
                  <div style="display:flex;gap:6px;">
                    <button type="button" class="ds-white-btn" onclick="DesignStudio.openRewriteBar(${idx})" ${rwBusy?'disabled':''}>${rwBusy?'改写中…':'AI 帮改'}</button>
                    ${it.original_prompt && it.prompt !== it.original_prompt ? `<button type="button" class="ds-ghost-btn" onclick="DesignStudio.restorePrompt(${idx})">还原</button>` : ''}
                    <button type="button" class="ds-ghost-btn" style="color:#be123c;" onclick="DesignStudio.deletePrompt(${idx})">删除</button>
                  </div>
                </div>
                ${rwOpen ? `
                  <div class="ds-refine-bar">
                    <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:7px;">
                      ${REWRITE_QUICK_CHIPS.map(c => `<button type="button" class="ds-refine-chip" onclick="DesignStudio.pickRewriteChip(${idx}, '${esc(c)}')">${esc(c)}</button>`).join('')}
                    </div>
                    <div style="display:flex;gap:6px;">
                      <input type="text" id="dsRwInput_${idx}" class="ds-soft-input" style="background:#fff;" value="${esc(DS.rewriteNote)}" placeholder="输入修改方向…" oninput="DesignStudio.setText('rewriteNote', this.value)" onkeydown="if(event.key==='Enter')DesignStudio.submitRewritePrompt(${idx})" />
                      <button type="button" class="ds-dark-btn sm" onclick="DesignStudio.submitRewritePrompt(${idx})" ${rwBusy?'disabled':''}>改写</button>
                      <button type="button" class="ds-white-btn" onclick="DesignStudio.openRewriteBar(${idx})">取消</button>
                    </div>
                  </div>` : ''}
                <textarea class="ds-soft-input ds-soft-ta" rows="3" oninput="DesignStudio.editPromptText(${idx}, this.value)">${esc(it.prompt)}</textarea>
              </div>`;
          }).join('')}
        </div>
      </div>`;
  }

  function renderStage3Results() {
    const t = DS.activeTask;
    const items = (t.generation && t.generation.items) || [];
    const isAplus = t.design_mode === 'aplus';
    const readyItems = items.filter(x => x.status === 'succeeded' && !x.excluded && x.url);

    if (!items.length) {
      return `<div class="ds-center-wait"><div class="ds-spinner"></div><div class="ds-wait-t">正在准备生图队列…</div></div>`;
    }

    const bar = `
      <div class="ds-res-bar">
        <div class="ds-seg-quiet">
          <button type="button" class="${DS.resultViewMode==='grid'?'active':''}" onclick="DesignStudio.setField('resultViewMode','grid')">图集管理 (${items.length})</button>
          <button type="button" class="${DS.resultViewMode==='simulate'?'active':''}" onclick="DesignStudio.setField('resultViewMode','simulate')" ${readyItems.length?'':'disabled'}>${isAplus ? '详情页无缝拼接' : '主图轮播模拟'}</button>
        </div>
        <span style="font-size:12px;color:var(--text-muted);">已保留 ${readyItems.length} / ${items.length} 张</span>
      </div>`;

    if (DS.resultViewMode === 'simulate' && isAplus && readyItems.length) {
      return bar + `
        <div class="ds-aplus-sim-stack">
          ${readyItems.map(it => `
            <div class="ds-aplus-sim-item">
              <img src="${it.url}" alt="${esc(it.slot_label)}" onclick="DesignStudio.openLightbox('${it.id}')" />
              <div class="ds-aplus-sim-hover">
                <span class="ds-sim-tag">${String(it.index).padStart(2,'0')} ${esc(it.slot_label)}</span>
                <div style="display:flex;gap:6px;">
                  <button type="button" class="ds-white-btn" onclick="DesignStudio.openLightbox('${it.id}')">对比原图</button>
                  <button type="button" class="ds-dark-btn sm" onclick="DesignStudio.setField('resultViewMode','grid');DesignStudio.openRegenBar('${it.id}')">重绘此屏</button>
                </div>
              </div>
            </div>`).join('')}
        </div>`;
    }

    if (DS.resultViewMode === 'simulate' && !isAplus && readyItems.length) {
      const activeIdx = Math.min(DS.simGalleryIdx, readyItems.length - 1);
      const cur = readyItems[activeIdx];
      return bar + `
        <div class="ds-amz-sim">
          <div class="ds-amz-rail">
            ${readyItems.map((it, i) => `
              <button type="button" class="ds-amz-thumb ${i===activeIdx?'active':''}" onclick="DesignStudio.setField('simGalleryIdx', ${i})" onmouseenter="DesignStudio.setField('simGalleryIdx', ${i})">
                <img src="${it.url}" alt="" />
              </button>`).join('')}
          </div>
          <div class="ds-amz-stage">
            <img src="${cur.url}" alt="${esc(cur.slot_label)}" onclick="DesignStudio.openLightbox('${cur.id}')" />
            <div class="ds-amz-bar">
              <span style="font-size:13px;font-weight:700;color:var(--text);">${String(cur.index).padStart(2,'0')} ${esc(cur.slot_label)} <span style="font-weight:400;color:var(--text-muted);margin-left:6px;">${cur.width}×${cur.height}px</span></span>
              <div style="display:flex;gap:6px;">
                <button type="button" class="ds-white-btn" onclick="DesignStudio.openLightbox('${cur.id}')">对比原图</button>
                <a class="ds-dark-btn sm" style="text-decoration:none;" href="${cur.url}" download="${String(cur.index).padStart(2,'0')}_${esc(cur.slot_label)}.png">下载</a>
              </div>
            </div>
          </div>
        </div>`;
    }

    return bar + `
      <div class="ds-gallery-grid ${isAplus ? 'wide' : ''}">
        ${items.map(it => {
          const isBusy = DS.regenBusyId === it.id || it.status === 'running' || it.status === 'pending';
          const isExcluded = Boolean(it.excluded);
          const rgOpen = DS.regenOpenId === it.id;
          const dimText = (it.width && it.height) ? `${it.width}×${it.height}` : '';
          const ratioCss = (it.width && it.height) ? `aspect-ratio:${it.width}/${it.height};` : (isAplus ? 'aspect-ratio:970/600;' : 'aspect-ratio:1/1;');
          return `
            <article class="ds-gal-item ${isExcluded ? 'excluded' : ''}" id="dsCard_${it.id}">
              <div class="ds-gal-imgwrap" style="${ratioCss}" ${it.url && !isBusy ? `onclick="DesignStudio.openLightbox('${it.id}')"` : ''}>
                ${isBusy
                  ? `<div class="ds-shimmer"><span>${it.status==='pending'?'排队中…':'生成中…'}</span></div>`
                  : (it.status === 'failed'
                    ? `<div class="ds-shimmer err"><span>生成失败，点击下方重绘</span></div>`
                    : `<img src="${it.url}" alt="${esc(it.slot_label)}" loading="lazy" />`)}
                ${isExcluded ? '<div class="ds-excluded-veil">已跳过（导出 ZIP 不含此张）</div>' : ''}
              </div>
              <div class="ds-gal-foot">
                <div class="ds-gal-cap">
                  <span>${String(it.index).padStart(2,'0')} ${esc(it.slot_label)}</span>
                  <small>${esc(dimText)}${it.version > 1 ? ` · v${it.version}` : ''}</small>
                </div>
                <div class="ds-gal-acts">
                  ${it.url && it.status==='succeeded' ? `<a class="ds-ghost-btn" style="text-decoration:none;" href="${it.url}" download="${String(it.index).padStart(2,'0')}_${esc(it.slot_label)}_${dimText}.png">下载</a>` : ''}
                  <button type="button" class="ds-ghost-btn" onclick="DesignStudio.openRegenBar('${it.id}')" ${isBusy?'disabled':''}>${rgOpen?'收起':'重绘'}</button>
                  <button type="button" class="ds-ghost-btn" onclick="DesignStudio.toggleExcludeItem('${it.id}', ${!isExcluded})">${isExcluded ? '恢复' : '不要'}</button>
                </div>
              </div>
              ${rgOpen ? `
                <div class="ds-refine-bar">
                  <div style="display:flex;gap:5px;flex-wrap:wrap;margin-bottom:7px;">
                    ${REGEN_QUICK_CHIPS.map(c => `<button type="button" class="ds-refine-chip ${DS.regenNote===c?'active':''}" onclick="DesignStudio.pickRegenChip('${it.id}', '${esc(c)}')">${esc(c)}</button>`).join('')}
                  </div>
                  <div style="display:flex;gap:6px;">
                    <input type="text" id="dsRgInput_${it.id}" class="ds-soft-input" style="background:#fff;" value="${esc(DS.regenNote)}" placeholder="选填微调要求（留空则同提示词再抽）" oninput="DesignStudio.setText('regenNote', this.value)" onkeydown="if(event.key==='Enter')DesignStudio.submitRegenerateItem('${it.id}')" />
                    <button type="button" class="ds-dark-btn sm" onclick="DesignStudio.submitRegenerateItem('${it.id}')">重绘</button>
                  </div>
                </div>` : ''}
            </article>`;
        }).join('')}
      </div>`;
  }

  function render() {
    const root = document.getElementById('designStudioRoot');
    if (!root || !DS.inited) return;
    const isTask = DS.view === 'task';
    const bodyHtml = isTask
      ? renderTaskSplitView()
      : (renderSetupLeftForm() + renderSetupRightShowcase());
    root.innerHTML = `<div class="ds-shell">${renderTopBar()}<div class="ds-split${isTask ? ' is-task-view' : ''}">${bodyHtml}</div></div>`;
    syncSidebarHighlight();
  }

  window.DesignStudio = {
    init,
    switchMode,
    startNewTask,
    openTask,
    makeAnotherFromTask,
    uploadFiles,
    makePrimaryImage,
    removeImage,
    openLibPicker,
    setLibTab: (t) => { DS.libTab = t; renderLibPicker(); },
    toggleLibAsset,
    applySku,
    stepCount,
    toggleTier: (tier) => { DS.tierOpen[tier] = !DS.tierOpen[tier]; render(); },
    toggleSettings: () => { DS.settingsOpen = !DS.settingsOpen; render(); },
    setText: (k, v) => { DS[k] = v; },
    setField: (k, v) => { DS[k] = v; render(); },
    setSite: (code) => {
      DS.site = code;
      const s = (DS.catalog?.sites || []).find(x => x.id === code);
      if (s && s.default_lang) DS.language = s.default_lang;
      render();
    },
    aiWritePoints,
    submitCreateTask,
    toggleEditUnderstand: () => { DS.editingUnderstand = !DS.editingUnderstand; render(); },
    setUnderstandText: (k, v) => { if (DS.understandDraft) DS.understandDraft[k] = v; },
    setUnderstandLines: (k, v) => { if (DS.understandDraft) DS.understandDraft[k] = v.split('\n').map(x => x.trim()).filter(Boolean); },
    confirmUnderstanding,
    setPromptFilter: (f) => { DS.promptFilter = f; render(); },
    batchTogglePrompts: (en) => { DS.promptsDraft.forEach(x => { x.enabled = en; }); render(); },
    togglePromptEnabled: (idx, en) => { if (DS.promptsDraft[idx]) DS.promptsDraft[idx].enabled = en; render(); },
    editPromptText: (idx, txt) => { if (DS.promptsDraft[idx]) { DS.promptsDraft[idx].prompt = txt; DS.promptsDraft[idx].modified = true; } },
    restorePrompt: (idx) => { const it = DS.promptsDraft[idx]; if (it && it.original_prompt) { it.prompt = it.original_prompt; it.modified = false; render(); } },
    deletePrompt: (idx) => { DS.promptsDraft.splice(idx, 1); DS.promptsDraft.forEach((x, i) => { x.index = i + 1; }); render(); },
    addCustomPromptItem,
    openRewriteBar,
    pickRewriteChip: (idx, txt) => { DS.rewriteNote = txt; const inp = document.getElementById(`dsRwInput_${idx}`); if (inp) inp.value = txt; },
    submitRewritePrompt,
    confirmPrompts,
    clickAbandonTask,
    openRegenBar,
    pickRegenChip: (id, txt) => { DS.regenNote = txt; const inp = document.getElementById(`dsRgInput_${id}`); if (inp) inp.value = txt; render(); },
    submitRegenerateItem,
    toggleExcludeItem,
    exportZip,
    openHistoryDrawer,
    setHistoryScope,
    openInspectDrawer,
    openLightbox,
    toggleLightboxCompare,
    regenFromLightbox,
    syncSidebarHighlight,
  };
})();
