/* FlowAI Sofa Commercial Video Studio V3 — Ultra-Clean, Silky 2-Card UX + 5-Pillar Viral Engine */
(function () {
  if (window.SFStudio) return;

  const ST = {
    inited: false,
    catalog: {
      markets: [],
      buying_angles: [],
      playbooks: [],
      model_strategies: [],
      available_video_models: [],
    },
    sofaType: 'ready_to_ship',
    region: 'US',
    buyingAngle: 'auto',
    playbookId: 'tactile_proof_ugc',
    strategyId: 'standard_hd',
    sceneEngine: 'dynamic_attr_v4',
    ratio: '9:16',
    duration: 15,
    batchHooks: 1,
    mainImages: [],    // [{id, url, filename}]
    swatchImages: [],  // [{id, url, filename}]
    roomAsset: null,
    roomLocation: null,  // {id, name, preview_url, tag}
    hostAsset: null,
    hostProfile: null,   // {id, name, outfit_id, outfit_label, preview_url, tag}
    selectedChips: new Set(),
    estimate: null,
    preflight: null,
    recentTasks: [],
    activeTaskId: null,
    activeTask: null,
    pollTimer: null,
    pasteBound: false,
    reviewTask: null,
    reviewEditedShots: [],
    submitting: false,
    skuCatalogMap: {},
    selectedSkuId: null,
    assetLibList: [],
    assetLibFilter: 'all',
    locationCatalogMap: {},
    hostCatalogMap: {},
    hostOutfitDraft: {},
    submitRedirectTimer: null,
    liveCfg: null,
    me: null,
  };

  const QUICK_CHIPS = {
    ready_to_ship: [
      '纳米防泼水 · 咖啡一擦即净',
      '高密抗猫抓耐磨（宠物友好）',
      '4英寸加厚高回弹 · 久坐不塌',
      '系带+防滑颗粒底布 · 稳固不移位',
      '真空压缩盒装 · 窄门轻松入户',
    ],
    made_to_order: [
      '厘米/英寸级尺寸自由定制',
      '100+ 面料色卡任选（免费寄样）',
      'L/U型模块按户型自由拼接',
      '工厂直定 · 省去展厅高溢价',
    ],
  };

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function notify(msg) {
    if (typeof window.toast === 'function') {
      window.toast(msg);
      return;
    }
    const t = document.getElementById('toast');
    if (t) {
      t.textContent = msg;
      t.style.display = 'block';
      clearTimeout(t._sft);
      t._sft = setTimeout(() => { t.style.display = 'none'; }, 3200);
      return;
    }
    console.log('[SFStudio]', msg);
  }

  async function req(url, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    const res = await fetch(url, Object.assign({ credentials: 'same-origin' }, opts, { headers }));
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try { const j = await res.json(); msg = j.detail || j.message || msg; } catch (_) {}
      throw new Error(msg);
    }
    return res.json();
  }

  function hostNotifyPreview() {
    if (typeof window._sfHostSync === 'function') {
      window._sfHostSync(ST.ratio, ST.duration);
      return;
    }
    if (typeof window.renderVideoPreview === 'function') window.renderVideoPreview();
  }

  async function ensureInit() {
    const wrap = document.getElementById('sofaStudioWrap');
    if (!wrap) return;
    if (!ST.inited) {
      ST.inited = true;
      try {
        ST.catalog = await req('/api/v1/sofa-studio/catalog');
      } catch (e) {
        notify('加载配置失败：' + e.message);
      }
      if (!ST.pasteBound) {
        ST.pasteBound = true;
        document.addEventListener('paste', (ev) => {
          const w = document.getElementById('sofaStudioWrap');
          if (!w || w.style.display === 'none') return;
          const items = ev.clipboardData && ev.clipboardData.items;
          if (!items) return;
          const files = [];
          for (const it of items) {
            if (it.type && it.type.startsWith('image/')) {
              const f = it.getAsFile();
              if (f) files.push(f);
            }
          }
          if (files.length) {
            uploadFiles(files, 'main');
            notify(`已粘贴 ${files.length} 张商品图，正在上传...`);
          }
        });
      }
    }
    renderAll();
    await refreshEstimate();
    hostNotifyPreview();
  }

  function renderAll() {
    document.getElementById('sfTypeReadyBtn')?.classList.toggle('active', ST.sofaType === 'ready_to_ship');
    document.getElementById('sfTypeCustomBtn')?.classList.toggle('active', ST.sofaType === 'made_to_order');
    const swRow = document.getElementById('sfSwatchWrap');
    if (swRow) swRow.style.display = ST.sofaType === 'made_to_order' ? 'block' : 'none';

    renderImgGrids();
    renderQuickChips();
    renderMarketPills();
    renderAnglePills();
    renderTierCards();
    renderEnginePills();
    renderAdvancedSelectors();
    renderRoomHostPreviews();
    syncSummary();
  }

  function renderImgGrids() {
    const cnt = document.getElementById('sfImgCountLbl');
    if (cnt) cnt.textContent = `${ST.mainImages.length} / 6`;
    const grid = document.getElementById('sfMainImgGrid');
    if (grid) {
      const tiles = ST.mainImages.map((im, idx) => `
        <div class="i2v-img-slot ${idx === 0 ? 'hero' : ''}">
          <img src="${esc(im.url)}" alt="${esc(im.filename || '')}" />
          ${idx === 0
            ? '<span class="i2v-hero-tag">⭐ 主图</span>'
            : `<button type="button" class="i2v-make-hero" onclick="SFStudio.promoteImg(${idx})">设为主图</button>`}
          <button type="button" class="img-del" onclick="SFStudio.removeImg('main', ${idx})" title="移除">×</button>
        </div>
      `).join('');
      const add = ST.mainImages.length < 6
        ? `<div class="i2v-img-add" onclick="document.getElementById('sfMainFileInput').click()"><span style="font-size:22px;line-height:1;">+</span><span>上传商品图</span><span style="font-size:10px;color:var(--text-muted);font-weight:500;">拖拽 / 粘贴</span></div>`
        : '';
      grid.innerHTML = tiles + add;
    }

    const sGrid = document.getElementById('sfSwatchGrid');
    if (sGrid) {
      const tiles = ST.swatchImages.map((im, idx) => `
        <div class="i2v-img-slot">
          <img src="${esc(im.url)}" alt="${esc(im.filename || '')}" />
          <span class="i2v-hero-tag" style="background:rgba(184,134,45,0.9);">色卡 #${idx + 1}</span>
          <button type="button" class="img-del" onclick="SFStudio.removeImg('swatch', ${idx})" title="移除">×</button>
        </div>
      `).join('');
      const add = ST.swatchImages.length < 2
        ? `<div class="i2v-img-add" onclick="document.getElementById('sfSwatchFileInput').click()"><span style="font-size:18px;">🎨</span><span>传面料色卡</span></div>`
        : '';
      sGrid.innerHTML = tiles + add;
    }
  }

  function renderQuickChips() {
    const box = document.getElementById('sfQuickChips');
    if (!box) return;
    const list = QUICK_CHIPS[ST.sofaType] || QUICK_CHIPS.ready_to_ship;
    box.innerHTML = list.map(txt => `
      <button type="button" class="sf-chip ${ST.selectedChips.has(txt) ? 'active' : ''}" onclick="SFStudio.toggleChip(${JSON.stringify(txt).replace(/"/g, '&quot;')})">+ ${esc(txt)}</button>
    `).join('');
  }

  function renderMarketPills() {
    const box = document.getElementById('sfMarketRow');
    if (box) {
      box.innerHTML = (ST.catalog.markets || []).map(m => `
        <button type="button" class="sf-pill-flag ${ST.region === m.code ? 'active' : ''}" onclick="SFStudio.selectRegion('${m.code}')">
          <span>${m.flag}</span><span>${esc(m.name.split(' ')[0].replace('市场', ''))}</span>
        </button>
      `).join('');
    }
    const m = (ST.catalog.markets || []).find(x => x.code === ST.region);
    const hint = document.getElementById('sfMarketMicroHint');
    if (hint && m) {
      const shortName = m.name.split(' ')[0].replace('市场', '');
      const liveLang = document.getElementById('sfLangSelect')?.value || m.default_language || '英文';
      const audioVal = document.getElementById('sfAudioMode')?.value || 'native_vo';
      const voiceTxt = audioVal === 'native_asmr' ? '纯物理声（无口播）' : `${esc(liveLang)}口播`;
      const activeRoomName = ST.roomAsset ? ST.roomAsset.filename : (ST.roomLocation ? ST.roomLocation.name : '');
      if (activeRoomName) {
        hint.innerHTML = `🏡 <b>已锁定拍摄场景「${esc(activeRoomName)}」</b>（本次不自动换景） · ${m.flag} ${esc(shortName)}人群风格 · ${voiceTxt}`;
      } else if (m.code === 'ME') {
        hint.innerHTML = `<span style="color:#b45309;font-weight:700;">🛡️ 中东文化强合规已自动开启：</span>当地审美布景 · 禁酒精道具 · 端庄着装 · ${voiceTxt}`;
      } else if (ST.sceneEngine === 'stable_v3') {
        hint.innerHTML = `🏠 已自动匹配：<b>${m.flag} ${esc(shortName)}经典客厅审美</b> · ${voiceTxt}`;
      } else {
        hint.innerHTML = `✨ 已自动匹配：<b>${m.flag} ${esc(shortName)}本土居家审美</b> · ${voiceTxt}（具体室内/阳台/庭院场景由 AI 看商品自动配）`;
      }
    }
  }

  function renderAnglePills() {
    const box = document.getElementById('sfAngleRow');
    const wrap = document.getElementById('sfAngleWrap');
    const subTip = document.getElementById('sfAngleSubTip');
    const angles = ST.catalog.buying_angles || [
      { id: 'auto', icon: '🤖', name: 'AI 自动选爆款角', short_desc: '按商品形态自动选最高转化动机' },
      { id: 'daily_annoyance_fix', icon: '🔥', name: '痛点反差 Before→After', short_desc: '2秒戳痛点→本品瞬间救赎' },
      { id: 'save_vs_replace', icon: '💰', name: '省钱升级 · 价值锚点', short_desc: '花小钱救活旧家具/跳过展厅溢价' },
      { id: 'gift_family_care', icon: '❤️', name: '家人·宠物真实种草', short_desc: '去硬广感的买家/家人惊喜反应' },
      { id: 'sensory_wow_proof', icon: '✋', name: '极端物理实测 ASMR', short_desc: '2秒强感官回弹/防泼水/换装' },
    ];
    const isBatch3 = ST.sceneEngine !== 'ab_compare' && ST.batchHooks > 1;
    if (wrap) wrap.style.opacity = isBatch3 ? '0.55' : '1';
    if (subTip) {
      subTip.textContent = isBatch3
        ? '（当前已选「一次出 3 版开头」，将自动同时拍 3 套爆款角度，无需单选）'
        : '（默认 AI 自动挑最容易出单的，想指定再点）';
    }
    if (box) {
      box.innerHTML = angles.map(a => `
        <button type="button" class="sf-angle-pill ${!isBatch3 && ST.buyingAngle === a.id ? 'active' : ''}" ${isBatch3 ? 'disabled' : ''} onclick="SFStudio.selectAngle('${a.id}')">
          <span>${a.icon}</span><span>${esc(a.name)}</span>
        </button>
      `).join('');
    }
    const cur = angles.find(x => x.id === ST.buyingAngle) || angles[0];
    const desc = document.getElementById('sfAngleMicroHint');
    if (desc && cur) {
      desc.textContent = isBatch3 ? '系统将自动生成 3 条不同切入角度的视频供你投放测爆款。' : cur.short_desc;
    }
  }

  function getLiveSpecs() {
    const h = (typeof window._sfGetHostLiveCfg === 'function' ? window._sfGetHostLiveCfg() : {}) || {};
    if (h.liveCfg) ST.liveCfg = h.liveCfg;
    if (h.me) ST.me = h.me;
    return (ST.liveCfg && ST.liveCfg.specs) || (ST.catalog && ST.catalog.specs) || {};
  }

  function getShowPriceInStudio() {
    const h = (typeof window._sfGetHostLiveCfg === 'function' ? window._sfGetHostLiveCfg() : {}) || {};
    const ui = (h.liveCfg && h.liveCfg.ui_settings) || (ST.liveCfg && ST.liveCfg.ui_settings) || (ST.catalog && ST.catalog.ui_settings) || {};
    return Boolean(ui.show_price_in_studio);
  }

  function isSofaBatchAllowed() {
    const h = (typeof window._sfGetHostLiveCfg === 'function' ? window._sfGetHostLiveCfg() : {}) || {};
    const mods = (h.liveCfg && h.liveCfg.modules) || (ST.liveCfg && ST.liveCfg.modules) || (ST.catalog && ST.catalog.modules) || [];
    const me = h.me || ST.me;
    const bMod = mods.find(m => m && m.id === 'batch');
    const isAdminOrLead = !me || ['super_admin', 'ops_lead'].includes(me.role_id) || (Array.isArray(me.permissions) && me.permissions.some(p => p.startsWith('admin.')));
    if (bMod && (bMod.status === 'coming' || bMod.status === 'hidden' || (bMod.status === 'beta' && !isAdminOrLead))) return false;
    if (me && me.role_id !== 'super_admin' && Array.isArray(me.permissions) && !me.permissions.includes('studio.batch')) return false;
    return true;
  }

  function isSofaModuleLocked() {
    const h = (typeof window._sfGetHostLiveCfg === 'function' ? window._sfGetHostLiveCfg() : {}) || {};
    const mods = (h.liveCfg && h.liveCfg.modules) || (ST.liveCfg && ST.liveCfg.modules) || (ST.catalog && ST.catalog.modules) || [];
    const me = h.me || ST.me;
    const sfMod = mods.find(m => m && m.id === 'sofa_studio');
    const isAdminOrLead = !me || ['super_admin', 'ops_lead'].includes(me.role_id) || (Array.isArray(me.permissions) && me.permissions.some(p => p.startsWith('admin.')));
    if (sfMod && (sfMod.status === 'coming' || sfMod.status === 'hidden')) return true;
    if (sfMod && sfMod.status === 'beta' && !isAdminOrLead) return true;
    if (me && me.role_id !== 'super_admin' && Array.isArray(me.permissions) && !me.permissions.includes('studio.sofa_studio')) return true;
    return false;
  }

  function renderTierCards() {
    const box = document.getElementById('sfTierGrid');
    const abNotice = document.getElementById('sfAbModeNotice');
    if (abNotice) abNotice.style.display = 'none';
    if (!box) return;
    const tiers = [
      {
        id: 'standard_hd',
        icon: '🏆',
        title: '高清主推版',
        sub: '画面最自然 · 真人/动作最稳',
        foot: '综合画质与自然度最佳',
        badge: '推荐',
        bc: 'b-primary',
      },
      {
        id: 'fast_batch',
        icon: '⚡',
        title: '极速测款版',
        sub: '2–3 分钟出片 · 跑量测爆款首选',
        foot: '快速批量测素材节奏',
        badge: '极速',
        bc: 'b-green',
      },
      {
        id: 'cinema_1080p',
        icon: '💎',
        title: '1080P 超清大片',
        sub: '放大拍织物肌理 · 高客单价首选',
        foot: '精细细节与质感呈现',
        badge: '1080P',
        bc: 'b-purple',
      },
    ];
    box.style.opacity = '1';
    box.innerHTML = tiers.map(t => `
      <button type="button" class="sf-tier-card ${ST.strategyId === t.id ? 'active' : ''}" onclick="SFStudio.selectStrategy('${t.id}')">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:4px;">
          <b style="font-size:12.8px;">${t.icon} ${t.title}</b>
          <span class="badge ${t.bc}">${t.badge}</span>
        </div>
        <div style="font-size:11px;color:var(--text-sub);margin-top:3px;">${t.sub}</div>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:4px;margin-top:5px;">
          <span style="font-size:10.6px;color:var(--text-muted);">${t.foot}</span>
        </div>
      </button>
    `).join('');
  }

  function renderRoomHostPreviews() {
    const rBox = document.getElementById('sfRoomPreviewBox');
    if (rBox) {
      if (ST.roomAsset) {
        rBox.innerHTML = `
          <div style="display:flex;align-items:center;gap:8px;background:#fff;border:1px solid #c9d8ec;border-radius:8px;padding:6px 8px;">
            <img src="${esc(ST.roomAsset.url)}" style="width:42px;height:42px;border-radius:6px;object-fit:cover;flex-shrink:0;border:1px solid var(--border);" />
            <div style="flex:1;min-width:0;">
              <div style="font-size:11.6px;font-weight:700;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(ST.roomAsset.filename)}</div>
              <div style="font-size:10.5px;color:#0b2245;">📤 本地上传场景 · 本次锁定此景</div>
            </div>
            <button type="button" class="btn btn-secondary btn-sm" style="padding:2px 6px;font-size:11px;" onclick="SFStudio.clearSingle('room')" title="恢复 AI 自动配景">✕</button>
          </div>`;
      } else if (ST.roomLocation) {
        rBox.innerHTML = `
          <div style="display:flex;align-items:center;gap:8px;background:#fff;border:1px solid #c9d8ec;border-radius:8px;padding:6px 8px;">
            ${ST.roomLocation.preview_url
              ? `<img src="${esc(ST.roomLocation.preview_url)}" style="width:42px;height:42px;border-radius:6px;object-fit:cover;flex-shrink:0;border:1px solid var(--border);" />`
              : `<div style="width:42px;height:42px;border-radius:6px;background:var(--surface-2);display:grid;place-items:center;flex-shrink:0;">🏡</div>`}
            <div style="flex:1;min-width:0;">
              <div style="font-size:11.6px;font-weight:700;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(ST.roomLocation.name)}</div>
              <div style="font-size:10.5px;color:#059669;">🏛️ 来自拍摄场景库 · 本次锁定此景</div>
            </div>
            <button type="button" class="btn btn-secondary btn-sm" style="padding:2px 6px;font-size:11px;" onclick="SFStudio.clearSingle('room')" title="恢复 AI 自动配景">✕</button>
          </div>`;
      } else {
        rBox.innerHTML = `<span style="color:var(--text-muted);">未指定（默认由 AI 按商品自动配实景）</span>`;
      }
    }

    const hBox = document.getElementById('sfHostPreviewBox');
    if (hBox) {
      const hp = document.getElementById('sfHumanPresence')?.value || 'hands_and_sit';
      const noHuman = hp === 'product_only' || hp === 'hands_only';
      if (ST.hostAsset) {
        hBox.innerHTML = `
          <div style="display:flex;align-items:center;gap:8px;background:#fff;border:1px solid ${noHuman ? '#fed7aa' : '#c9d8ec'};border-radius:8px;padding:6px 8px;">
            <img src="${esc(ST.hostAsset.url)}" style="width:42px;height:42px;border-radius:6px;object-fit:cover;flex-shrink:0;border:1px solid var(--border);" />
            <div style="flex:1;min-width:0;">
              <div style="font-size:11.6px;font-weight:700;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(ST.hostAsset.filename)}</div>
              <div style="font-size:10.5px;color:${noHuman ? '#c2410c' : '#0b2245'};">${noHuman ? '⚠️ 当前为无真人模式，此图本次不用' : '📤 本地上传人物 · 出镜参考'}</div>
            </div>
            <button type="button" class="btn btn-secondary btn-sm" style="padding:2px 6px;font-size:11px;" onclick="SFStudio.clearSingle('host')" title="恢复 AI 自动安排">✕</button>
          </div>`;
      } else if (ST.hostProfile) {
        const outfitNote = ST.hostProfile.outfit_label ? ` · ${ST.hostProfile.outfit_label}` : '';
        hBox.innerHTML = `
          <div style="display:flex;align-items:center;gap:8px;background:#fff;border:1px solid ${noHuman ? '#fed7aa' : '#c9d8ec'};border-radius:8px;padding:6px 8px;">
            ${ST.hostProfile.preview_url
              ? `<img src="${esc(ST.hostProfile.preview_url)}" style="width:42px;height:42px;border-radius:6px;object-fit:cover;flex-shrink:0;border:1px solid var(--border);" />`
              : `<div style="width:42px;height:42px;border-radius:6px;background:var(--surface-2);display:grid;place-items:center;flex-shrink:0;">🧑</div>`}
            <div style="flex:1;min-width:0;">
              <div style="font-size:11.6px;font-weight:700;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(ST.hostProfile.name)}</div>
              <div style="font-size:10.5px;color:${noHuman ? '#c2410c' : '#059669'};">${noHuman ? '⚠️ 当前为无真人模式，主播本次不出镜' : `🎤 来自主播&音色库${esc(outfitNote)}`}</div>
            </div>
            <button type="button" class="btn btn-secondary btn-sm" style="padding:2px 6px;font-size:11px;" onclick="SFStudio.clearSingle('host')" title="恢复 AI 自动安排">✕</button>
          </div>`;
      } else {
        hBox.innerHTML = `<span style="color:var(--text-muted);">未指定（默认由 AI 自动安排出镜人物）</span>`;
      }
    }
    updateAdvSummaryText();
  }

  function syncSmartPilotBar() {
    const bar = document.getElementById('sfSmartPilotBar');
    if (!bar) return;
    const activeRoom = ST.roomAsset ? ST.roomAsset.filename : (ST.roomLocation ? ST.roomLocation.name : '');
    const activeHost = ST.hostAsset ? ST.hostAsset.filename : (ST.hostProfile ? ST.hostProfile.name : '');
    const roomNote = activeRoom ? ` · <span style="color:#b45309;font-weight:700;">已选场景：${esc(activeRoom)}</span>` : '';
    const hostNote = activeHost ? ` · <span style="color:#059669;font-weight:700;">已选主播：${esc(activeHost)}</span>` : '';
    const angleNote = ST.buyingAngle !== 'auto' ? ' · <span style="color:#14376b;font-weight:700;">已指定切入角度</span>' : '';
    if (ST.sceneEngine === 'ab_compare') {
      bar.innerHTML = `<b>⚖️ 双风格试拍模式：</b>先同时生成两版定妆图并自动暂停，由你并排挑选满意的那版再生成视频${roomNote}${hostNote}${angleNote}`;
    } else if (ST.sceneEngine === 'stable_v3') {
      bar.innerHTML = `<b>🏠 经典客厅模式已开启：</b>纯净本土客厅构图 · 强稳态防变形 · 质检高分自动免审直出${roomNote}${hostNote}${angleNote}`;
    } else {
      bar.innerHTML = `<b>🤖 智能全托管已开启：</b>AI 自动搞定 → ${activeRoom ? '按你选定的拍摄场景布景' : '按商品配客厅/阳台/庭院'} · 过滤杂图水印 · 选最佳脚本角度 · ${activeHost ? '使用选定主播形象出镜' : '自然微笑出镜'} · 高分免审直出${angleNote}`;
    }
  }

  function renderEnginePills() {
    const box = document.getElementById('sfEngineRow');
    const fallbackMeta = {
      dynamic_attr_v4: {
        id: 'dynamic_attr_v4',
        icon: '✨',
        name: '智能百搭实景',
        badge: '推荐 · AI全托管',
        best_for: '椅垫 / 户外垫 / 沙发 / 详情杂图通吃',
        highlights: ['AI 自动配客厅 / 阳台 / 庭院实景', '自动过滤带字标注与背面杂图', '真人自然微笑不假嘴，全程省心'],
      },
      stable_v3: {
        id: 'stable_v3',
        icon: '🏠',
        name: '经典客厅稳拍',
        badge: '大沙发专精',
        best_for: '室内大沙发 / L型沙发 / 经典居家',
        highlights: ['纯净明亮本土风格客厅布景', '沙发轮廓极稳、背景零杂物', '常规室内沙发稳健出片'],
      },
      ab_compare: {
        id: 'ab_compare',
        icon: '⚖️',
        name: '双风格试拍比一比',
        badge: '先看图再决定',
        best_for: '拿不准风格？先看两版效果图',
        highlights: ['同时拍出「智能实景 + 经典客厅」', '自动暂停，满意哪版再做视频', '只为挑中的那一版生成视频'],
      },
    };
    const catMap = {};
    ((ST.catalog && ST.catalog.scene_engines) || []).forEach(e => { if (e && e.id) catMap[e.id] = e; });
    const orderedIds = ['dynamic_attr_v4', 'stable_v3'];
    const engines = orderedIds.map(id => Object.assign({}, fallbackMeta[id], catMap[id] || {}));

    // Style cards focus purely on HOW to shoot (ZERO duplicate prices here!)
    const styleVisual = {
      dynamic_attr_v4: { cls: 'style-smart', bc: 'b-primary', footTag: '场景全自动' },
      stable_v3: { cls: 'style-classic', bc: 'b-green', footTag: '经典极稳' },
      ab_compare: { cls: 'style-ab', bc: 'b-purple', footTag: '先看图再选' },
    };

    if (box) {
      box.innerHTML = engines.map(e => {
        const active = ST.sceneEngine === e.id;
        const sv = styleVisual[e.id] || { cls: '', bc: 'b-gray', footTag: '' };
        const pts = (e.highlights && e.highlights.length ? e.highlights : [e.short_desc]).slice(0, 3);
        return `
          <button type="button" class="sf-style-card ${sv.cls} ${active ? 'active' : ''}" onclick="SFStudio.selectEngine('${esc(e.id)}')">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
              <b style="font-size:13.4px;color:var(--text);">${esc(e.icon || '')} ${esc(e.name)}</b>
              <span class="badge ${sv.bc}" style="font-size:10.3px;">${esc(e.badge || '')}</span>
            </div>
            ${e.best_for ? `<div class="sf-style-fit">适用：${esc(e.best_for)}</div>` : ''}
            <ul class="sf-style-list">
              ${pts.map(p => `<li>✓ ${esc(p)}</li>`).join('')}
            </ul>
            <div class="sf-style-foot">
              <span style="font-weight:700;color:${active ? 'var(--primary)' : 'var(--text-muted)'};">${active ? '✓ 当前已选' : '点击切换'}</span>
              <span style="font-weight:700;color:var(--text-muted);">${esc(sv.footTag)}</span>
            </div>
          </button>
        `;
      }).join('');
    }
    syncSmartPilotBar();
    renderMarketPills();
    renderTierCards();
    renderAnglePills();
  }

  function renderAdvancedSelectors() {
    const specs = getLiveSpecs();
    const rBox = document.getElementById('sfRatioPills');
    if (rBox) {
      const ratioLabels = { '9:16': '9:16 竖屏', '16:9': '16:9 横屏', '1:1': '1:1 方形' };
      const cfgRatios = (specs.ratios || []).filter(r => r && r.on).map(r => String(r.val));
      const ratios = cfgRatios.length ? cfgRatios : ['9:16', '16:9', '1:1'];
      if (!ratios.includes(ST.ratio)) ST.ratio = ratios[0];
      rBox.innerHTML = ratios.map(r =>
        `<button type="button" class="pill ${ST.ratio === r ? 'active' : ''}" onclick="SFStudio.setRatio('${r}')">${ratioLabels[r] || r}</button>`
      ).join('');
    }
    const dBox = document.getElementById('sfDurPills');
    if (dBox) {
      const cfgDurs = (specs.durations || []).filter(d => d && d.on && Number(d.val) >= 10 && Number(d.val) <= 15).map(d => Number(d.val));
      const durs = cfgDurs.length ? cfgDurs : [10, 15];
      if (!durs.includes(ST.duration)) ST.duration = durs[durs.length - 1];
      dBox.innerHTML = durs.map(d =>
        `<button type="button" class="pill ${ST.duration === d ? 'active' : ''}" onclick="SFStudio.setDuration(${d})">${d}s</button>`
      ).join('');
    }
    const langSel = document.getElementById('sfLangSelect');
    if (langSel && Array.isArray(specs.languages) && specs.languages.length) {
      const enabledLangs = specs.languages.filter(l => l && l.on);
      if (enabledLangs.length) {
        const normLang = v => String(v || '').replace(/^[^\u4e00-\u9fa5A-Za-z]+/, '').replace('日语', '日文').replace('英语', '英文').replace('西班牙语', '西班牙文').replace('德语', '德文').replace('法语', '法文').replace('阿拉伯语', '阿拉伯文');
        const prev = normLang(langSel.value || '英文');
        langSel.innerHTML = enabledLangs.map(l => {
          const val = normLang(l.label);
          return `<option value="${esc(val)}" ${val === prev ? 'selected' : ''}>${esc(val)}</option>`;
        }).join('');
        if (!langSel.value && enabledLangs.length) langSel.value = normLang(enabledLangs[0].label);
      }
    }
    updateAdvSummaryText();
  }

  function getReviewMode() {
    const sel = document.getElementById('sfReviewModeSel');
    if (sel && sel.value) return sel.value;
    const ck = document.getElementById('sfOptPause');
    if (ck) return ck.checked ? 'always' : 'never';
    return 'smart';
  }

  function updateAdvSummaryText() {
    const el = document.getElementById('sfAdvSummaryLbl');
    if (!el) return;
    const lang = document.getElementById('sfLangSelect')?.value || '英文';
    const mode = getReviewMode();
    const modeLbl = mode === 'smart' ? '智能免审' : mode === 'always' ? '每次先审图' : '全程直出';
    const tags = [lang, modeLbl];
    if (ST.roomAsset || ST.roomLocation) tags.push('已选场景');
    if (ST.hostAsset || ST.hostProfile) tags.push('已选主播');
    el.textContent = tags.join(' · ') + ' ▾';
  }

  async function refreshEstimate() {
    const effRes = ST.strategyId === 'cinema_1080p' ? '1080p' : '720p';
    const avgMin = ST.strategyId === 'fast_batch' ? '2–3 分钟' : '4–6 分钟';
    ST.estimate = {
      effective_resolution: effRes,
      cost_estimate: { avg_minutes: avgMin },
    };
    syncSummary();
    hostNotifyPreview();
  }

  function syncStepper() {
    const hasImg = ST.mainImages.length > 0;
    const s1 = document.getElementById('sfStep1Pill');
    const s1n = document.getElementById('sfStep1Num');
    const s2 = document.getElementById('sfStep2Pill');
    const s3 = document.getElementById('sfStep3Pill');
    const tip = document.getElementById('sfStepperTip');
    if (s1) {
      s1.classList.toggle('done', hasImg);
      s1.classList.toggle('active', !hasImg);
    }
    if (s1n) s1n.textContent = hasImg ? '✓' : '1';
    if (s2) {
      s2.classList.toggle('done', hasImg);
      s2.classList.toggle('active', false);
    }
    if (s3) s3.classList.toggle('active', hasImg);
    if (tip) {
      tip.textContent = hasImg
        ? (ST.sceneEngine === 'ab_compare'
          ? '✅ 已传图！点底部按钮先同时看两版定妆图，挑中哪版再出视频'
          : '✅ 已传图！风格、国家与画幅已配好，直接点底部蓝色按钮即可出片')
        : '先上传 1–4 张商品实拍图（或从 SKU 库 / 素材库选）即可开始';
    }
  }

  function syncSummary() {
    updateAdvSummaryText();
    syncStepper();
    const batchWrap = document.getElementById('sfBatchSegWrap');
    const batchOk = isSofaBatchAllowed();
    if (batchWrap) {
      batchWrap.style.display = batchOk ? 'inline-flex' : 'none';
      batchWrap.style.opacity = ST.sceneEngine === 'ab_compare' ? '0.45' : '1';
      if (!batchOk && ST.batchHooks > 1) ST.batchHooks = 1;
    }

    const speedChip = document.getElementById('sfStickySpeed');
    const ce = ST.estimate && ST.estimate.cost_estimate;
    if (speedChip) {
      if (ce && ce.avg_minutes) {
        speedChip.textContent = `⏱️ 预计 ${ce.avg_minutes} 出片`;
      } else {
        speedChip.textContent = '⏱️ 预计 4–6 分钟出片';
      }
    }
    const locked = isSofaModuleLocked();
    const statusChip = document.getElementById('sfStickyStatus');
    if (statusChip) {
      if (locked) {
        statusChip.className = 'badge b-gray';
        statusChip.textContent = '🔒 当前账号/后台未开启';
      } else if (!ST.mainImages.length) {
        statusChip.className = 'badge b-orange';
        statusChip.textContent = '还差一步：先传 1 张图';
      } else if (ST.sceneEngine === 'ab_compare') {
        statusChip.className = 'badge b-purple';
        statusChip.textContent = `⚖️ 双风格试拍就绪 (${ST.mainImages.length}图)`;
      } else {
        statusChip.className = 'badge b-green';
        statusChip.textContent = `✓ ${ST.mainImages.length} 张商品图已就绪`;
      }
    }
    const btn = document.getElementById('sfBtnSubmit');
    if (btn && !ST.submitting) {
      btn.disabled = locked;
      if (locked) {
        btn.textContent = '🔒 暂未开通使用权限';
      } else if (!ST.mainImages.length) {
        btn.textContent = '📸 先上传 1 张商品图';
      } else if (ST.sceneEngine === 'ab_compare') {
        btn.textContent = '⚖️ 试拍两版定妆图';
      } else if (ST.batchHooks > 1) {
        btn.textContent = '🔥 一次生成 3 版视频';
      } else if (ST.sceneEngine === 'dynamic_attr_v4') {
        btn.textContent = '✨ 开始生成视频';
      } else {
        btn.textContent = '🏠 开始生成视频';
      }
    }
  }

  function buildPayload() {
    return {
      product_name: (ST.skuProductName || '').trim(),
      sofa_type: ST.sofaType,
      selling_points: (document.getElementById('sfSellingPoints')?.value || '').trim(),
      sofa_dimensions: '',
      fabric_info: '',
      custom_options: ST.sofaType === 'made_to_order' ? Array.from(ST.selectedChips) : [],
      price_tier: 'mid_high',
      creative_notes: (document.getElementById('sfNotes')?.value || '').trim(),
      image_asset_ids: ST.mainImages.map(x => x.id),
      swatch_asset_ids: ST.swatchImages.map(x => x.id),
      room_asset_id: ST.roomAsset ? ST.roomAsset.id : null,
      location_id: (!ST.roomAsset && ST.roomLocation) ? ST.roomLocation.id : null,
      host_asset_id: ST.hostAsset ? ST.hostAsset.id : null,
      host_id: (!ST.hostAsset && ST.hostProfile) ? ST.hostProfile.id : null,
      outfit_id: (!ST.hostAsset && ST.hostProfile) ? (ST.hostProfile.outfit_id || null) : null,
      target_region: ST.region,
      playbook_id: ST.sofaType === 'made_to_order' && ST.playbookId === 'tactile_proof_ugc' ? 'custom_transform_magic' : ST.playbookId,
      buying_angle: ST.buyingAngle,
      human_presence: document.getElementById('sfHumanPresence')?.value || 'hands_and_sit',
      audio_mode: document.getElementById('sfAudioMode')?.value || 'native_vo',
      model_strategy: ST.strategyId,
      video_model_id: null,
      params: {
        duration: ST.duration,
        ratio: ST.ratio,
        resolution: (ST.estimate && ST.estimate.effective_resolution) || '720p',
        language: document.getElementById('sfLangSelect')?.value || '英文',
      },
      show_hook_text: Boolean(document.getElementById('sfOptHook')?.checked),
      show_subtitles: Boolean(document.getElementById('sfOptSub')?.checked),
      show_cta_card: Boolean(document.getElementById('sfOptCta')?.checked),
      anchor_review_mode: getReviewMode(),
      pause_for_anchor_review: getReviewMode() !== 'never',
      batch_hooks: ST.sceneEngine === 'ab_compare' ? 1 : ST.batchHooks,
      scene_engine: ST.sceneEngine,
      preflight_brief: null,
      preflight_script: null,
    };
  }

  async function uploadFiles(fileList, slot) {
    const files = Array.from(fileList || []).filter(f => f.type && f.type.startsWith('image/'));
    if (!files.length) return;
    for (const f of files) {
      if (slot === 'main' && ST.mainImages.length >= 6) { notify('最多上传 6 张商品图'); break; }
      if (slot === 'swatch' && ST.swatchImages.length >= 2) { notify('最多上传 2 张色卡'); break; }
      const fd = new FormData();
      fd.append('file', f);
      fd.append('title', f.name);
      fd.append('category', 'sofa_studio');
      fd.append('tags', `sofa_studio,${slot}`);
      try {
        const ast = await req('/api/v1/uploads', { method: 'POST', body: fd });
        const item = { id: ast.id, url: ast.content_url || `/api/v1/assets/${ast.id}/content`, filename: ast.filename || f.name };
        if (slot === 'main') ST.mainImages.push(item);
        else if (slot === 'swatch') ST.swatchImages.push(item);
        else if (slot === 'room') {
          ST.roomAsset = item;
          ST.roomLocation = null;
          renderRoomHostPreviews();
          syncSmartPilotBar();
          renderMarketPills();
          notify(`✅ 已上传拍摄场景图「${item.filename}」`);
        } else if (slot === 'host') {
          ST.hostAsset = item;
          ST.hostProfile = null;
          const hpSel = document.getElementById('sfHumanPresence');
          if (hpSel && (hpSel.value === 'product_only' || hpSel.value === 'hands_only')) {
            hpSel.value = 'hands_and_sit';
            notify('✅ 已上传人物图，已自动切为「自然微笑出镜」以让该人物生效');
          } else {
            notify(`✅ 已上传主播人物图「${item.filename}」`);
          }
          renderRoomHostPreviews();
          syncSmartPilotBar();
        }
      } catch (e) { notify('图片上传失败：' + e.message); }
    }
    renderImgGrids();
    await refreshEstimate();
    hostNotifyPreview();
  }

  async function runPreflight() {
    notify('💡 直接点击底部按钮即可自动生成分镜与视频');
  }

  function renderPreflightPanel() {}

  function clearSubmitRedirectTimer() {
    if (ST.submitRedirectTimer) {
      clearInterval(ST.submitRedirectTimer);
      ST.submitRedirectTimer = null;
    }
  }

  function showSubmitSuccessModal(res) {
    clearSubmitRedirectTimer();
    const isAb = Boolean(res.ab_group_id);
    const items = Array.isArray(res.items) ? res.items : [res];
    const first = items[0] || {};
    const titleEl = document.getElementById('sfSubmitDoneTitle');
    const descEl = document.getElementById('sfSubmitDoneDesc');
    const metaEl = document.getElementById('sfSubmitDoneMeta');
    const goBtn = document.getElementById('sfSubmitGoQueueBtn');
    const modal = document.getElementById('sfSubmitDoneModal');

    const summaryTxt = isAb
      ? `已同时提交「✨ 智能实景 + 🏠 经典客厅」2 个试拍任务，约 1 分钟后即可在任务队列并排对比两张定妆图`
      : items.length > 1
        ? `已成功提交 ${items.length} 版不同开头的视频任务，正在云端并行制作中`
        : `已成功提交至云端队列！AI 质检高分无硬伤将自动直出成片，无需重复点击提交`;

    if (titleEl) titleEl.textContent = isAb ? '✅ 双风格试拍已提交成功！' : '✅ 视频任务已提交成功！';
    if (descEl) descEl.textContent = summaryTxt;
    if (metaEl) {
      const idBadges = items.map(it => `<span class="badge b-gray mono" style="margin:2px;">${esc(it.id || '')}</span>`).join('');
      metaEl.innerHTML = `<div><b>${esc(first.name || '沙发爆款广告任务')}</b></div><div style="margin-top:4px;">${idBadges}</div>`;
    }

    // Also show persistent emerald bar above sticky bar in case user chooses to stay on this page
    const bar = document.getElementById('sfLastSubmitBar');
    const barTxt = document.getElementById('sfLastSubmitTxt');
    if (bar && barTxt) {
      barTxt.innerHTML = `<b>✅ 提交成功：</b>${esc(first.name || '')}（${items.length > 1 ? `共 ${items.length} 条` : esc(first.id || '')}）已进入云端制作队列，无需重复提交`;
      bar.style.display = 'flex';
    }

    if (modal) {
      modal.classList.add('open');
      let sec = 3;
      if (goBtn) goBtn.textContent = `📋 去任务队列看进度 (${sec}s)`;
      ST.submitRedirectTimer = setInterval(() => {
        sec -= 1;
        if (sec <= 0) {
          clearSubmitRedirectTimer();
          SFStudio.goQueueFromSuccess();
        } else if (goBtn) {
          goBtn.textContent = `📋 去任务队列看进度 (${sec}s)`;
        }
      }, 1000);
    }
  }

  async function submitTask() {
    if (ST.submitting) return;
    if (!ST.mainImages.length) {
      const card = document.getElementById('sfUploadCard');
      if (card) {
        card.scrollIntoView({ behavior: 'smooth', block: 'center' });
        card.classList.remove('sf-pulse-focus');
        void card.offsetWidth;
        card.classList.add('sf-pulse-focus');
      }
      notify('📸 先选 1 张商品实拍图（或点右上角「从 SKU 库选」）就能马上开始生成！');
      document.getElementById('sfMainFileInput')?.click();
      return;
    }
    ST.submitting = true;
    const btn = document.getElementById('sfBtnSubmit');
    if (btn) {
      btn.disabled = true;
      btn.textContent = '⏳ 正在提交到云端队列...';
    }
    try {
      const res = await req('/api/v1/sofa-studio/tasks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(buildPayload()),
      });
      if (res.ab_group_id) {
        notify('✅ 双风格试拍已提交！约 1 分钟后可在任务队列并排挑图');
      } else {
        notify(res.items ? `✅ 已成功提交 ${res.items.length} 版视频任务至队列！` : '✅ 视频任务提交成功！已进入云端制作队列');
      }
      if (typeof window._sfRefreshGlobalTasks === 'function') window._sfRefreshGlobalTasks();
      if (typeof window._sfRefreshMe === 'function') window._sfRefreshMe();
      showSubmitSuccessModal(res);
      // 2.5s cooldown on submit button to prevent accidental double-submit
      if (btn) btn.textContent = '✅ 已提交成功（已入队）';
      setTimeout(() => {
        ST.submitting = false;
        if (btn) btn.disabled = false;
        syncSummary();
      }, 2500);
    } catch (e) {
      ST.submitting = false;
      if (btn) btn.disabled = false;
      syncSummary();
      notify('❌ 提交失败：' + e.message);
    }
  }

  async function loadRecentTasks() {
    // Creation page no longer displays the in-page progress/video panel; tasks live cleanly in 任务队列.
    return;
  }

  async function watchTask() {
    clearInterval(ST.pollTimer);
    ST.pollTimer = null;
  }

  async function fetchActiveTask() {
    return;
  }

  function renderRightRunPanel() {
    return;
  }

  function renderLivePreview(frame, dim, safeZoneHtml) {
    const hero = ST.mainImages[0];
    const m = (ST.catalog.markets || []).find(x => x.code === ST.region) || { flag: '🇺🇸', name: '北美市场', code: 'US' };
    const showHook = Boolean(document.getElementById('sfOptHook')?.checked);
    const showSub = Boolean(document.getElementById('sfOptSub')?.checked);
    const hookTxt = (ST.preflight && ST.preflight.script && ST.preflight.script.hook_overlay_text)
      || (ST.buyingAngle === 'save_vs_replace' ? 'Why buy a new chair when this upgrades it?' : 'Stop settling for slipping flat cushions 👀');
    const subTxt = (ST.preflight && ST.preflight.script && ST.preflight.script.shots && ST.preflight.script.shots[0] && ST.preflight.script.shots[0].caption_short)
      || (ST.sofaType === 'made_to_order' ? 'Custom Size & 100+ Fabrics' : 'Thick Cloud Bounce · Zero Slip');

    const shotStrip = document.getElementById('vpShotStrip');
    if (shotStrip) shotStrip.style.display = 'none';
    const foot = document.getElementById('vpFootHint');
    if (foot) {
      const shortM = m.name.split(' ')[0].replace('市场', '');
      const styleLbl = ST.sceneEngine === 'ab_compare' ? '双风格试拍' : ST.sceneEngine === 'stable_v3' ? '经典客厅稳拍' : '智能百搭实景';
      foot.textContent = `${m.flag} ${shortM} · ${styleLbl} · ${ST.ratio} · ${ST.duration}s — 红色虚线为平台遮挡参考区，成片导出时自动隐藏`;
    }

    frame.innerHTML = `
      ${hero ? `<img class="vp-bg-img" src="${esc(hero.url)}" alt="" />` : `<div style="position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:20px;text-align:center;color:#94a3b8;gap:8px;"><div style="font-size:32px;">🛋️</div><div style="font-size:12.5px;font-weight:700;color:#e2e8f0;">上传商品图即可预览</div><div style="font-size:11px;">支持拖拽 / Ctrl+V 粘贴 / SKU库 / 素材库</div></div>`}
      <div class="vp-scrim-top"></div>
      <div class="vp-scrim-bot"></div>
      ${showHook ? `<div style="position:absolute;top:15%;left:10px;right:16%;z-index:6;background:rgba(15,23,42,0.78);border-left:3px solid #38bdf8;color:#fff;font-size:11px;font-weight:800;padding:5px 8px;border-radius:6px;">${esc(hookTxt)}</div>` : ''}
      ${showSub ? `<div style="position:absolute;bottom:28%;left:10px;right:16%;z-index:6;text-align:center;color:#fff;font-size:11.5px;font-weight:800;background:rgba(0,0,0,0.48);padding:4px 8px;border-radius:7px;text-shadow:0 2px 6px rgba(0,0,0,0.9);">${esc(subTxt)}</div>` : ''}
      ${safeZoneHtml}
    `;
  }

  function formatSkuDetail(p) {
    const base = (p.detail || (Array.isArray(p.selling_points) ? p.selling_points.join('；') : '') || '').trim();
    const specParts = [];
    if (p.price_display && !base.includes(p.price_display)) specParts.push(`售价：${p.price_display}`);
    const extra = p.extra_specs && typeof p.extra_specs === 'object' ? p.extra_specs : {};
    Object.entries(extra).forEach(([k, v]) => {
      if (v == null || v === '') return;
      const valStr = Array.isArray(v) ? v.join(' / ') : String(v);
      if (!base.includes(valStr)) specParts.push(`${k}：${valStr}`);
    });
    if (!specParts.length) return base;
    return base ? `${base}\n规格信息：${specParts.join(' · ')}` : `规格信息：${specParts.join(' · ')}`;
  }

  function renderSkuPickerList() {
    const q = (document.getElementById('sfSkuSearchInp')?.value || '').trim().toLowerCase();
    const allItems = Object.values(ST.skuCatalogMap || {});
    const items = allItems.filter(p => {
      if (!q) return true;
      const hay = [p.name, p.category, p.market, p.price_display, p.detail, ...(p.selling_points || []), JSON.stringify(p.extra_specs || {})].join(' ').toLowerCase();
      return hay.includes(q);
    });
    const cnt = document.getElementById('sfSkuCountLbl');
    if (cnt) cnt.textContent = q ? `找到 ${items.length} / ${allItems.length} 个 SKU` : `共 ${allItems.length} 个商品 SKU`;
    const listEl = document.getElementById('sfSkuListWrap');
    if (!listEl) return;
    if (!items.length) {
      listEl.innerHTML = `<div style="text-align:center;padding:30px 16px;color:var(--text-muted);">
        <div style="font-size:26px;margin-bottom:6px;">📦</div>
        <div style="font-weight:700;color:var(--text-sub);">${allItems.length ? '没有匹配关键词的 SKU' : 'SKU 库暂无商品'}</div>
        <div style="font-size:12px;margin-top:4px;">请直接上传商品实拍图，或点击右上角「＋ 新建 SKU」入库后一键复用</div>
      </div>`;
      return;
    }
    listEl.innerHTML = `<div class="sku-pick-grid">${items.map(p => {
      const firstId = (p.images && p.images[0] && (p.images[0].asset_id || p.images[0].id)) || (p.image_asset_ids && p.image_asset_ids[0]);
      const thumb = (p.images && p.images[0] && (p.images[0].url || p.images[0].content_url))
        || (firstId ? `/api/v1/assets/${firstId}/content` : '');
      const imgCnt = (p.images && p.images.length) || (p.image_asset_ids && p.image_asset_ids.length) || 0;
      const isSel = ST.selectedSkuId === p.id;
      const detailTxt = formatSkuDetail(p) || '点击导入该 SKU 商品图与卖点';
      return `
        <button type="button" class="sku-pick-card ${isSel ? 'selected' : ''}" onclick="SFStudio.importSkuById('${esc(p.id)}')">
          <div class="sku-pick-thumb">
            ${thumb ? `<img src="${esc(thumb)}" loading="lazy" alt="${esc(p.name)}" />` : '🛋️'}
            <span class="sku-pick-cnt">${imgCnt} 图</span>
          </div>
          <div class="sku-pick-info">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
              <div class="sku-pick-name">${esc(p.name)}</div>
              ${isSel ? `<span class="badge b-primary" style="padding:1px 6px;">已选</span>` : ''}
            </div>
            <div style="display:flex;gap:4px;flex-wrap:wrap;">
              ${p.category ? `<span class="badge b-gray" style="font-size:10px;padding:1px 6px;">${esc(p.category)}</span>` : ''}
              ${p.price_display ? `<span class="badge b-green" style="font-size:10px;padding:1px 6px;">${esc(p.price_display)}</span>` : ''}
              ${p.market ? `<span class="badge b-cyan" style="font-size:10px;padding:1px 6px;">${esc(p.market)}</span>` : ''}
            </div>
            <div class="sku-pick-detail">${esc(detailTxt)}</div>
          </div>
        </button>`;
    }).join('')}</div>`;
  }

  async function openSkuPicker() {
    try {
      const res = await req('/api/v1/products');
      const items = res.items || (Array.isArray(res) ? res : []);
      ST.skuCatalogMap = {};
      items.forEach(p => { if (p && p.id) ST.skuCatalogMap[p.id] = p; });

      const modal = document.getElementById('studioPickModal');
      const box = modal?.querySelector('.modal-box');
      if (box) box.style.maxWidth = '720px';
      const title = document.getElementById('spTitle') || document.getElementById('studioPickTitle');
      const body = document.getElementById('spBody') || document.getElementById('studioPickBody');
      if (!modal || !body) { notify('❌ 未找到 SKU 弹窗容器，请刷新页面重试'); return; }
      if (title) title.textContent = '📦 从 SKU 库选择商品（一键导入图片与卖点）';
      body.innerHTML = `
        <div style="display:flex;gap:8px;align-items:center;margin-bottom:10px;">
          <input type="text" id="sfSkuSearchInp" oninput="SFStudio.filterSkuPicker()" placeholder="🔍 搜索 SKU 名称、卖点或目标市场..." />
          <button type="button" class="btn btn-secondary btn-sm" style="white-space:nowrap;" onclick="document.getElementById('studioPickModal').classList.remove('open');if(typeof openAssetSub==='function')openAssetSub('products');if(typeof openProductModal==='function')openProductModal();">＋ 新建 SKU</button>
        </div>
        <div id="sfSkuListWrap"></div>
        <div style="display:flex;justify-content:space-between;align-items:center;margin-top:10px;padding-top:9px;border-top:1px solid var(--border);font-size:11.5px;color:var(--text-muted);">
          <span id="sfSkuCountLbl">共 ${items.length} 个商品 SKU</span>
          <button type="button" class="btn btn-secondary btn-sm" onclick="document.getElementById('studioPickModal').classList.remove('open')">关闭</button>
        </div>`;
      renderSkuPickerList();
      modal.classList.add('open');
      setTimeout(() => document.getElementById('sfSkuSearchInp')?.focus(), 50);
    } catch (e) { notify('❌ 加载 SKU 库失败：' + e.message); }
  }

  function renderAssetLibGrid() {
    const q = (document.getElementById('sfAssetSearchInp')?.value || '').trim().toLowerCase();
    const cat = ST.assetLibFilter || 'all';
    const pickedIds = new Set(ST.mainImages.map(x => x.id));
    const filtered = (ST.assetLibList || []).filter(a => {
      if (cat === 'upload' && a.category === 'generated') return false;
      if (cat === 'generated' && a.category !== 'generated') return false;
      if (!q) return true;
      const hay = [a.title, a.name, a.filename, a.category, ...(a.tags || [])].join(' ').toLowerCase();
      return hay.includes(q);
    });
    const cntEl = document.getElementById('sfAssetPickCount');
    if (cntEl) cntEl.textContent = `已选 ${ST.mainImages.length} / 6 张 · 当前展示 ${filtered.length} 张素材图`;
    const grid = document.getElementById('sfAssetLibGrid');
    if (!grid) return;
    if (!filtered.length) {
      grid.innerHTML = `<div style="text-align:center;padding:32px 16px;color:var(--text-muted);">
        <div style="font-size:26px;margin-bottom:6px;">🗂️</div>
        <div style="font-weight:700;color:var(--text-sub);">没有匹配的图片素材</div>
        <div style="font-size:12px;margin-top:4px;">可切换筛选标签、修改关键词，或直接上传本地商品图</div>
      </div>`;
      return;
    }
    grid.innerHTML = `<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(122px,1fr));gap:9px;max-height:400px;overflow-y:auto;padding:2px;">
      ${filtered.map(a => {
        const aid = a.asset_id || a.id;
        const url = a.url || a.content_url || `/api/v1/assets/${aid}/content`;
        const isSel = pickedIds.has(aid);
        const selIdx = isSel ? ST.mainImages.findIndex(x => x.id === aid) + 1 : 0;
        const lbl = a.title || a.filename || aid;
        return `
          <div onclick="SFStudio.toggleAssetLibPick('${esc(aid)}')" style="cursor:pointer;border:2px solid ${isSel ? 'var(--primary)' : 'var(--border)'};border-radius:10px;overflow:hidden;background:${isSel ? 'var(--primary-soft)' : '#fff'};position:relative;transition:all 0.12s;">
            <div style="aspect-ratio:1;background:#f1f5f9;position:relative;overflow:hidden;">
              <img src="${esc(url)}" loading="lazy" alt="${esc(lbl)}" style="width:100%;height:100%;object-fit:cover;display:block;" />
              ${isSel ? `<span style="position:absolute;top:5px;right:5px;background:var(--primary);color:#fff;font-size:10.5px;font-weight:800;padding:2px 7px;border-radius:99px;box-shadow:0 2px 6px rgba(0,0,0,0.22);">✓ #${selIdx}</span>` : ''}
            </div>
            <div style="padding:5px 7px;font-size:11px;font-weight:700;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;" title="${esc(lbl)}">${esc(lbl)}</div>
          </div>`;
      }).join('')}
    </div>`;
  }

  async function openAssetLibPicker() {
    try {
      const res = await req('/api/v1/assets?kind=image&limit=150');
      const items = res.items || (Array.isArray(res) ? res : []);
      // Sort user product/upload photos ahead of AI-generated keyframes for faster picking
      items.sort((a, b) => {
        const score = x => x.category === 'product' ? 0 : x.category === 'generated' ? 2 : 1;
        return score(a) - score(b);
      });
      ST.assetLibList = items;
      ST.assetLibFilter = 'all';

      const modal = document.getElementById('studioPickModal');
      const box = modal?.querySelector('.modal-box');
      if (box) box.style.maxWidth = '760px';
      const title = document.getElementById('spTitle') || document.getElementById('studioPickTitle');
      const body = document.getElementById('spBody') || document.getElementById('studioPickBody');
      if (!modal || !body) { notify('❌ 未找到素材库弹窗容器'); return; }
      if (title) title.textContent = '🗂️ 从企业素材库选择商品图片（支持多选，最多 6 张）';
      body.innerHTML = `
        <div style="display:flex;gap:8px;align-items:center;margin-bottom:10px;flex-wrap:wrap;">
          <input type="text" id="sfAssetSearchInp" style="flex:1;min-width:180px;" oninput="SFStudio.filterAssetLibPicker()" placeholder="🔍 搜索图片名称、标签..." />
          <div style="display:flex;gap:5px;">
            <button type="button" class="pill active" id="sfAssetTabAll" onclick="SFStudio.setAssetLibFilter('all')">全部图片</button>
            <button type="button" class="pill" id="sfAssetTabUpload" onclick="SFStudio.setAssetLibFilter('upload')">实拍 / 上传</button>
            <button type="button" class="pill" id="sfAssetTabGen" onclick="SFStudio.setAssetLibFilter('generated')">AI 生成图</button>
          </div>
        </div>
        <div id="sfAssetLibGrid"></div>
        <div style="display:flex;justify-content:space-between;align-items:center;margin-top:10px;padding-top:9px;border-top:1px solid var(--border);font-size:11.5px;color:var(--text-muted);">
          <span id="sfAssetPickCount">已选 ${ST.mainImages.length} / 6 张</span>
          <button type="button" class="btn btn-primary btn-sm" onclick="document.getElementById('studioPickModal').classList.remove('open')">完成选择</button>
        </div>`;
      renderAssetLibGrid();
      modal.classList.add('open');
      setTimeout(() => document.getElementById('sfAssetSearchInp')?.focus(), 50);
    } catch (e) { notify('❌ 加载企业素材库失败：' + e.message); }
  }

  async function openLocationPicker() {
    try {
      const res = await req('/api/v1/locations');
      const items = res.items || (Array.isArray(res) ? res : []);
      ST.locationCatalogMap = {};
      items.forEach(l => { if (l && l.id) ST.locationCatalogMap[l.id] = l; });

      const modal = document.getElementById('studioPickModal');
      const box = modal?.querySelector('.modal-box');
      if (box) box.style.maxWidth = '720px';
      const title = document.getElementById('spTitle') || document.getElementById('studioPickTitle');
      const body = document.getElementById('spBody') || document.getElementById('studioPickBody');
      if (!modal || !body) { notify('❌ 未找到场景库弹窗容器'); return; }
      if (title) title.textContent = '🏛️ 从拍摄场景库选择实景（选中后本次锁定此拍摄场地）';
      const curLocId = ST.roomLocation ? ST.roomLocation.id : null;
      body.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;gap:8px;flex-wrap:wrap;">
          <span style="font-size:12px;color:var(--text-sub);">共 ${items.length} 个可用拍摄场景 · 点击任意场景即可选用</span>
          <div style="display:flex;gap:6px;">
            ${(ST.roomAsset || ST.roomLocation) ? `<button type="button" class="btn btn-secondary btn-sm" onclick="SFStudio.clearSingle('room');document.getElementById('studioPickModal').classList.remove('open');notify('已恢复 AI 自动配实景');">🤖 恢复 AI 自动配景</button>` : ''}
            <button type="button" class="btn btn-soft btn-sm" onclick="document.getElementById('studioPickModal').classList.remove('open');if(typeof openAssetSub==='function')openAssetSub('locations');">＋ 管理/新建场景</button>
          </div>
        </div>
        ${items.length ? `<div class="sku-pick-grid">${items.map(l => {
          const thumb = l.preview_url || (l.image_asset_id ? `/api/v1/assets/${l.image_asset_id}/content` : '');
          const isSel = curLocId === l.id;
          return `
            <button type="button" class="sku-pick-card ${isSel ? 'selected' : ''}" onclick="SFStudio.selectLocationById('${esc(l.id)}')">
              <div class="sku-pick-thumb">
                ${thumb ? `<img src="${esc(thumb)}" loading="lazy" alt="${esc(l.name)}" />` : '🏡'}
              </div>
              <div class="sku-pick-info">
                <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
                  <div class="sku-pick-name">${esc(l.name)}</div>
                  ${isSel ? `<span class="badge b-primary" style="padding:1px 6px;">当前已选</span>` : ''}
                </div>
                ${l.tag ? `<div style="display:flex;gap:4px;flex-wrap:wrap;"><span class="badge b-cyan" style="font-size:10px;padding:1px 6px;">${esc(l.tag)}</span></div>` : ''}
                <div class="sku-pick-detail">点击锁定该实景场地作为本次拍摄背景</div>
              </div>
            </button>`;
        }).join('')}</div>` : `<div style="text-align:center;padding:30px;color:var(--text-muted);">拍摄场景库暂无场景，请点击右上角新建或直接本地上传背景图</div>`}
        <div style="display:flex;justify-content:flex-end;margin-top:10px;padding-top:9px;border-top:1px solid var(--border);">
          <button type="button" class="btn btn-secondary btn-sm" onclick="document.getElementById('studioPickModal').classList.remove('open')">关闭</button>
        </div>`;
      modal.classList.add('open');
    } catch (e) { notify('❌ 加载拍摄场景库失败：' + e.message); }
  }

  function renderHostPickerList() {
    const wrap = document.getElementById('sfHostPickList');
    if (!wrap) return;
    const items = Object.values(ST.hostCatalogMap || {});
    if (!items.length) {
      wrap.innerHTML = `<div style="text-align:center;padding:30px;color:var(--text-muted);">主播&amp;音色库暂无主播，请点击右上角新建或直接本地上传人物图</div>`;
      return;
    }
    const curHostId = ST.hostProfile ? ST.hostProfile.id : null;
    wrap.innerHTML = `<div style="display:grid;gap:10px;max-height:420px;overflow-y:auto;padding:2px;">
      ${items.map(h => {
        const outfits = Array.isArray(h.outfits) ? h.outfits : [];
        const pickedOutfit = ST.hostOutfitDraft[h.id] || (curHostId === h.id && ST.hostProfile.outfit_id) || h.default_outfit || (outfits[0] && outfits[0].id) || '';
        const pickedOutfitObj = outfits.find(o => o.id === pickedOutfit);
        // Picked outfit's own image wins, so switching 穿搭 visibly changes the portrait.
        const thumb = (pickedOutfitObj && pickedOutfitObj.preview_url)
          || h.preview_url || (h.image_asset_id ? `/api/v1/assets/${h.image_asset_id}/content` : '');
        const isSel = curHostId === h.id;
        return `
          <div style="border:1.5px solid ${isSel ? 'var(--primary)' : 'var(--border)'};border-radius:12px;padding:11px 12px;background:${isSel ? 'var(--primary-soft)' : '#fff'};display:flex;gap:12px;align-items:flex-start;">
            <div style="width:74px;height:90px;border-radius:9px;overflow:hidden;background:#f1f5f9;border:1px solid var(--border);flex-shrink:0;display:grid;place-items:center;">
              ${thumb ? `<img src="${esc(thumb)}" style="width:100%;height:100%;object-fit:cover;display:block;" alt="${esc(h.name)}" />` : '<span style="font-size:26px;">🧑</span>'}
            </div>
            <div style="flex:1;min-width:0;">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
                <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                  <b style="font-size:13.5px;color:#0f172a;">${esc(h.name)}</b>
                  ${isSel ? `<span class="badge b-primary">当前已选</span>` : ''}
                </div>
                <button type="button" class="btn btn-primary btn-sm" onclick="SFStudio.selectHostById('${esc(h.id)}')">选用该主播</button>
              </div>
              ${h.tag ? `<div style="font-size:11.6px;color:var(--text-sub);margin-top:3px;">${esc(h.tag)}</div>` : ''}
              ${outfits.length ? `
                <div style="margin-top:8px;">
                  <div style="font-size:11px;font-weight:700;color:var(--text-muted);margin-bottom:5px;">选择该主播穿搭造型：</div>
                  <div style="display:flex;gap:5px;flex-wrap:wrap;">
                    ${outfits.map(o => `
                      <button type="button" class="pill ${pickedOutfit === o.id ? 'active' : ''}" style="font-size:11px;padding:3px 9px;" onclick="SFStudio.pickHostOutfitInModal('${esc(h.id)}','${esc(o.id)}')">${esc(o.label || o.id)}</button>
                    `).join('')}
                  </div>
                </div>` : ''}
            </div>
          </div>`;
      }).join('')}
    </div>`;
  }

  async function openHostPicker() {
    try {
      const res = await req('/api/v1/hosts');
      const items = res.items || (Array.isArray(res) ? res : []);
      ST.hostCatalogMap = {};
      items.forEach(h => {
        if (h && h.id) {
          ST.hostCatalogMap[h.id] = h;
          if (!ST.hostOutfitDraft[h.id]) {
            ST.hostOutfitDraft[h.id] = (ST.hostProfile && ST.hostProfile.id === h.id && ST.hostProfile.outfit_id) || h.default_outfit || '';
          }
        }
      });

      const modal = document.getElementById('studioPickModal');
      const box = modal?.querySelector('.modal-box');
      if (box) box.style.maxWidth = '720px';
      const title = document.getElementById('spTitle') || document.getElementById('studioPickTitle');
      const body = document.getElementById('spBody') || document.getElementById('studioPickBody');
      if (!modal || !body) { notify('❌ 未找到主播库弹窗容器'); return; }
      if (title) title.textContent = '🎤 从主播&音色库选择出镜主播';
      body.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;gap:8px;flex-wrap:wrap;">
          <span style="font-size:12px;color:var(--text-sub);">共 ${items.length} 位可用主播 · 选好穿搭后点击「选用该主播」</span>
          <div style="display:flex;gap:6px;">
            ${(ST.hostAsset || ST.hostProfile) ? `<button type="button" class="btn btn-secondary btn-sm" onclick="SFStudio.clearSingle('host');document.getElementById('studioPickModal').classList.remove('open');notify('已恢复 AI 自动安排出镜');">🤖 恢复 AI 自动安排</button>` : ''}
            <button type="button" class="btn btn-soft btn-sm" onclick="document.getElementById('studioPickModal').classList.remove('open');if(typeof openAssetSub==='function')openAssetSub('hosts');">＋ 管理/新建主播</button>
          </div>
        </div>
        <div id="sfHostPickList"></div>
        <div style="display:flex;justify-content:flex-end;margin-top:10px;padding-top:9px;border-top:1px solid var(--border);">
          <button type="button" class="btn btn-secondary btn-sm" onclick="document.getElementById('studioPickModal').classList.remove('open')">关闭</button>
        </div>`;
      renderHostPickerList();
      modal.classList.add('open');
    } catch (e) { notify('❌ 加载主播&音色库失败：' + e.message); }
  }

  async function openReviewModal(taskId) {
    const modal = document.getElementById('sfReviewModal');
    const body = document.getElementById('sfReviewModalBody');
    const title = document.getElementById('sfReviewModalTitle');
    const sub = document.getElementById('sfReviewModalSub');
    if (!modal || !body) { notify('审核弹窗容器未挂载，请刷新页面'); return; }
    modal.classList.add('open');
    body.innerHTML = '<div style="padding:36px;text-align:center;color:var(--text-muted);">🔄 正在加载锁形定妆图与导演分镜台词...</div>';
    try {
      if (!ST.catalog.available_video_models || !ST.catalog.available_video_models.length) {
        ST.catalog = await req('/api/v1/sofa-studio/catalog').catch(() => ST.catalog);
      }
      const t = await req(`/api/v1/sofa-studio/tasks/${taskId}`);
      ST.reviewTask = t;
      const steps = t.steps || [];
      const s1 = steps.find(x => x.step_key === 'sofa_step1_brief_diagnose') || {};
      const s2 = steps.find(x => x.step_key === 'sofa_step2_director_script') || {};
      const s3 = steps.find(x => x.step_key === 'sofa_step3_scene_anchors') || {};
      const brief = s1.output_contract || {};
      const script = s2.output_contract || {};
      const anchors = s3.output_contract || {};
      const vt = brief.visual_truth || {};
      const diag = brief.commercial_diagnosis || {};
      const audit = anchors.fidelity_audit || s3.validation_report || {};
      const origIds = ((t.input_snapshot || {}).image_asset_ids || []).slice(0, 3);

      ST.reviewEditedShots = (script.shots || []).map(sh => ({
        shot_no: sh.shot_no,
        voiceover: sh.voiceover || '',
        caption_short: sh.caption_short || '',
        visual_physics: sh.visual_physics || '',
      }));

      if (title) title.textContent = `🖼️ 出片前确认 · ${t.name}`;
      if (sub) sub.textContent = `只看左边原图和右边定妆图——商品像、背景干净就点右下角生成视频，英文台词 AI 已写好一般不用改`;

      const anchorCards = [];
      if (anchors.master_anchor_asset_id) {
        anchorCards.push({ key: 'master', label: 'AI 拍的定妆主图（视频就按这张来拍）', aid: anchors.master_anchor_asset_id });
      }
      (anchors.custom_variant_anchors || []).forEach(c => {
        anchorCards.push({ key: 'custom_' + c.variant_no, label: '🎨 定制配色预览：' + (c.variant_name || c.variant_no), aid: c.asset_id });
      });
      (anchors.shot_keyframes || []).forEach(k => {
        anchorCards.push({ key: 'shot_' + k.shot_no, label: `🎞️ 第 ${k.shot_no} 镜首帧画面`, aid: k.asset_id });
      });

      const hasModelOpts = Array.isArray(ST.catalog.available_video_models) && ST.catalog.available_video_models.length > 0;
      const modelOpts = hasModelOpts ? ST.catalog.available_video_models.map(m =>
        `<option value="${esc(m.id)}">${esc(m.label)} (${esc(m.resolution)})</option>`
      ).join('') : '';

      // Plain-Chinese checkup verdict & one-click AI fix directive
      const fScore = Number(audit.fidelity_score || 0);
      const hasHard = Boolean(
        audit.has_hard_defect
        || audit.form_factor_match === false
        || audit.no_competing_background_furniture === false
        || audit.text_watermark_removed === false
        || audit.scene_attribute_match === false
      );
      const defects = Array.isArray(audit.defects_found) ? audit.defects_found.filter(Boolean) : [];
      const hardDefects = Array.isArray(audit.hard_defects_zh) ? audit.hard_defects_zh.filter(Boolean) : [];
      const aiFixDirective = String(audit.repair_directive_en || '').trim() || defects.join('; ');
      ST.reviewAiFixDirective = aiFixDirective;

      const verdictTone = hasHard
        ? { bg: 'linear-gradient(135deg,#fff7ed,#fff1f2)', bd: '#fdba74', titleColor: '#c2410c', headline: `⚠️ AI 体检发现明显问题${fScore ? `（还原度 ${fScore} 分）` : ''}，建议先点下面按钮一键修图` }
        : (fScore >= 82 || !fScore)
          ? { bg: 'linear-gradient(135deg,#ecfdf5,#f0f9ff)', bd: '#6ee7b7', titleColor: '#047857', headline: `✅ AI 体检通过${fScore ? `（还原度 ${fScore} 分）` : ''}：商品像、背景干净，可以直接点右下角开始生成视频` }
          : { bg: 'linear-gradient(135deg,#eff6ff,#fffbeb)', bd: '#93c5fd', titleColor: '#1d4ed8', headline: `👍 整体没变形${fScore ? `（还原度 ${fScore} 分）` : ''}：你肉眼看图顺眼就可以直接放行，想更完美可点一键重画` };

      const plainSummary = String(audit.plain_summary_zh || '').trim()
        || (hardDefects.length ? `主要问题：${hardDefects.join('；')}` : defects.length ? `小提醒：${defects.join('；')}` : '商品款式、颜色与拍摄背景均符合投放标准，可直接生成视频。');

      const checkPills = [
        audit.form_factor_match === false
          ? '<span class="badge b-rose">❌ 商品款式有点变样</span>'
          : '<span class="badge b-green">✅ 商品款式没变形</span>',
        audit.no_competing_background_furniture === false
          ? '<span class="badge b-orange">⚠️ 背景角落多画了别的家具</span>'
          : '<span class="badge b-green">✅ 背景干净无多余沙发</span>',
        audit.text_watermark_removed === false
          ? '<span class="badge b-orange">⚠️ 原图文字水印未清净</span>'
          : '<span class="badge b-green">✅ 原图文字水印已清净</span>',
      ];
      if (audit.scene_attribute_match !== undefined) {
        checkPills.push(
          audit.scene_attribute_match === false
            ? '<span class="badge b-orange">⚠️ 场景不太搭</span>'
            : '<span class="badge b-green">✅ 拍摄场景很搭</span>'
        );
      }

      const quickFixPresets = [
        '去掉背景里所有多余的沙发和其他椅子，只保留主角商品',
        '严格按原图修正绑带/系带的数量和位置，不要多画',
        '自然窗光更柔和明亮，还原商品原本真实颜色',
      ];

      body.innerHTML = `
        <!-- AI 大白话体检结论卡（3秒看懂要不要改） -->
        <div style="background:${verdictTone.bg};border:1.5px solid ${verdictTone.bd};border-radius:12px;padding:12px 14px;margin-bottom:14px;">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
            <b style="font-size:13.6px;color:${verdictTone.titleColor};">${verdictTone.headline}</b>
            <span class="badge b-purple">商品识别：${esc(vt.exact_product_name_zh || t.name)}</span>
          </div>
          <div style="font-size:12.6px;color:#1e293b;margin-top:6px;line-height:1.55;">
            <b>AI 一句话建议：</b>${esc(plainSummary)}
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;align-items:center;">
            ${checkPills.join('')}
            ${aiFixDirective ? `
              <button type="button" class="btn btn-primary btn-sm" id="sfRevAutoFixBtn" style="margin-left:auto;background:linear-gradient(135deg,#f59e0b,#ea580c);font-size:11.6px;padding:5px 11px;" onclick="SFStudio.autoFixMasterInReview('${t.id}')">✨ 按 AI 建议一键修图重画</button>
            ` : ''}
          </div>
        </div>

        <!-- 第 1 步：原图 vs 定妆图直观对比 -->
        <div style="display:grid;grid-template-columns:210px minmax(0,1fr);gap:14px;margin-bottom:14px;align-items:start;">
          <div style="background:var(--surface-2);border:1px solid var(--border);border-radius:12px;padding:10px;">
            <div style="font-size:12px;font-weight:800;margin-bottom:8px;color:var(--text-sub);">📦 你上传的原图 (${origIds.length}张)</div>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;">
              ${origIds.map(oid => `<a href="/api/v1/assets/${esc(oid)}/content" target="_blank"><img src="/api/v1/assets/${esc(oid)}/content" style="width:100%;aspect-ratio:1;object-fit:cover;border-radius:8px;border:1px solid var(--border);display:block;" /></a>`).join('')}
            </div>
            <div style="font-size:11px;color:var(--text-muted);margin-top:6px;">点图片可看高清原图</div>
          </div>

          <div>
            <div style="font-size:12.8px;font-weight:800;margin-bottom:8px;">第 1 步：对照左边原图，看右边 AI 拍的定妆图「像不像」</div>
            <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px;">
              ${anchorCards.map(c => `
                <div style="border:1.5px solid var(--border);border-radius:12px;overflow:hidden;background:#fff;">
                  <a href="/api/v1/assets/${esc(c.aid)}/content" target="_blank" title="点击查看大图">
                    <img src="/api/v1/assets/${esc(c.aid)}/content" style="width:100%;max-height:300px;object-fit:contain;background:#0f172a;display:block;" />
                  </a>
                  <div style="padding:8px 10px;">
                    <div style="font-size:11.8px;font-weight:800;margin-bottom:6px;">${esc(c.label)}</div>
                    <div style="display:flex;gap:4px;flex-wrap:wrap;margin-bottom:6px;">
                      ${quickFixPresets.map(p => `<button type="button" style="border:1px solid var(--border);background:var(--surface-2);color:var(--text-sub);border-radius:6px;padding:2px 6px;font-size:10.5px;cursor:pointer;" onclick="const el=document.getElementById('sfRedrawInp_${esc(c.key)}');if(el){el.value=${JSON.stringify(p).replace(/"/g, '&quot;')};el.focus();}">+ ${esc(p.slice(0, 10))}…</button>`).join('')}
                    </div>
                    <div style="display:flex;gap:5px;">
                      <input type="text" id="sfRedrawInp_${esc(c.key)}" style="font-size:11.3px;padding:4px 7px;" placeholder="不满意？用大白话写怎么改..." />
                      <button type="button" class="btn btn-secondary btn-sm" style="white-space:nowrap;padding:4px 8px;font-size:11px;" onclick="SFStudio.redrawInReview('${t.id}','${esc(c.key)}')">🎨 重画定妆</button>
                    </div>
                  </div>
                </div>
              `).join('')}
            </div>
          </div>
        </div>

        <!-- 第 2 步：大白话中文故事线（英文台词默认折叠，看不懂完全不用改！） -->
        <div style="background:var(--surface-2);border:1px solid var(--border);border-radius:12px;padding:11px 13px;margin-bottom:14px;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
            <b style="font-size:12.8px;">第 2 步：视频大白话内容预览 <span style="font-weight:500;color:var(--text-sub);font-size:11.8px;">（AI 已按海外爆款写好英文口播，看不懂可直接跳过）</span></b>
            ${script.hook_overlay_text_zh ? `<span class="badge b-primary">开头大字：${esc(script.hook_overlay_text_zh)}</span>` : ''}
          </div>
          <div style="display:grid;gap:6px;">
            ${(script.shots || []).map((sh, idx) => {
              const zhLine = sh.voiceover_zh || sh.conversion_reason || sh.retention_reason || '展示商品真实质感与使用体验';
              return `
                <div style="background:#fff;border:1px solid var(--border);border-radius:8px;padding:7px 10px;font-size:12px;line-height:1.5;">
                  <span class="badge b-primary mono" style="margin-right:6px;">第${sh.shot_no || (idx + 1)}镜 · ${Number(sh.start_sec).toFixed(1)}–${Number(sh.end_sec).toFixed(1)}s</span>
                  <b style="color:#0f172a;">${esc(zhLine)}</b>
                  ${sh.voiceover ? `<div style="font-size:11px;color:var(--text-muted);margin-top:2px;">外语原声：“${esc(sh.voiceover)}”${sh.caption_short ? ` ｜ 屏幕短字：${esc(sh.caption_short)}` : ''}</div>` : ''}
                </div>
              `;
            }).join('')}
          </div>

          <details style="margin-top:10px;border-top:1px dashed var(--border);padding-top:8px;">
            <summary style="font-size:11.8px;font-weight:700;color:var(--primary);cursor:pointer;">✏️ 想手动微调英文台词、短字幕或分镜细节？点此展开高级编辑（一般不用改） ▾</summary>
            <div style="margin-top:9px;">
              <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px;flex-wrap:wrap;">
                <span style="font-size:11.5px;color:var(--text-sub);font-weight:700;">顶部 Hook 英文标题：</span>
                <input type="text" id="sfRevHookInput" style="width:280px;font-size:12px;padding:4px 8px;" value="${esc(script.hook_overlay_text || '')}" />
              </div>
              <div style="display:grid;gap:8px;max-height:260px;overflow-y:auto;padding-right:4px;">
                ${(script.shots || []).map((sh, idx) => `
                  <div style="border:1px solid var(--border);border-radius:9px;padding:8px 10px;background:#fff;">
                    <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;margin-bottom:5px;">
                      <span class="badge b-primary mono">镜${sh.shot_no || (idx + 1)} · ${Number(sh.start_sec).toFixed(1)}s–${Number(sh.end_sec).toFixed(1)}s</span>
                      <span class="badge b-gray">${esc(sh.shot_size || '')} · ${esc(sh.camera_move || '')}</span>
                    </div>
                    <div style="display:grid;grid-template-columns:1.35fr 0.65fr;gap:7px;margin-bottom:5px;">
                      <div>
                        <label style="font-size:10.8px;color:var(--text-sub);font-weight:700;">外语口播台词</label>
                        <input type="text" style="font-size:12px;padding:5px 8px;" value="${esc(sh.voiceover || '')}" oninput="SFStudio.editReviewShot(${idx},'voiceover',this.value)" />
                      </div>
                      <div>
                        <label style="font-size:10.8px;color:var(--text-sub);font-weight:700;">安全区短字幕 (2–5词)</label>
                        <input type="text" style="font-size:12px;padding:5px 8px;" value="${esc(sh.caption_short || '')}" oninput="SFStudio.editReviewShot(${idx},'caption_short',this.value)" />
                      </div>
                    </div>
                    <details>
                      <summary style="font-size:11px;color:var(--text-muted);cursor:pointer;">展开微调该镜画面指令 ▾</summary>
                      <textarea rows="2" style="font-size:11.5px;padding:5px 8px;margin-top:5px;" oninput="SFStudio.editReviewShot(${idx},'visual_physics',this.value)">${esc(sh.visual_physics || '')}</textarea>
                    </details>
                  </div>
                `).join('')}
              </div>
            </div>
          </details>
        </div>

        <!-- 底部放行操作栏 -->
        <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding-top:12px;border-top:1px solid var(--border);">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            ${hasModelOpts ? `
              <span style="font-size:12px;font-weight:700;">视频档位：</span>
              <select id="sfRevModelSel" style="width:240px;font-size:12px;padding:5px 8px;">
                <option value="">默认智能高清引擎</option>
                ${modelOpts}
              </select>
            ` : `<span class="badge b-green">🎬 智能高清渲染引擎已就绪</span>`}
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            <button type="button" class="btn btn-secondary btn-sm" onclick="document.getElementById('sfReviewModal').classList.remove('open')">稍后再看</button>
            <button type="button" class="btn btn-primary" id="sfRevApproveBtn" style="background:linear-gradient(135deg,#059669,#10b981);font-size:13px;padding:8px 16px;" onclick="SFStudio.submitReviewApproval('${t.id}')">✅ 没问题，开始生成视频</button>
          </div>
        </div>
      `;
    } catch (e) {
      body.innerHTML = `<div style="padding:24px;color:var(--rose);">加载任务详情失败：${esc(e.message)}</div>`;
    }
  }

  window.SFStudio = {
    ensureInit,
    applyLiveConfig(liveCfg, me) {
      if (liveCfg) ST.liveCfg = liveCfg;
      if (me) ST.me = me;
      if (ST.inited) {
        renderTierCards();
        renderAdvancedSelectors();
        renderMarketPills();
        syncSummary();
        hostNotifyPreview();
      }
    },
    renderLivePreview,
    refreshEstimate,
    refreshPreview: hostNotifyPreview,
    uploadFiles,
    runPreflight,
    submitTask,
    loadRecentTasks,
    watchTask,
    openSkuPicker,
    openAssetLibPicker,
    openLocationPicker,
    openHostPicker,
    openReviewModal,
    editReviewShot(idx, field, val) {
      if (ST.reviewEditedShots[idx]) ST.reviewEditedShots[idx][field] = val;
    },
    syncReviewApprovePrice() {},
    async autoFixMasterInReview(taskId) {
      const fb = (ST.reviewAiFixDirective || '').trim();
      if (!fb) { notify('当前没有检测到需要修复的 AI 建议'); return; }
      const btn = document.getElementById('sfRevAutoFixBtn');
      if (btn) { btn.disabled = true; btn.textContent = '✨ 正在智能重画中（约15秒）...'; }
      try {
        notify('✨ 正在按 AI 体检建议智能重画定妆图...');
        await req(`/api/v1/sofa-studio/tasks/${taskId}/redraw-anchor`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ target: 'master', feedback: fb }),
        });
        notify('✅ 修图完成！已重新体检并刷新最新定妆图');
        await openReviewModal(taskId);
        await loadRecentTasks();
      } catch (e) {
        notify('一键修图失败：' + e.message);
        if (btn) { btn.disabled = false; btn.textContent = '✨ 按 AI 建议一键修图重画'; }
      }
    },
    async redrawInReview(taskId, targetKey) {
      const inp = document.getElementById('sfRedrawInp_' + targetKey);
      const fb = (inp && inp.value || '').trim();
      if (!fb) { notify('请先点上面的快捷按钮或在输入框写一句修改意见'); inp?.focus(); return; }
      try {
        notify('🎨 正在智能重画该张定妆图...');
        await req(`/api/v1/sofa-studio/tasks/${taskId}/redraw-anchor`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ target: targetKey, feedback: fb }),
        });
        notify('✅ 重画完成！已刷新最新定妆图与体检分数');
        await openReviewModal(taskId);
        await loadRecentTasks();
      } catch (e) { notify('重绘失败：' + e.message); }
    },
    async submitReviewApproval(taskId) {
      const btn = document.getElementById('sfRevApproveBtn');
      if (btn) { btn.disabled = true; btn.textContent = '🚀 正在保存台词并派发视频生成...'; }
      try {
        const hookVal = document.getElementById('sfRevHookInput')?.value;
        const vidMid = document.getElementById('sfRevModelSel')?.value || null;
        await req(`/api/v1/sofa-studio/tasks/${taskId}/approve-anchors`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            note: '定妆审核弹窗确认放行',
            hook_overlay_text: hookVal != null ? hookVal : null,
            edited_shots: ST.reviewEditedShots,
            video_model_id: vidMid,
          }),
        });
        document.getElementById('sfReviewModal')?.classList.remove('open');
        notify('✅ 定妆与台词已确认！已派发至视频大模型开始渲染！');
        await loadRecentTasks();
        if (ST.activeTaskId === taskId) await fetchActiveTask();
        if (typeof window._sfRefreshGlobalTasks === 'function') window._sfRefreshGlobalTasks();
      } catch (e) {
        notify('放行失败：' + e.message);
        if (btn) { btn.disabled = false; btn.textContent = '🚀 确认定妆与台词，放行生成视频'; }
      }
    },
    clearPreflight() {
      ST.preflight = null;
      const p = document.getElementById('sfPreflightPanel');
      if (p) p.style.display = 'none';
      syncSummary();
      hostNotifyPreview();
    },
    editShot(idx, field, val) {
      if (ST.preflight && ST.preflight.script && ST.preflight.script.shots && ST.preflight.script.shots[idx]) {
        ST.preflight.script.shots[idx][field] = val;
      }
    },
    setSofaType(t) {
      ST.sofaType = t;
      ST.selectedChips.clear();
      renderAll();
      refreshEstimate();
    },
    selectRegion(code) {
      ST.region = code;
      const m = (ST.catalog.markets || []).find(x => x.code === code);
      const sel = document.getElementById('sfLangSelect');
      if (m && sel && [...sel.options].some(o => o.value === m.default_language)) sel.value = m.default_language;
      renderMarketPills();
      updateAdvSummaryText();
      hostNotifyPreview();
    },
    selectAngle(id) {
      ST.buyingAngle = id;
      renderAnglePills();
      syncSmartPilotBar();
      hostNotifyPreview();
    },
    selectPlaybook(id) {
      ST.playbookId = id;
    },
    selectStrategy(id) {
      ST.strategyId = id;
      renderTierCards();
      refreshEstimate();
    },
    onHumanPresenceChange() {
      const hp = document.getElementById('sfHumanPresence')?.value || 'hands_and_sit';
      const aud = document.getElementById('sfAudioMode');
      if (hp === 'full_host' && aud && aud.value !== 'native_vo') {
        aud.value = 'native_vo';
        notify('💡 已自动切回「原生口播配音」，以匹配真人开口说话');
      }
      renderRoomHostPreviews();
      renderMarketPills();
      refreshEstimate();
    },
    onAudioModeChange() {
      const aud = document.getElementById('sfAudioMode')?.value || 'native_vo';
      const hp = document.getElementById('sfHumanPresence');
      if (aud !== 'native_vo' && hp && hp.value === 'full_host') {
        hp.value = 'hands_and_sit';
        notify('💡 无口播/后期配音不适合正脸对口型，已自动切为「AI 自动安排（自然微笑不假嘴）」');
      }
      renderMarketPills();
      hostNotifyPreview();
    },
    onLangChange() {
      renderMarketPills();
      updateAdvSummaryText();
      hostNotifyPreview();
      refreshEstimate();
    },
    selectEngine(id) {
      ST.sceneEngine = id;
      if (id === 'ab_compare') {
        ST.batchHooks = 1;
        document.getElementById('sfBatch1Btn')?.classList.add('active');
        document.getElementById('sfBatch3Btn')?.classList.remove('active');
        const rSel = document.getElementById('sfReviewModeSel');
        if (rSel && rSel.value === 'never') rSel.value = 'smart';
      }
      renderEnginePills();
      refreshEstimate();
      syncSummary();
    },
    async openAbCompareModal() {
      notify('请前往「生成任务队列」查看任务进度与成片');
    },
    async openAbDashboardModal() {
      notify('请前往「生成任务队列」查看历史创作记录');
    },
    onExplicitModelChange() {
      const sel = document.getElementById('sfExplicitModel');
      if (sel && sel.value === '__hybrid__') {
        ST.strategyId = 'hybrid_pro';
        const rSel = document.getElementById('sfReviewModeSel'); if (rSel) rSel.value = 'always';
        const ck = document.getElementById('sfOptPause'); if (ck) ck.checked = true;
      }
      renderTierCards();
      refreshEstimate();
    },
    setRatio(r) {
      ST.ratio = r;
      renderAdvancedSelectors();
      hostNotifyPreview();
    },
    setDuration(d) {
      ST.duration = d;
      renderAdvancedSelectors();
      refreshEstimate();
    },
    setBatchHooks(n) {
      ST.batchHooks = n;
      document.getElementById('sfBatch1Btn')?.classList.toggle('active', n === 1);
      document.getElementById('sfBatch3Btn')?.classList.toggle('active', n === 3);
      renderAnglePills();
      refreshEstimate();
    },
    toggleChip(txt) {
      const ta = document.getElementById('sfSellingPoints');
      if (ST.selectedChips.has(txt)) {
        ST.selectedChips.delete(txt);
        if (ta) ta.value = ta.value.split('\n').filter(l => l.trim() !== txt).join('\n').trim();
      } else {
        ST.selectedChips.add(txt);
        if (ta) ta.value = (ta.value.trim() ? ta.value.trim() + '\n' : '') + txt;
      }
      renderQuickChips();
      hostNotifyPreview();
    },
    promoteImg(idx) {
      const [it] = ST.mainImages.splice(idx, 1);
      ST.mainImages.unshift(it);
      renderImgGrids();
      hostNotifyPreview();
    },
    removeImg(slot, idx) {
      if (slot === 'main') ST.mainImages.splice(idx, 1);
      else ST.swatchImages.splice(idx, 1);
      renderImgGrids();
      refreshEstimate();
    },
    clearSingle(slot) {
      if (slot === 'room') {
        ST.roomAsset = null;
        ST.roomLocation = null;
        renderRoomHostPreviews();
        syncSmartPilotBar();
        renderMarketPills();
      } else {
        ST.hostAsset = null;
        ST.hostProfile = null;
        renderRoomHostPreviews();
        syncSmartPilotBar();
      }
    },
    filterAssetLibPicker() {
      renderAssetLibGrid();
    },
    setAssetLibFilter(cat) {
      ST.assetLibFilter = cat;
      document.getElementById('sfAssetTabAll')?.classList.toggle('active', cat === 'all');
      document.getElementById('sfAssetTabUpload')?.classList.toggle('active', cat === 'upload');
      document.getElementById('sfAssetTabGen')?.classList.toggle('active', cat === 'generated');
      renderAssetLibGrid();
    },
    toggleAssetLibPick(aid) {
      const idx = ST.mainImages.findIndex(x => x.id === aid);
      if (idx >= 0) {
        ST.mainImages.splice(idx, 1);
      } else {
        if (ST.mainImages.length >= 6) {
          notify('⚠️ 最多选择 6 张商品图');
          return;
        }
        const a = (ST.assetLibList || []).find(x => (x.asset_id || x.id) === aid);
        if (!a) return;
        const url = a.url || a.content_url || `/api/v1/assets/${aid}/content`;
        ST.mainImages.push({ id: aid, url, filename: a.title || a.filename || aid });
      }
      renderAssetLibGrid();
      renderImgGrids();
      syncSummary();
      refreshEstimate();
      hostNotifyPreview();
    },
    selectLocationById(id) {
      const l = ST.locationCatalogMap && ST.locationCatalogMap[id];
      if (!l) { notify('❌ 未找到该拍摄场景'); return; }
      ST.roomAsset = null;
      ST.roomLocation = {
        id: l.id,
        name: l.name,
        tag: l.tag || '',
        preview_url: l.preview_url || (l.image_asset_id ? `/api/v1/assets/${l.image_asset_id}/content` : ''),
      };
      document.getElementById('studioPickModal')?.classList.remove('open');
      renderRoomHostPreviews();
      syncSmartPilotBar();
      renderMarketPills();
      notify(`✅ 已选定拍摄场景「${l.name}」`);
    },
    pickHostOutfitInModal(hostId, outfitId) {
      ST.hostOutfitDraft[hostId] = outfitId;
      renderHostPickerList();
    },
    selectHostById(hostId) {
      const h = ST.hostCatalogMap && ST.hostCatalogMap[hostId];
      if (!h) { notify('❌ 未找到该主播'); return; }
      const outfits = Array.isArray(h.outfits) ? h.outfits : [];
      const oid = ST.hostOutfitDraft[hostId] || h.default_outfit || (outfits[0] && outfits[0].id) || '';
      const oObj = outfits.find(o => o.id === oid);
      ST.hostAsset = null;
      ST.hostProfile = {
        id: h.id,
        name: h.name,
        tag: h.tag || '',
        outfit_id: oid,
        outfit_label: oObj ? oObj.label : oid,
        preview_url: (oObj && oObj.preview_url) || h.preview_url || (h.image_asset_id ? `/api/v1/assets/${h.image_asset_id}/content` : ''),
      };
      document.getElementById('studioPickModal')?.classList.remove('open');
      const hpSel = document.getElementById('sfHumanPresence');
      if (hpSel && (hpSel.value === 'product_only' || hpSel.value === 'hands_only')) {
        hpSel.value = 'hands_and_sit';
        notify(`✅ 已选定主播「${h.name}」，已自动切为「自然微笑出镜」使其生效`);
      } else {
        notify(`✅ 已选定主播「${h.name}」${oid ? `（${oid}）` : ''}`);
      }
      renderRoomHostPreviews();
      syncSmartPilotBar();
    },
    filterSkuPicker() {
      renderSkuPickerList();
    },
    importSkuById(id) {
      const p = ST.skuCatalogMap && ST.skuCatalogMap[id];
      if (!p) { notify('❌ 未找到该 SKU，请重试'); return; }
      this.importSku(p);
    },
    goQueueFromSuccess() {
      clearSubmitRedirectTimer();
      document.getElementById('sfSubmitDoneModal')?.classList.remove('open');
      if (typeof window._sfRefreshGlobalTasks === 'function') window._sfRefreshGlobalTasks();
      if (typeof window.openVideoSub === 'function') {
        window.openVideoSub('queue');
      } else if (typeof window.switchPage === 'function') {
        window.switchPage('tasks');
      }
    },
    stayOnPageAfterSubmit() {
      clearSubmitRedirectTimer();
      document.getElementById('sfSubmitDoneModal')?.classList.remove('open');
      notify('👍 已留在当前页，可直接换图制作下一条');
    },
    importSku(p) {
      ST.selectedSkuId = p.id || null;
      ST.skuProductName = p.name || '';
      const nm = document.getElementById('sfProdName'); if (nm) nm.value = p.name || '';
      const detailTxt = formatSkuDetail(p);
      const sp = document.getElementById('sfSellingPoints'); if (sp && detailTxt) sp.value = detailTxt;
      if (Array.isArray(p.images) && p.images.length) {
        ST.mainImages = p.images.slice(0, 6).map((im, i) => {
          const aid = im.asset_id || im.id;
          return {
            id: aid,
            url: im.url || im.content_url || `/api/v1/assets/${aid}/content`,
            filename: im.name || im.filename || `${p.name || 'SKU'}图${i + 1}`,
          };
        }).filter(x => x.id);
      } else {
        const rawIds = Array.isArray(p.image_asset_ids) ? p.image_asset_ids : [];
        ST.mainImages = rawIds.slice(0, 6).map((aid, i) => ({
          id: aid, url: `/api/v1/assets/${aid}/content`, filename: `${p.name || 'SKU'}图${i + 1}`,
        }));
      }
      renderImgGrids();
      document.getElementById('studioPickModal')?.classList.remove('open');
      syncSummary();
      refreshEstimate();
      hostNotifyPreview();
      notify(`✅ 已从 SKU 库导入「${p.name}」（${ST.mainImages.length} 张商品图${detailTxt ? ' · 卖点已自动填入' : ''}）`);
    },
    async approveAnchors(taskId) {
      try {
        await req(`/api/v1/sofa-studio/tasks/${taskId}/approve-anchors`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ note: '确认放行' }),
        });
        notify('✅ 定妆已确认，正在渲染爆款视频！');
        await fetchActiveTask();
      } catch (e) { notify('放行失败：' + e.message); }
    },
    async promptRedraw(taskId, targetKey) {
      const fb = window.prompt('请输入画面修改要求（仅重绘该张锚点图）：', '背景保持极简干净无多余沙发，阳光更柔和自然');
      if (!fb || !fb.trim()) return;
      try {
        notify('🎨 正在重绘锚点图...');
        await req(`/api/v1/sofa-studio/tasks/${taskId}/redraw-anchor`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ target: targetKey, feedback: fb.trim() }),
        });
        notify('✅ 重绘完成！');
        await fetchActiveTask();
      } catch (e) { notify('重绘失败：' + e.message); }
    },
    async upgradeModelRerun() {
      notify('请在「生成任务队列」中重新创建或编辑任务');
    },
    async remixHooks(taskId) {
      try {
        const res = await req(`/api/v1/sofa-studio/tasks/${taskId}/remix-hooks`, { method: 'POST' });
        notify(`🔥 已派发 ${(res.items || []).length} 条不同购买动机爆款赛马任务！`);
        await loadRecentTasks();
      } catch (e) { notify('赛马裂变失败：' + e.message); }
    },
  };
})();
