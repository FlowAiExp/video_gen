/* FlowAI 30s Commercial Drama Studio (商业视频 · 剧情带货) */
(function () {
  if (window.DramaStudio) return;

  const RATIO_OPTIONS = [
    { id: '9:16', label: 'TikTok · 9:16', short: 'TikTok 9:16' },
    { id: '16:9', label: '亚马逊 · 16:9', short: '亚马逊 16:9' },
    { id: '1:1', label: '信息流 · 1:1', short: '信息流 1:1' },
  ];

  const DURATION_OPTIONS = [
    { val: 30, label: '30 秒（完整 6 幕 · 推荐）' },
    { val: 20, label: '20 秒（紧凑 5 幕）' },
    { val: 15, label: '15 秒（极速 4 幕）' },
  ];

  const MARKET_OPTIONS = [
    { code: 'US', label: '美国（英文）', short: '美国', lang: '英文' },
    { code: 'CN', label: '中国（中文）', short: '中国', lang: '中文' },
    { code: 'UK', label: '英国（英文）', short: '英国', lang: '英文' },
    { code: 'EU', label: '欧洲（英文）', short: '欧洲', lang: '英文' },
    { code: 'JP', label: '日本（日文）', short: '日本', lang: '日文' },
    { code: 'KR', label: '韩国（韩文）', short: '韩国', lang: '韩文' },
    { code: 'SEA', label: '东南亚（英文）', short: '东南亚', lang: '英文' },
    { code: 'ME', label: '中东（英文）', short: '中东', lang: '英文' },
    { code: 'AU', label: '澳洲（英文）', short: '澳洲', lang: '英文' },
  ];

  const DEFAULT_TEMPLATES = [
    {
      id: 'drama_bestie_slap',
      name: '闺蜜暗讽 → 实测打脸',
      tag: '美妆 / 食品 / 礼盒',
      cast_hint: 'dual_actor',
      hook_formula: '0–4s 闺蜜质疑“肯定是智商税” → 当场拆封/实测亮出真材实料 → 闺蜜真香抢着要链接 → 高光定格',
      beats_preview: [
        { time: '0–4s', role: '冲突钩子', desc: '闺蜜挑眉质疑：“你又交智商税了吧？”' },
        { time: '4–9s', role: '质疑升级', desc: '闺蜜挑刺对比普通货痛点，主角淡定微笑' },
        { time: '9–15s', role: '商品破局', desc: '主角拿出真实商品开箱/展示细节（锁形特写）' },
        { time: '15–21s', role: '实测打脸', desc: '现场亲自试用/品尝/演示，直观效果拉满' },
        { time: '21–26s', role: '真香求链', desc: '闺蜜瞬间表情破防，脱口说出卖点追问链接' },
        { time: '26–30s', role: '高光定格', desc: '商品主体干净定格，利落口播引导下单' },
      ],
    },
    {
      id: 'drama_partner_complain',
      name: '伴侣吐槽 → 现场真香',
      tag: '家居 / 3C / 厨卫',
      cast_hint: 'dual_actor',
      hook_formula: '0–4s 伴侣吐槽“又乱花钱买摆设” → 遇生活崩溃痛点 3 秒轻松化解 → 伴侣瞬间闭嘴自己抢着用',
      beats_preview: [
        { time: '0–4s', role: '冲突钩子', desc: '伴侣皱眉吐槽：“家里堆不下还乱买？”' },
        { time: '4–9s', role: '痛点爆发', desc: '日常麻烦痛点当场发生，伴侣手忙脚乱' },
        { time: '9–15s', role: '商品破局', desc: '主角淡定递出/启动商品，精准解决痛点' },
        { time: '15–21s', role: '高效实测', desc: '近景展现顺滑体验与扎实工艺细节' },
        { time: '21–26s', role: '态度反转', desc: '伴侣尴尬改口“还挺好用”，直接上手抢用' },
        { time: '26–30s', role: '高光定格', desc: '温馨生活场景产品定格 + 福利收口' },
      ],
    },
    {
      id: 'drama_emergency_save',
      name: '出门翻车 → 神器急救',
      tag: '个护 / 护肤 / 营养品',
      cast_hint: 'dual_actor',
      hook_formula: '0–4s 重要约会/见客户前突发状态翻车 → 掏出秘密武器快速救场 → 现场惊艳被追问秘诀',
      beats_preview: [
        { time: '0–4s', role: '危机钩子', desc: '还有 10 分钟出门，镜子前突然崩溃翻车' },
        { time: '4–9s', role: '紧迫升温', desc: '同伴催促时间来不及，焦急情绪拉满' },
        { time: '9–15s', role: '神器救场', desc: '拿出目标商品快速上手，特写锁死外观与质地' },
        { time: '15–21s', role: '状态逆转', desc: '直观呈现清爽/精致/高能量的对比蜕变' },
        { time: '21–26s', role: '惊艳追问', desc: '同伴回头惊呆：“你刚偷偷用了什么？”' },
        { time: '26–30s', role: '高光定格', desc: '产品特写稳态展示 + 立即入手引导' },
      ],
    },
    {
      id: 'drama_boss_office',
      name: '职场崩溃 → 效率反杀',
      tag: '3C / 办公 / 饮品',
      cast_hint: 'dual_actor',
      hook_formula: '0–4s 加班/差旅痛点崩溃 → 同事递来效率神器瞬间逆转 → 全组围观种草求链接',
      beats_preview: [
        { time: '0–4s', role: '痛点钩子', desc: '办公桌/差旅痛点爆发，同事抓狂叹气' },
        { time: '4–9s', role: '反差对比', desc: '邻座主角却状态松弛、游刃有余' },
        { time: '9–15s', role: '神器亮相', desc: '主角递出目标商品，近景清晰呈现核心细节' },
        { time: '15–21s', role: '沉浸实测', desc: '同事上手试用，直观体验瞬间提效/舒缓' },
        { time: '21–26s', role: '当场种草', desc: '同事彻底折服，边用边追问链接' },
        { time: '26–30s', role: '高光定格', desc: '桌面精致场景定格 + 限时福利口播' },
      ],
    },
    {
      id: 'drama_ocd_cure',
      name: '强迫症抓狂 → 解压治愈',
      tag: '清洁 / 收纳 / 宠物',
      cast_hint: 'dual_actor',
      hook_formula: '0–4s 脏乱/痛点逼疯强迫症 → 一抹/一按瞬间清爽治愈（强拟音） → 从崩溃到极度舒爽安利',
      beats_preview: [
        { time: '0–4s', role: '崩溃钩子', desc: '顽固痛点/凌乱现场瞬间触发强迫症警报' },
        { time: '4–9s', role: '情绪蓄力', desc: '尝试老办法越弄越糟，眉头紧锁' },
        { time: '9–15s', role: '高能破局', desc: '拿出目标商品直击痛点，清脆真实拟音拉满' },
        { time: '15–21s', role: '解压特写', desc: '超近景展现一秒洁净/规整/顺滑的治愈画面' },
        { time: '21–26s', role: '爽感释放', desc: '长舒一口气露出治愈笑容，由衷安利卖点' },
        { time: '26–30s', role: '高光定格', desc: '焕然一新的空间 + 商品稳态定格收口' },
      ],
    },
    {
      id: 'drama_pov_reveal',
      name: 'POV 真实自嘲种草',
      tag: '全品类 UGC · 欧美爆量',
      cast_hint: 'solo_pov',
      hook_formula: '0–4s 第一视角自嘲以前踩过的坑 → 展示换上好物后的真实体验 → 朋友追问在哪买的',
      beats_preview: [
        { time: '0–4s', role: 'POV 钩子', desc: '面向镜头像朋友聊天一样自嘲踩坑经历' },
        { time: '4–9s', role: '痛点共鸣', desc: '一句大实话戳中目标买家的日常困扰' },
        { time: '9–15s', role: '好物登场', desc: '自然拿起真实商品展示外观与质感细节' },
        { time: '15–21s', role: '上手实测', desc: '生活化真实使用演示，毫无硬广感' },
        { time: '21–26s', role: '口碑反转', desc: '坦诚分享最意外的惊喜卖点（自然口语）' },
        { time: '26–30s', role: '真诚收口', desc: '干净商品特写定格 + 轻快种草引导' },
      ],
    },
  ];

  const DRM = {
    inited: false,
    view: 'setup',           // 'setup' | 'task'
    tasks: [],               // drama_commerce tasks
    activeTaskId: null,
    activeTask: null,
    pollTimer: null,
    pasteBound: false,
    submitting: false,
    aiWriting: false,
    approving: false,
    remixing: false,
    // Form state (4-tier hierarchy)
    productId: null,
    images: [],              // [{ asset_id, url, name }] max 6
    productName: '',
    productDetail: '',
    templateId: 'drama_bestie_slap',
    ratio: '9:16',
    duration: 30,
    targetRegion: 'US',
    language: '英文',
    // Tier 4 collapsed settings
    castMode: 'dual_actor',        // dual_actor | solo_pov
    qualityTier: 'cost_opt',       // cost_opt (720p) | cinema_1080p (1080p)
    reviewMode: 'smart',           // smart | always | never
    hostId: 'auto',
    locationId: 'auto',
    packStyle: 'full',             // full | sub_only | clean
    creativeReq: '',
    moreOpen: false,
    // Hosts & Locations from Asset Library
    hosts: [],
    locations: [],
    // Inline script review edits (keyed by beat_no)
    reviewDrafts: {},
    // History & Library Pickers
    historyScope: 'all',
    libTab: 'assets',
    libAssets: [],
    libProducts: [],
  };

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function notify(msg) {
    if (typeof window.toast === 'function') window.toast(msg);
  }

  async function api(path, opts = {}) {
    const isForm = opts.body instanceof FormData;
    const headers = isForm ? { ...(opts.headers || {}) } : { 'Content-Type': 'application/json', ...(opts.headers || {}) };
    const res = await fetch(path, { credentials: 'same-origin', ...opts, headers });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      let msg = `请求失败 (${res.status})`;
      if (typeof data.detail === 'string') msg = data.detail;
      else if (Array.isArray(data.detail)) msg = data.detail.map(d => d.msg || JSON.stringify(d)).join('；');
      throw new Error(msg);
    }
    return data;
  }

  function getTemplates() {
    const cfg = (typeof window.__flowaiGetLiveCfg === 'function' ? window.__flowaiGetLiveCfg() : null) || {};
    const list = cfg.drama_templates;
    return Array.isArray(list) && list.length ? list : DEFAULT_TEMPLATES;
  }

  function getSpecWhitelist() {
    const cfg = (typeof window.__flowaiGetLiveCfg === 'function' ? window.__flowaiGetLiveCfg() : null) || {};
    const specs = cfg.specs || {};
    const isEnabled = (x) => {
      if (!x || typeof x !== 'object') return Boolean(x);
      if (x.on === false || x.enabled === false) return false;
      return true;
    };
    const rawRatios = Array.isArray(specs.ratios) && specs.ratios.length ? specs.ratios.filter(isEnabled) : [];
    const ratios = (rawRatios.length ? rawRatios : RATIO_OPTIONS).map(r => {
      const id = typeof r === 'string' ? r : String(r.val || r.id || r.value || '').trim();
      const base = RATIO_OPTIONS.find(o => o.id === id);
      return id ? { id, label: base ? base.label : (r.label || id), short: base ? base.short : id } : null;
    }).filter(Boolean);

    const rawLangs = Array.isArray(specs.languages) && specs.languages.length ? specs.languages.filter(isEnabled) : [];
    const fallbackLangs = [
      { id: '英文', label: '英文' },
      { id: '中文', label: '中文' },
      { id: '日文', label: '日文' },
      { id: '韩文', label: '韩文' },
      { id: '德文', label: '德文' },
      { id: '法文', label: '法文' },
      { id: '西班牙文', label: '西班牙文' },
    ];
    const langs = (rawLangs.length ? rawLangs : fallbackLangs).map(l => {
      const rawLbl = typeof l === 'string' ? l : String(l.label || l.val || l.id || '');
      const clean = rawLbl.replace(/^[^\u4e00-\u9fa5A-Za-z]+/, '').trim() || rawLbl.trim();
      return clean ? { id: clean, label: clean } : null;
    }).filter(Boolean);

    return {
      ratios: ratios.length ? ratios : RATIO_OPTIONS,
      langs: langs.length ? langs : fallbackLangs,
    };
  }

  function findComplianceHits(text) {
    const raw = String(text || '');
    if (!raw.trim()) return [];
    const list = (typeof window.__flowaiGetCompliance === 'function' ? window.__flowaiGetCompliance() : []) || [];
    const low = raw.toLowerCase();
    return list.filter(c => c && c.blocked_term && low.includes(String(c.blocked_term).toLowerCase()));
  }

  function ensureOverlaysMounted() {
    if (document.getElementById('drmHistoryDrawer')) return;
    const host = document.createElement('div');
    host.innerHTML = `
      <!-- Drama History Slide-Over Drawer -->
      <div class="ds-drawer-mask" id="drmHistoryDrawer" onclick="if(event.target===this)this.classList.remove('open')">
        <div class="ds-drawer-panel">
          <div style="display:flex;align-items:center;justify-content:space-between;padding:16px 20px;border-bottom:1px solid #eceef2;">
            <b style="font-size:15px;">历史剧情带货</b>
            <button type="button" class="ds-ghost-btn" onclick="document.getElementById('drmHistoryDrawer').classList.remove('open')">关闭</button>
          </div>
          <div id="drmHistoryDrawerBody" style="flex:1;overflow-y:auto;padding:14px 16px;"></div>
        </div>
      </div>

      <!-- Drama Asset / SKU Picker -->
      <div class="modal-mask" id="drmLibPickerModal" onclick="if(event.target===this)this.classList.remove('open')">
        <div class="modal-box" style="max-width:680px;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
            <b style="font-size:15px;">从素材 / SKU 库选择商品图</b>
            <button type="button" class="ds-ghost-btn" onclick="document.getElementById('drmLibPickerModal').classList.remove('open')">关闭</button>
          </div>
          <div class="ds-seg-quiet" style="margin-bottom:12px;">
            <button type="button" id="drmLibTabAssets" class="active" onclick="DramaStudio.setLibTab('assets')">图片素材</button>
            <button type="button" id="drmLibTabSkus" onclick="DramaStudio.setLibTab('skus')">商品 SKU（一键带入）</button>
          </div>
          <div id="drmLibPickerBody" style="max-height:420px;overflow-y:auto;"></div>
        </div>
      </div>
    `;
    document.body.appendChild(host);
  }

  function bindGlobalPasteOnce() {
    if (DRM.pasteBound) return;
    DRM.pasteBound = true;
    document.addEventListener('paste', (e) => {
      const pageEl = document.getElementById('page-drama');
      if (!pageEl || !pageEl.classList.contains('active') || DRM.view !== 'setup') return;
      const items = e.clipboardData?.items || [];
      const files = [];
      for (const it of items) {
        if (it.type && it.type.startsWith('image/')) {
          const f = it.getAsFile();
          if (f) files.push(f);
        }
      }
      if (files.length) {
        e.preventDefault();
        uploadProductFiles(files);
      }
    });
  }

  async function init(opts = {}) {
    ensureOverlaysMounted();
    bindGlobalPasteOnce();
    const wl = getSpecWhitelist();
    if (!wl.ratios.some(r => r.id === DRM.ratio)) DRM.ratio = wl.ratios[0].id;
    if (!wl.langs.some(l => l.id === DRM.language)) DRM.language = wl.langs[0].id;

    DRM.inited = true;
    if (opts && opts.taskId) {
      await loadTaskHistory();
      await openTask(opts.taskId);
      return;
    }
    if (opts && opts.forceSetup) {
      stopPolling();
      DRM.view = 'setup';
      DRM.activeTaskId = null;
      DRM.activeTask = null;
    }
    render();
    await Promise.all([loadTaskHistory(), loadHostsAndLocations()]);
    render();
  }

  async function loadTaskHistory() {
    try {
      const res = await api('/api/v1/tasks?limit=100');
      DRM.tasks = (res.items || []).filter(t => t.pipeline_type === 'drama_commerce');
    } catch (_) { /* ignore */ }
  }

  async function loadHostsAndLocations() {
    if (DRM.hosts.length || DRM.locations.length) return;
    try {
      const [hRes, lRes] = await Promise.all([
        api('/api/v1/hosts').catch(() => ({ items: [] })),
        api('/api/v1/locations').catch(() => ({ items: [] })),
      ]);
      DRM.hosts = hRes.items || [];
      DRM.locations = lRes.items || [];
    } catch (_) { /* ignore */ }
  }

  function startNewTask() {
    stopPolling();
    DRM.view = 'setup';
    DRM.activeTaskId = null;
    DRM.activeTask = null;
    DRM.reviewDrafts = {};
    document.getElementById('drmHistoryDrawer')?.classList.remove('open');
    render();
  }

  function makeAnotherFromTask() {
    const t = DRM.activeTask;
    stopPolling();
    if (t) {
      const snap = t.input_snapshot || {};
      const p = snap.params || {};
      DRM.productName = t.product_name || snap.product_name || t.name.replace(/_剧情带货.*$/, '') || DRM.productName;
      if (snap.product_detail) DRM.productDetail = snap.product_detail;
      if (p.ratio) DRM.ratio = p.ratio;
      if (p.duration) DRM.duration = Number(p.duration) || DRM.duration;
      if (p.language) DRM.language = p.language;
      if (snap.target_region) DRM.targetRegion = snap.target_region;
      if (snap.drama_template_id) DRM.templateId = snap.drama_template_id;
      if (snap.drama_cast_mode) DRM.castMode = snap.drama_cast_mode;
      if (snap.drama_quality_tier) DRM.qualityTier = snap.drama_quality_tier;
      if (snap.review_mode) DRM.reviewMode = snap.review_mode;
      if (!DRM.images.length && Array.isArray(snap.image_asset_ids) && snap.image_asset_ids.length) {
        DRM.images = snap.image_asset_ids.slice(0, 6).map(aid => ({
          asset_id: aid,
          url: `/api/v1/assets/${encodeURIComponent(aid)}/content`,
          name: '',
        }));
      }
    }
    DRM.view = 'setup';
    DRM.activeTaskId = null;
    DRM.activeTask = null;
    DRM.reviewDrafts = {};
    render();
  }

  // ==================== UPLOADS & LIBRARY PICKER ====================
  async function uploadProductFiles(fileList) {
    const files = Array.from(fileList || []).filter(f => f && f.type && f.type.startsWith('image/'));
    if (!files.length) return;
    const room = 6 - DRM.images.length;
    if (room <= 0) { notify('最多上传 6 张商品图'); return; }
    for (const f of files.slice(0, room)) {
      try {
        const fd = new FormData();
        fd.append('file', f);
        fd.append('category', 'product');
        const up = await api('/api/v1/uploads', { method: 'POST', body: fd });
        const aid = up.asset_id || up.id;
        if (aid && !DRM.images.some(x => x.asset_id === aid)) {
          DRM.images.push({ asset_id: aid, url: up.url || `/api/v1/assets/${encodeURIComponent(aid)}/content`, name: up.title || f.name });
        }
      } catch (e) {
        notify('图片上传失败：' + e.message);
      }
    }
    render();
  }

  function makePrimaryImage(idx) {
    if (idx <= 0 || idx >= DRM.images.length) return;
    const [picked] = DRM.images.splice(idx, 1);
    DRM.images.unshift(picked);
    render();
  }

  function removeImage(idx) {
    DRM.images.splice(idx, 1);
    render();
  }

  async function openLibPicker() {
    ensureOverlaysMounted();
    document.getElementById('drmLibPickerModal').classList.add('open');
    const body = document.getElementById('drmLibPickerBody');
    body.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text-muted);font-size:12.5px;">正在加载素材与 SKU…</div>';
    try {
      const [aRes, pRes] = await Promise.all([api('/api/v1/assets?kind=image&limit=80'), api('/api/v1/products')]);
      DRM.libAssets = aRes.items || [];
      DRM.libProducts = pRes.items || [];
      renderLibPicker();
    } catch (e) {
      body.innerHTML = `<div style="padding:24px;color:var(--rose);font-size:12.5px;">加载失败：${esc(e.message)}</div>`;
    }
  }

  function renderLibPicker() {
    const body = document.getElementById('drmLibPickerBody');
    if (!body) return;
    document.getElementById('drmLibTabAssets')?.classList.toggle('active', DRM.libTab === 'assets');
    document.getElementById('drmLibTabSkus')?.classList.toggle('active', DRM.libTab === 'skus');
    if (DRM.libTab === 'assets') {
      if (!DRM.libAssets.length) {
        body.innerHTML = '<div style="padding:36px;text-align:center;color:var(--text-muted);font-size:12.5px;">资产库暂无图片素材，可直接拖拽本地图片上传</div>';
        return;
      }
      body.innerHTML = `<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(108px,1fr));gap:10px;">
        ${DRM.libAssets.map(a => {
          const sel = DRM.images.some(x => x.asset_id === a.id);
          return `<button type="button" onclick="DramaStudio.toggleLibAsset('${a.id}')" style="border:1.5px solid ${sel ? '#0b2245' : '#e5e7eb'};border-radius:10px;overflow:hidden;background:#fff;padding:0;cursor:pointer;position:relative;text-align:left;">
            <img loading="lazy" src="${a.url}" style="width:100%;height:88px;object-fit:cover;display:block;" />
            <div style="padding:5px 7px;font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:#334155;">${esc(a.title || a.filename)}</div>
            ${sel ? '<span style="position:absolute;top:5px;right:5px;width:18px;height:18px;border-radius:50%;background:#0b2245;color:#fff;font-size:11px;display:grid;place-items:center;">✓</span>' : ''}
          </button>`;
        }).join('')}
      </div>`;
    } else {
      if (!DRM.libProducts.length) {
        body.innerHTML = '<div style="padding:36px;text-align:center;color:var(--text-muted);font-size:12.5px;">暂无商品 SKU</div>';
        return;
      }
      body.innerHTML = `<div style="display:flex;flex-direction:column;gap:8px;">
        ${DRM.libProducts.map(p => {
          const thumb = (p.images && p.images[0] && p.images[0].url) || '';
          return `<div style="display:flex;align-items:center;gap:12px;padding:10px 12px;border:1px solid #eceef2;border-radius:10px;background:#fafbfd;">
            ${thumb ? `<img loading="lazy" src="${thumb}" style="width:52px;height:52px;border-radius:8px;object-fit:cover;flex-shrink:0;" />` : '<div style="width:52px;height:52px;border-radius:8px;background:#eef1f5;display:grid;place-items:center;font-size:11px;color:#94a3b8;flex-shrink:0;">无图</div>'}
            <div style="flex:1;min-width:0;">
              <div style="font-size:13px;font-weight:700;color:#0f172a;">${esc(p.name)}</div>
              <div style="font-size:11.5px;color:#64748b;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc((p.detail || '').slice(0, 80))}</div>
            </div>
            <button type="button" class="ds-dark-btn sm" onclick="DramaStudio.applySku('${p.id}')">带入</button>
          </div>`;
        }).join('')}
      </div>`;
    }
  }

  function toggleLibAsset(aid) {
    const idx = DRM.images.findIndex(x => x.asset_id === aid);
    if (idx >= 0) {
      DRM.images.splice(idx, 1);
    } else {
      if (DRM.images.length >= 6) { notify('最多选择 6 张商品图'); return; }
      const a = DRM.libAssets.find(x => x.id === aid);
      if (a) DRM.images.push({ asset_id: a.id, url: a.url, name: a.title || a.filename });
    }
    renderLibPicker();
    render();
  }

  function applySku(pid) {
    const p = DRM.libProducts.find(x => x.id === pid);
    if (!p) return;
    DRM.productId = p.id;
    DRM.productName = p.name || DRM.productName;
    if (p.detail) DRM.productDetail = p.detail;
    const imgs = (p.images || []).slice(0, 6).map(im => ({ asset_id: im.asset_id || im.id, url: im.url, name: im.title || '' }));
    if (imgs.length) DRM.images = imgs;
    document.getElementById('drmLibPickerModal')?.classList.remove('open');
    notify(`已带入 SKU「${p.name}」`);
    render();
  }

  // ==================== AI HELP WRITE & COMPLIANCE ====================
  async function aiWritePoints() {
    if (DRM.aiWriting) return;
    if (!DRM.images.length && !DRM.productName.trim()) {
      notify('请先上传商品图或填写产品名称，再使用 AI 帮写');
      return;
    }
    DRM.aiWriting = true;
    render();
    try {
      const res = await api('/api/v1/design/ai-write-points', {
        method: 'POST',
        body: JSON.stringify({
          design_mode: 'product_set',
          image_asset_ids: DRM.images.map(x => x.asset_id),
          product_name: DRM.productName,
          site: DRM.targetRegion || 'US',
          language: DRM.language,
        }),
      });
      if (res.text) {
        DRM.productDetail = res.text;
        notify('AI 已根据商品图提炼核心卖点，可直接融入短剧反转');
      }
    } catch (e) {
      notify('AI 帮写失败：' + e.message);
    } finally {
      DRM.aiWriting = false;
      render();
    }
  }

  function sanitizeDetail() {
    const hits = findComplianceHits(DRM.productDetail);
    let txt = DRM.productDetail;
    for (const h of hits) {
      if (!h.blocked_term) continue;
      const re = new RegExp(String(h.blocked_term).replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi');
      txt = txt.replace(re, h.safe_alternative || '');
    }
    DRM.productDetail = txt.trim();
    notify('已替换为合规表达');
    render();
  }

  // ==================== SUBMIT, POLLING, SCRIPT APPROVAL, HOOK REMIX ====================
  async function submitCreateTask() {
    if (DRM.submitting) return;
    if (!DRM.images.length) { notify('请先上传至少 1 张商品图'); return; }
    if (!DRM.productName.trim()) { notify('请填写产品名称'); return; }

    DRM.submitting = true;
    render();
    try {
      const showHook = DRM.packStyle === 'full';
      const showSub = DRM.packStyle !== 'clean';
      const showCta = DRM.packStyle === 'full';
      const is1080 = DRM.qualityTier === 'cinema_1080p';
      const payload = {
        mode: 'drama',
        name: `${DRM.productName.trim().slice(0, 24)}_剧情带货`,
        product_id: DRM.productId || null,
        product_name: DRM.productName.trim(),
        product_detail: DRM.productDetail.trim(),
        creative_requirements: DRM.creativeReq.trim(),
        engine_tier: is1080 ? 'hd' : 'high',
        image_asset_ids: DRM.images.map(x => x.asset_id),
        host_id: DRM.hostId !== 'auto' ? DRM.hostId : 'Z001',
        location_id: DRM.locationId !== 'auto' ? DRM.locationId : 'P001',
        drama_template_id: DRM.templateId || 'drama_bestie_slap',
        drama_cast_mode: DRM.castMode || 'dual_actor',
        drama_quality_tier: DRM.qualityTier || 'cost_opt',
        drama_host_explicit: DRM.hostId !== 'auto',
        drama_location_explicit: DRM.locationId !== 'auto',
        target_region: DRM.targetRegion || 'US',
        review_mode: DRM.reviewMode || 'smart',
        pause_before_render: DRM.reviewMode === 'always',
        show_hook_text: showHook,
        show_subtitles: showSub,
        show_cta_card: showCta,
        params: {
          duration: Number(DRM.duration) || 30,
          resolution: is1080 ? '1080p' : '720p',
          ratio: DRM.ratio || '9:16',
          language: DRM.language || '英文',
        },
      };
      const created = await api('/api/v1/tasks', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      DRM.activeTaskId = created.id;
      DRM.activeTask = created;
      DRM.reviewDrafts = {};
      DRM.view = 'task';
      notify(`已提交 ${DRM.duration}s 剧情带货任务，AI 正在编剧与锁形`);
      if (typeof window.refreshTasksAndVideos === 'function') window.refreshTasksAndVideos();
      await loadTaskHistory();
      render();
      startPolling();
    } catch (e) {
      notify('提交失败：' + e.message);
    } finally {
      DRM.submitting = false;
      render();
    }
  }

  async function openTask(taskId) {
    document.getElementById('drmHistoryDrawer')?.classList.remove('open');
    DRM.activeTaskId = taskId;
    DRM.view = 'task';
    DRM.reviewDrafts = {};
    try {
      const full = await api(`/api/v1/tasks/${encodeURIComponent(taskId)}`);
      DRM.activeTask = full;
      seedReviewDrafts(full);
      render();
      if (full.status === 'queued' || full.status === 'running') {
        startPolling();
      } else {
        stopPolling();
      }
    } catch (e) {
      notify('加载剧情任务失败：' + e.message);
    }
  }

  function seedReviewDrafts(task) {
    const s1 = (task?.steps || []).find(s => s.step_key === 'drama_step1_script');
    const beats = (s1 && s1.output_contract && s1.output_contract.beats) || [];
    const drafts = {};
    for (const b of beats) {
      const no = Number(b.beat_no || 0);
      if (!no) continue;
      drafts[no] = {
        voiceover_line: String(b.dialogue_line || ''),
        on_screen_hook_text: String(b.on_screen_hook_text || ''),
        video_motion_prompt: String(b.camera_and_action_en || ''),
      };
    }
    DRM.reviewDrafts = drafts;
  }

  function stopPolling() {
    if (DRM.pollTimer) {
      clearTimeout(DRM.pollTimer);
      DRM.pollTimer = null;
    }
  }

  function startPolling() {
    stopPolling();
    if (!DRM.activeTaskId || DRM.view !== 'task') return;
    DRM.pollTimer = setTimeout(async () => {
      const pageEl = document.getElementById('page-drama');
      if (document.hidden || !pageEl || !pageEl.classList.contains('active')) {
        startPolling();
        return;
      }
      try {
        const fresh = await api(`/api/v1/tasks/${encodeURIComponent(DRM.activeTaskId)}`);
        const wasPaused = DRM.activeTask && DRM.activeTask.status === 'paused';
        DRM.activeTask = fresh;
        if (fresh.status === 'paused' && !wasPaused) seedReviewDrafts(fresh);
        render();
        if (fresh.status === 'queued' || fresh.status === 'running') {
          startPolling();
        } else {
          stopPolling();
          await loadTaskHistory();
          if (typeof window.refreshTasksAndVideos === 'function') window.refreshTasksAndVideos();
        }
      } catch (_) {
        startPolling();
      }
    }, 4500);
  }

  async function approvePausedTask() {
    if (!DRM.activeTaskId || DRM.approving) return;
    DRM.approving = true;
    render();
    try {
      const shots = Object.keys(DRM.reviewDrafts).map(k => ({
        shot_no: Number(k),
        voiceover_line: DRM.reviewDrafts[k].voiceover_line,
        on_screen_hook_text: DRM.reviewDrafts[k].on_screen_hook_text,
        video_motion_prompt: DRM.reviewDrafts[k].video_motion_prompt,
      }));
      const updated = await api(`/api/v1/tasks/${encodeURIComponent(DRM.activeTaskId)}/approve-keyframes`, {
        method: 'POST',
        body: JSON.stringify({ shots }),
      });
      DRM.activeTask = updated;
      notify('已确认 6 幕剧情剧本，正在 1 次直出原生音画短剧');
      if (typeof window.refreshTasksAndVideos === 'function') window.refreshTasksAndVideos();
      render();
      startPolling();
    } catch (e) {
      notify('确认失败：' + e.message);
    } finally {
      DRM.approving = false;
      render();
    }
  }

  async function remixHooksForActive() {
    if (!DRM.activeTaskId || DRM.remixing) return;
    DRM.remixing = true;
    render();
    try {
      const res = await api(`/api/v1/tasks/${encodeURIComponent(DRM.activeTaskId)}/remix-hooks`, {
        method: 'POST',
        body: JSON.stringify({ count: 3 }),
      });
      notify(`已裂变 ${res.count || 3} 条不同前 4 秒冲突开头短剧，可在「历史短剧」查看`);
      await loadTaskHistory();
      if (typeof window.refreshTasksAndVideos === 'function') window.refreshTasksAndVideos();
    } catch (e) {
      notify('裂变失败：' + e.message);
    } finally {
      DRM.remixing = false;
      render();
    }
  }

  async function cancelActiveTask() {
    if (!DRM.activeTaskId) return;
    if (!confirm('确认取消当前剧情带货任务？未执行步骤会立即止损。')) return;
    try {
      const updated = await api(`/api/v1/tasks/${encodeURIComponent(DRM.activeTaskId)}/cancel`, { method: 'POST' });
      DRM.activeTask = updated;
      stopPolling();
      notify('任务已取消');
      await loadTaskHistory();
      if (typeof window.refreshTasksAndVideos === 'function') window.refreshTasksAndVideos();
      render();
    } catch (e) {
      notify('取消失败：' + e.message);
    }
  }

  async function retryActiveTask() {
    if (!DRM.activeTaskId) return;
    try {
      await api(`/api/v1/tasks/${encodeURIComponent(DRM.activeTaskId)}/retry`, { method: 'POST' });
      notify('已从断点重新提交，上游剧本自动复用');
      await openTask(DRM.activeTaskId);
    } catch (e) {
      notify('重试失败：' + e.message);
    }
  }

  // ==================== HISTORY DRAWER ====================
  function setHistoryScope(scope) {
    DRM.historyScope = scope === 'mine' ? 'mine' : 'all';
    openHistoryDrawer();
  }

  async function openHistoryDrawer() {
    ensureOverlaysMounted();
    await loadTaskHistory();
    const drawer = document.getElementById('drmHistoryDrawer');
    const body = document.getElementById('drmHistoryDrawerBody');
    if (!drawer || !body) return;
    const me = window.__flowaiMe || null;
    const isPersonal = Boolean(me && me.org_type === 'personal');
    const scope = isPersonal ? 'all' : DRM.historyScope;
    const list = DRM.tasks.filter(t => {
      if (scope === 'mine' && me && t.created_by && t.created_by !== me.id) return false;
      return true;
    });
    const stZh = { queued: '排队中', running: '拍摄中', paused: '待审剧本', completed: '已完成', failed: '未完成', cancelled: '已取消' };
    const scopeBar = !isPersonal ? `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
        <span style="font-size:12px;color:var(--text-muted);">共 ${list.length} 条记录</span>
        <div class="scope-seg">
          <button type="button" class="scope-seg-btn ${scope === 'all' ? 'active' : ''}" onclick="DramaStudio.setHistoryScope('all')">全部</button>
          <button type="button" class="scope-seg-btn ${scope === 'mine' ? 'active' : ''}" onclick="DramaStudio.setHistoryScope('mine')">只看我的</button>
        </div>
      </div>` : '';
    if (!list.length) {
      body.innerHTML = `${scopeBar}<div style="padding:48px 16px;text-align:center;color:var(--text-muted);font-size:13px;">暂无剧情带货记录</div>`;
    } else {
      body.innerHTML = `${scopeBar}<div style="display:flex;flex-direction:column;gap:8px;">${list.map(t => {
        const thumb = (t.video && t.video.poster_url) || t.cover_url || '';
        return `
        <button type="button" class="ds-hist-row ${DRM.activeTaskId === t.id ? 'active' : ''}" onclick="DramaStudio.openTask('${t.id}')">
          <div class="ds-hist-thumb">${thumb ? `<img loading="lazy" src="${esc(thumb)}" />` : '<span>剧</span>'}</div>
          <div style="flex:1;min-width:0;text-align:left;">
            <div style="font-size:13px;font-weight:700;color:var(--text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(t.name)}</div>
            <div style="font-size:11.2px;color:var(--text-muted);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(t.spec_summary || '')}${(!isPersonal && t.creator_name) ? ' · ' + esc(t.creator_name) : ''}</div>
          </div>
          <span class="ds-hist-st ${t.status}">${stZh[t.status] || esc(t.status)}</span>
        </button>`;
      }).join('')}</div>`;
    }
    drawer.classList.add('open');
  }

  // ==================== RENDERERS (42:58 SOFT DUAL-PANEL + 6-BEAT THEATRICAL BOARD) ====================
  function renderPageHead() {
    const hasTask = DRM.view === 'task' && DRM.activeTask;
    return `
      <div class="i2v-page-head">
        <div>
          <div class="i2v-page-title">剧情带货</div>
          <div class="i2v-page-sub">内置 6 大高转化 30s 带货微短剧公式，1 次原生音画直出，兼顾交付品质、出片速度与极致成本</div>
        </div>
        <div style="display:flex;align-items:center;gap:8px;">
          <button type="button" class="ds-white-btn" style="height:34px;padding:0 13px;" onclick="DramaStudio.openHistoryDrawer()">历史短剧${DRM.tasks.length ? ` (${DRM.tasks.length})` : ''}</button>
          ${hasTask ? `<button type="button" class="ds-dark-btn sm" style="height:34px;padding:0 14px;" onclick="DramaStudio.startNewTask()">+ 新拍一集</button>` : ''}
        </div>
      </div>`;
  }

  function renderSetupLeftForm() {
    const wl = getSpecWhitelist();
    const templates = getTemplates();
    const hits = findComplianceHits(DRM.productDetail);
    const canSubmit = DRM.images.length >= 1 && DRM.productName.trim().length > 0 && !DRM.submitting;

    const castLbl = DRM.castMode === 'solo_pov' ? '单人 POV 反转' : '双人对手戏';
    const qualLbl = DRM.qualityTier === 'cinema_1080p' ? '1080p 超清' : '720p 极致省本';
    const revLbl = DRM.reviewMode === 'always' ? '先审 6 幕剧本' : '智能免审直出';
    const moreSum = [castLbl, qualLbl, revLbl, DRM.language].join(' · ');

    return `
      <aside class="i2v-left-card">
        <div class="i2v-left-scroll">
          <!-- TIER 1A: 商品图 * -->
          <div class="ds-block">
            <div class="ds-block-head">
              <span class="ds-block-lbl">商品图 <em class="ds-req">*</em></span>
              <button type="button" class="ds-text-action" onclick="DramaStudio.openLibPicker()">从素材 / SKU 库选</button>
            </div>
            <div class="ds-photo-row"
                 ondragover="event.preventDefault();this.classList.add('dragover')"
                 ondragleave="this.classList.remove('dragover')"
                 ondrop="event.preventDefault();this.classList.remove('dragover');DramaStudio.uploadProductFiles(event.dataTransfer.files)">
              ${DRM.images.map((im, idx) => `
                <div class="ds-photo-tile">
                  <img src="${im.url}" alt="" />
                  ${idx === 0 ? '<span class="ds-photo-main">主图</span>' : `<button type="button" class="ds-photo-setmain" onclick="DramaStudio.makePrimaryImage(${idx})">设主图</button>`}
                  <button type="button" class="ds-photo-del" onclick="DramaStudio.removeImage(${idx})" title="移除">×</button>
                </div>`).join('')}
              ${DRM.images.length < 6 ? `
                <label class="ds-photo-add" title="上传商品图（支持拖拽或 Ctrl+V 粘贴）">
                  <input type="file" accept="image/*" multiple style="display:none;" onchange="DramaStudio.uploadProductFiles(this.files);this.value=''" />
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
                </label>` : ''}
            </div>
            <div class="ds-muted-hint">已选 ${DRM.images.length} / 6 张 · 原图直喂视频大模型零融图失真（支持 Ctrl+V 粘贴）</div>
          </div>

          <!-- TIER 1B: 产品名称 * -->
          <div class="ds-block">
            <label class="ds-block-lbl" for="drmMinName">产品名称 <em class="ds-req">*</em></label>
            <input id="drmMinName" type="text" class="ds-soft-input" value="${esc(DRM.productName)}" placeholder="输入商品简称，如：鲜炖燕窝礼盒 / 无线降噪耳机 / 三防云朵沙发" oninput="DramaStudio.onNameInput(this.value)" />
          </div>

          <!-- TIER 1C: 爆款剧情套路 * -->
          <div class="ds-block" style="gap:8px;">
            <span class="ds-block-lbl">剧情套路 <em class="ds-req">*</em></span>
            <div class="rep-bp-grid">
              ${templates.map(tpl => `
                <button type="button" class="rep-bp-item ${DRM.templateId === tpl.id ? 'active' : ''}" onclick="DramaStudio.pickTemplate('${esc(tpl.id)}')">
                  <div class="rep-bp-name">${esc(tpl.name)}</div>
                  <div class="rep-bp-tag">${esc(tpl.tag || '全品类通用')}</div>
                </button>`).join('')}
            </div>
          </div>

          <!-- TIER 2: 核心卖点 & 剧情梗概 (选填) -->
          <div class="ds-block">
            <div class="ds-block-head">
              <label class="ds-block-lbl" for="drmMinDetail">核心卖点 &amp; 剧情梗概 <span class="ds-opt-tag">选填</span></label>
              <button type="button" class="ds-white-btn" onclick="DramaStudio.aiWritePoints()" ${DRM.aiWriting ? 'disabled' : ''}>${DRM.aiWriting ? '识别中…' : 'AI 帮写'}</button>
            </div>
            <textarea id="drmMinDetail" class="ds-soft-input ds-soft-ta" rows="3" maxlength="900" placeholder="留空由 AI 看图自动编剧植入卖点；补充核心痛点、反差参数或限时优惠，反转打脸更有说服力" oninput="DramaStudio.onDetailInput(this.value)">${esc(DRM.productDetail)}</textarea>
            <div class="ds-char-cnt"><span id="drmMinDetailLen">${DRM.productDetail.length}</span> / 900</div>
            <div id="drmCompWarnSlot">${hits.length ? `
              <div class="ds-quiet-note err" style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:2px;">
                <span>检测到广告敏感词：${hits.map(h => esc(h.blocked_term)).join('、')}</span>
                <button type="button" class="ds-white-btn" onclick="DramaStudio.sanitizeDetail()">一键去敏</button>
              </div>` : ''}</div>
          </div>

          <!-- TIER 3: 输出规格 -->
          <div class="ds-block" style="gap:11px;">
            <span class="ds-block-lbl">输出规格</span>
            <div>
              <span class="i2v-sub-lbl">投放平台与画幅</span>
              <div class="i2v-platform-seg">
                ${wl.ratios.map(r => `
                  <button type="button" class="i2v-platform-btn ${DRM.ratio === r.id ? 'active' : ''}" onclick="DramaStudio.setField('ratio', '${esc(r.id)}')">${esc(r.label)}</button>`).join('')}
              </div>
            </div>
            <div class="i2v-spec-2col">
              <div>
                <label class="i2v-sub-lbl" for="drmDurSel">短剧时长</label>
                <select id="drmDurSel" class="ds-soft-input" style="padding:8.5px 11px;" onchange="DramaStudio.setField('duration', Number(this.value))">
                  ${DURATION_OPTIONS.map(d => `<option value="${d.val}" ${DRM.duration === d.val ? 'selected' : ''}>${esc(d.label)}</option>`).join('')}
                </select>
              </div>
              <div>
                <label class="i2v-sub-lbl" for="drmMarketSel">目标市场与口播</label>
                <select id="drmMarketSel" class="ds-soft-input" style="padding:8.5px 11px;" onchange="DramaStudio.onMarketChange(this.value)">
                  ${MARKET_OPTIONS.map(m => `<option value="${m.code}" ${DRM.targetRegion === m.code ? 'selected' : ''}>${esc(m.label)}</option>`).join('')}
                </select>
              </div>
            </div>
          </div>

          <!-- TIER 4: 1-Line Collapsible 更多设置 -->
          <div class="ds-settings-quiet">
            <button type="button" class="ds-settings-toggle" onclick="DramaStudio.toggleMore()">
              <div>
                <div class="ds-block-lbl">更多设置</div>
                <div class="ds-settings-sum">${esc(moreSum)}</div>
              </div>
              <span class="ds-settings-act">${DRM.moreOpen ? '收起 ∧' : '展开 ∨'}</span>
            </button>
            ${DRM.moreOpen ? `
              <div class="ds-settings-drawer">
                <div>
                  <label class="ds-set-lbl">角色阵容</label>
                  <select class="ds-soft-input" onchange="DramaStudio.setField('castMode', this.value)">
                    <option value="dual_actor" ${DRM.castMode === 'dual_actor' ? 'selected' : ''}>双人对手戏（冲突反转强）</option>
                    <option value="solo_pov" ${DRM.castMode === 'solo_pov' ? 'selected' : ''}>单人 POV 轻喜剧</option>
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">画质与成本档位</label>
                  <select class="ds-soft-input" onchange="DramaStudio.setField('qualityTier', this.value)">
                    <option value="cost_opt" ${DRM.qualityTier === 'cost_opt' ? 'selected' : ''}>720p 极致省本（1×直出 · 推荐）</option>
                    <option value="cinema_1080p" ${DRM.qualityTier === 'cinema_1080p' ? 'selected' : ''}>1080p 超清电影档（1×直出）</option>
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">出片前剧本确认</label>
                  <select class="ds-soft-input" onchange="DramaStudio.setField('reviewMode', this.value)">
                    <option value="smart" ${DRM.reviewMode === 'smart' ? 'selected' : ''}>智能免审（无穿帮自动直出）</option>
                    <option value="always" ${DRM.reviewMode === 'always' ? 'selected' : ''}>每次先确认 6 幕剧情</option>
                    <option value="never" ${DRM.reviewMode === 'never' ? 'selected' : ''}>全程直出不暂停</option>
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">配音与字幕语言</label>
                  <select class="ds-soft-input" onchange="DramaStudio.setField('language', this.value)">
                    ${wl.langs.map(l => `<option value="${esc(l.id)}" ${DRM.language === l.id ? 'selected' : ''}>${esc(l.label)}</option>`).join('')}
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">指定出镜主角 <span class="ds-opt-tag">选填</span></label>
                  <select class="ds-soft-input" onchange="DramaStudio.setField('hostId', this.value)">
                    <option value="auto" ${DRM.hostId === 'auto' ? 'selected' : ''}>AI 自动匹配本土主角</option>
                    ${DRM.hosts.map(h => `<option value="${esc(h.id)}" ${DRM.hostId === h.id ? 'selected' : ''}>${esc(h.name)}</option>`).join('')}
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">指定拍摄场景 <span class="ds-opt-tag">选填</span></label>
                  <select class="ds-soft-input" onchange="DramaStudio.setField('locationId', this.value)">
                    <option value="auto" ${DRM.locationId === 'auto' ? 'selected' : ''}>AI 按品类与剧情搭景</option>
                    ${DRM.locations.map(l => `<option value="${esc(l.id)}" ${DRM.locationId === l.id ? 'selected' : ''}>${esc(l.name)}</option>`).join('')}
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">成片字幕包装</label>
                  <select class="ds-soft-input" onchange="DramaStudio.setField('packStyle', this.value)">
                    <option value="full" ${DRM.packStyle === 'full' ? 'selected' : ''}>大字 + 字幕 + 片尾卡</option>
                    <option value="sub_only" ${DRM.packStyle === 'sub_only' ? 'selected' : ''}>仅保留屏幕字幕</option>
                    <option value="clean" ${DRM.packStyle === 'clean' ? 'selected' : ''}>纯净无字原片</option>
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">额外反转要求 <span class="ds-opt-tag">选填</span></label>
                  <input type="text" class="ds-soft-input" value="${esc(DRM.creativeReq)}" placeholder="如：幽默毒舌一点、结尾强调买二送一" oninput="DramaStudio.setText('creativeReq', this.value)" />
                </div>
              </div>` : ''}
          </div>
        </div>

        <!-- Sticky Quiet Submit Footer -->
        <div class="i2v-left-foot">
          <button type="button" id="drmMinSubmitBtn" class="ds-dark-btn full" onclick="DramaStudio.submitCreateTask()" ${canSubmit ? '' : 'disabled'}>
            ${DRM.submitting ? '正在提交编剧与拍摄…' : `开始生成 ${DRM.duration}s 剧情带货`}
          </button>
        </div>
      </aside>`;
  }

  function renderSetupRightCanvas() {
    const templates = getTemplates();
    const curTpl = templates.find(t => t.id === DRM.templateId) || templates[0];
    const ratioMeta = RATIO_OPTIONS.find(r => r.id === DRM.ratio) || { short: DRM.ratio };
    const marketMeta = MARKET_OPTIONS.find(m => m.code === DRM.targetRegion) || MARKET_OPTIONS[0];
    const hasUpload = DRM.images.length > 0;
    const beats = (curTpl.beats_preview || []).slice(0, DRM.duration >= 25 ? 6 : (DRM.duration >= 18 ? 5 : 4));

    const topInputStrip = hasUpload
      ? `
        <div class="i2v-before-bar">
          <div style="display:flex;gap:8px;flex-shrink:0;">
            ${DRM.images.slice(0, 3).map(im => `<img src="${im.url}" alt="" style="width:64px;height:64px;border-radius:10px;border:1px solid #e6e9ef;object-fit:cover;display:block;" />`).join('')}
          </div>
          <div style="min-width:0;">
            <div style="font-size:13.5px;font-weight:600;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
              <span id="drmLiveTitleEl">${esc(DRM.productName.trim() || '你的商品')}</span>
              <span style="font-weight:500;color:#64748b;margin-left:6px;font-size:12px;">× ${esc(curTpl.name)}</span>
            </div>
            <div style="font-size:12px;color:#64748b;margin-top:4px;line-height:1.5;">
              1 次 ${DRM.duration}s 原生音画直出 · 零融图失真 · 双人跨镜锁脸与原声对白同步
            </div>
          </div>
        </div>`
      : `
        <div class="i2v-before-bar">
          <img class="i2v-before-thumb" src="/assets/design-showcase/set_input_white.jpg" alt="示例商品图" style="width:64px;height:64px;" />
          <div style="min-width:0;">
            <div style="font-size:13.5px;font-weight:600;color:#1e293b;">
              <span id="drmLiveTitleEl">${esc(DRM.productName.trim() || '上传任意品类商品图')}</span>
              <span style="font-weight:500;color:#64748b;margin-left:6px;font-size:12px;">× ${esc(curTpl.name)}</span>
            </div>
            <div style="font-size:12px;color:#94a3b8;margin-top:3px;">
              AI 自动将商品作为“第 3 幕破局道具”丝滑植入剧情，1 次生成完整 ${DRM.duration}s 商业短剧（比逐镜拼切省 50%–80% 成本）
            </div>
          </div>
        </div>`;

    return `
      <section class="i2v-right-panel">
        <div class="i2v-right-head">
          <div>
            <div class="i2v-right-title">${DRM.duration}s 高转化剧情节拍 <span class="i2v-sample-tag">${esc(ratioMeta.short)} · ${esc(marketMeta.short)} · ${esc(DRM.language)}</span></div>
            <div class="i2v-right-sub">先制造情绪欠债留住观众，再让商品成为反转破局钥匙，借对手真香反应打出高转化。</div>
          </div>
        </div>

        <div class="i2v-showcase-card">
          ${topInputStrip}
          <div class="i2v-ai-divider"><span>${DRM.duration} 秒 ${beats.length} 幕高转化剧情结构 ↓</span></div>

          <div class="drm-beats-grid">
            ${beats.map((b, idx) => {
              const isProdHit = idx === 2 || idx === 3;
              return `
                <div class="drm-beat-card ${isProdHit ? 'is-key' : ''}">
                  <div class="drm-beat-top">
                    <span class="drm-beat-time">${esc(b.time)}</span>
                    <span class="drm-beat-role ${isProdHit ? 'key' : ''}">${esc(b.role)}</span>
                  </div>
                  <div class="drm-beat-desc">${esc(b.desc)}</div>
                </div>`;
            }).join('')}
          </div>

          <div class="drm-arch-strip">
            <div class="drm-arch-pill"><b>极速 3 步链路</b> · 1 次多模态编剧直达生成</div>
            <div class="drm-arch-pill"><b>极致成本优化</b> · 1×${DRM.duration}s 原生音画直出，零 AI 融图费</div>
            <div class="drm-arch-pill"><b>交付品质锁死</b> · 双人对比穿搭防跳脸 + 商品刚体锁形</div>
          </div>
        </div>
      </section>`;
  }

  function renderTaskSplitView() {
    const t = DRM.activeTask;
    if (!t) return renderSetupLeftForm() + renderSetupRightCanvas();
    const steps = t.steps || [];
    const stepMap = Object.fromEntries(steps.map(s => [s.step_key, s]));
    const stDef = [
      { key: 'drama_step1_script', num: '1', label: '商品诊断与剧情编剧' },
      { key: 'drama_step2_video_gen', num: '2', label: '30s 原生音画生成' },
      { key: 'drama_step3_master_pack', num: '3', label: '剪辑字幕成片交付' },
    ];
    const stepState = (key) => {
      const hit = stepMap[key];
      if (!hit) return '';
      if (hit.status === 'failed') return 'paused';
      if (t.status === 'paused' && t.current_step === key) return 'paused';
      if (hit.status === 'running') return 'active';
      if (hit.status === 'succeeded' || hit.status === 'skipped') return 'done';
      return '';
    };
    const runningStep = steps.find(s => s.status === 'running');
    const runningLbl = runningStep ? runningStep.step_label : '排队准备中';

    const leftSummary = `
      <aside class="i2v-left-card">
        <div class="i2v-left-scroll">
          <div class="ds-block">
            <span class="ds-block-lbl">本集带货商品</span>
            ${t.cover_url ? `<img src="${esc(t.cover_url)}" style="width:76px;height:76px;object-fit:cover;border-radius:10px;border:1px solid #eceef2;" />` : ''}
            <div style="font-size:14px;font-weight:700;color:#0f172a;margin-top:4px;">${esc(t.product_name || t.name)}</div>
            <div style="font-size:12px;color:#64748b;">${esc(t.spec_summary || '')}</div>
          </div>
          ${t.auto_approved_by_ai ? `<div class="ds-quiet-note" style="background:#ecfdf5;color:#047857;">✓ AI 防穿帮体检通过，已自动免审直出</div>` : ''}
          ${t.duration_sec ? `<div class="ds-quiet-note">已用时 ${Math.round(t.duration_sec)} 秒${t.creator_name ? ` · 创建人 ${esc(t.creator_name)}` : ''}</div>` : ''}
          ${t.status === 'failed' && t.error_message ? `<div class="ds-quiet-note err">${esc(t.error_message)}</div>` : ''}
        </div>
        <div class="i2v-left-foot" style="display:flex;flex-direction:column;gap:8px;">
          <button type="button" class="ds-dark-btn full" onclick="DramaStudio.makeAnotherFromTask()">用同商品再拍一集</button>
          ${(t.status === 'queued' || t.status === 'running' || t.status === 'paused') ? `<button type="button" class="ds-ghost-btn" style="width:100%;" onclick="DramaStudio.cancelActiveTask()">取消任务</button>` : ''}
        </div>
      </aside>`;

    let stageContent = '';
    if (t.status === 'paused') {
      const s1 = stepMap.drama_step1_script || {};
      const out1 = s1.output_contract || {};
      const beats = out1.beats || [];
      const refAssets = out1.direct_ref_assets || [];
      const concept = out1.drama_concept || {};
      const cast = out1.cast_lock || {};
      stageContent = `
        <div style="display:flex;flex-direction:column;gap:14px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
            <div>
              <div style="font-size:14.5px;font-weight:700;color:#0f172a;">确认剧情剧本：${esc(concept.title || t.name)}</div>
              <div style="font-size:12px;color:#64748b;margin-top:2px;">可微调各幕台词与顶部大字，确认后将 1 次直出原生音画短剧</div>
            </div>
            <button type="button" class="ds-dark-btn" onclick="DramaStudio.approvePausedTask()" ${DRM.approving ? 'disabled' : ''}>
              ${DRM.approving ? '正在下发拍摄…' : '确认剧本并开始生成视频'}
            </button>
          </div>
          ${refAssets.length ? `
            <div style="display:flex;align-items:center;gap:10px;padding:10px 12px;border-radius:10px;background:#f8f9fb;flex-wrap:wrap;">
              <span style="font-size:11.8px;font-weight:600;color:#475569;">锁形参考素材：</span>
              ${refAssets.map(ra => `
                <div style="display:inline-flex;align-items:center;gap:6px;background:#fff;border:1px solid #e6e9ef;border-radius:8px;padding:3px 8px 3px 3px;">
                  <img src="${esc(ra.url)}" style="width:32px;height:32px;border-radius:6px;object-fit:cover;" />
                  <span style="font-size:11px;font-weight:600;color:#334155;">${esc(ra.ref_tag)} · ${esc(ra.role_label || '')}</span>
                </div>`).join('')}
            </div>` : ''}
          ${(cast.role_a || cast.role_b) ? `
            <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px;">
              ${cast.role_a ? `<div class="ds-quiet-note"><b style="color:#0f172a;">主角 · ${esc(cast.role_a.label || 'Role A')}：</b>${esc(cast.role_a.appearance_and_wardrobe_en || '')}</div>` : ''}
              ${(cast.role_b && cast.role_b.appearance_and_wardrobe_en && cast.role_b.appearance_and_wardrobe_en !== 'none') ? `<div class="ds-quiet-note"><b style="color:#0f172a;">对手 · ${esc(cast.role_b.label || 'Role B')}：</b>${esc(cast.role_b.appearance_and_wardrobe_en || '')}</div>` : ''}
            </div>` : ''}
          <div style="display:flex;flex-direction:column;gap:10px;">
            ${beats.map(b => {
              const no = Number(b.beat_no || 0);
              const dr = DRM.reviewDrafts[no] || { voiceover_line: b.dialogue_line || '', on_screen_hook_text: b.on_screen_hook_text || '', video_motion_prompt: b.camera_and_action_en || '' };
              return `
                <div style="border:1px solid #eceef2;border-radius:11px;padding:12px 14px;background:#fafbfd;display:flex;flex-direction:column;gap:8px;">
                  <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
                    <span style="font-size:12.5px;font-weight:700;color:#0f172a;">第 0${no} 幕 · ${Number(b.start_sec || 0).toFixed(1)}s–${Number(b.end_sec || 0).toFixed(1)}s · ${esc(b.beat_role || '')}</span>
                    <span style="font-size:11.2px;color:#64748b;">${esc(b.speaker_name || '')}${b.product_visible ? ' · 商品清晰入画' : ''}</span>
                  </div>
                  <div style="display:grid;grid-template-columns:1.6fr 1fr;gap:10px;">
                    <div>
                      <label class="i2v-sub-lbl">角色台词</label>
                      <input type="text" class="ds-soft-input" style="background:#ffffff;border-color:#e5e7eb;" value="${esc(dr.voiceover_line)}" oninput="DramaStudio.setReviewDraft(${no},'voiceover_line',this.value)" />
                    </div>
                    <div>
                      <label class="i2v-sub-lbl">顶部大字（选填）</label>
                      <input type="text" class="ds-soft-input" style="background:#ffffff;border-color:#e5e7eb;" value="${esc(dr.on_screen_hook_text)}" oninput="DramaStudio.setReviewDraft(${no},'on_screen_hook_text',this.value)" />
                    </div>
                  </div>
                  <details>
                    <summary style="cursor:pointer;font-size:11.5px;color:#64748b;font-weight:500;">补充表演与镜头要求（选填，留空沿用 AI 导演编排）</summary>
                    <textarea class="ds-soft-input" rows="2" style="margin-top:6px;background:#ffffff;border-color:#e5e7eb;font-size:12px;" placeholder="可补充想要的表情、动作或景别调整，留空则保持 AI 导演自动规划" oninput="DramaStudio.setReviewDraft(${no},'video_motion_prompt',this.value)">${esc(dr.video_motion_prompt)}</textarea>
                  </details>
                </div>`;
            }).join('')}
          </div>
        </div>`;
    } else if (t.status === 'completed' && t.video) {
      stageContent = `
        <div style="display:flex;flex-direction:column;align-items:center;gap:16px;padding-top:6px;">
          <video controls playsinline src="${esc(t.video.url)}" poster="${esc(t.video.poster_url || '')}" style="max-width:100%;max-height:540px;border-radius:12px;background:#0f172a;box-shadow:0 12px 32px rgba(10,22,40,0.12);"></video>
          <div style="width:100%;display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;padding-top:14px;border-top:1px solid #f0f2f5;">
            <div style="font-size:12.5px;color:#64748b;">
              <b style="color:#0f172a;">${esc(t.video.name || t.name)}</b> · ${esc(t.video.spec_summary || t.spec_summary || '')}
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              <a class="ds-dark-btn sm" style="text-decoration:none;" href="${esc(t.video.url)}" download>下载高清 MP4</a>
              <button type="button" class="ds-white-btn" onclick="DramaStudio.remixHooksForActive()" ${DRM.remixing ? 'disabled' : ''}>${DRM.remixing ? '裂变中…' : '裂变 3 版冲突开头'}</button>
              <button type="button" class="ds-white-btn" onclick="if(window.__flowaiOpenDiagModal)window.__flowaiOpenDiagModal('${t.id}')">不满意改一版</button>
              <button type="button" class="ds-ghost-btn" onclick="if(window.openVideoSub)window.openVideoSub('library')">成品视频库</button>
            </div>
          </div>
        </div>`;
    } else if (t.status === 'failed') {
      stageContent = `
        <div class="ds-center-wait">
          <div style="font-size:15px;font-weight:700;color:#be123c;">剧情带货生成中断</div>
          <div class="ds-wait-s" style="max-width:460px;margin:8px auto 18px;">${esc(t.error_message || '临时网络或模型波动，已完成的剧情剧本已保留，断点重试不会重复计费')}</div>
          <button type="button" class="ds-dark-btn" onclick="DramaStudio.retryActiveTask()">断点重试</button>
        </div>`;
    } else if (t.status === 'cancelled') {
      stageContent = `
        <div class="ds-center-wait">
          <div class="ds-wait-t">任务已取消</div>
          <div class="ds-wait-s" style="margin-bottom:16px;">未执行步骤已中止，可随时重新开拍</div>
          <button type="button" class="ds-dark-btn" onclick="DramaStudio.makeAnotherFromTask()">重新配置并拍摄</button>
        </div>`;
    } else {
      const pct = Math.max(5, Math.min(99, Math.round(Number(t.progress || 8))));
      stageContent = `
        <div class="ds-center-wait">
          <span class="ds-spinner"></span>
          <div class="ds-wait-t">${esc(runningLbl)} · ${pct}%</div>
          <div class="ds-wait-s">AI 正在 1 次直出完整 30s 原生音画微短剧（自动锁死双人角色与商品外观），预计 3–6 分钟</div>
        </div>`;
    }

    const rightStage = `
      <section class="i2v-right-panel">
        <div class="i2v-showcase-card" style="gap:18px;">
          <div class="ds-steps-clean">
            ${stDef.map((s, idx) => `
              ${idx > 0 ? '<div class="ds-step-rail"></div>' : ''}
              <div class="ds-step-node ${stepState(s.key)}">
                <span class="ds-step-dot">${stepState(s.key) === 'done' ? '✓' : s.num}</span>
                <span>${s.label}</span>
              </div>`).join('')}
          </div>
          ${stageContent}
        </div>
      </section>`;

    return leftSummary + rightStage;
  }

  function render() {
    const root = document.getElementById('dramaStudioRoot');
    if (!root || !DRM.inited) return;
    const isTask = DRM.view === 'task';
    const bodyHtml = isTask
      ? renderTaskSplitView()
      : (renderSetupLeftForm() + renderSetupRightCanvas());
    root.innerHTML = `<div class="i2v-shell">${renderPageHead()}<div class="i2v-split${isTask ? ' is-task-view' : ''}">${bodyHtml}</div></div>`;
  }

  window.DramaStudio = {
    init,
    openTask,
    startNewTask,
    makeAnotherFromTask,
    uploadProductFiles,
    makePrimaryImage,
    removeImage,
    openLibPicker,
    setLibTab: (t) => { DRM.libTab = t; renderLibPicker(); },
    toggleLibAsset,
    applySku,
    aiWritePoints,
    sanitizeDetail,
    submitCreateTask,
    approvePausedTask,
    remixHooksForActive,
    cancelActiveTask,
    retryActiveTask,
    openHistoryDrawer,
    setHistoryScope,
    stopPolling,
    toggleMore: () => { DRM.moreOpen = !DRM.moreOpen; render(); },
    setField: (k, v) => { DRM[k] = v; render(); },
    setText: (k, v) => { DRM[k] = v; },
    pickTemplate: (id) => {
      DRM.templateId = id;
      const tpl = getTemplates().find(t => t.id === id);
      if (tpl && tpl.cast_hint) DRM.castMode = tpl.cast_hint;
      render();
    },
    setReviewDraft: (no, k, v) => {
      if (!DRM.reviewDrafts[no]) DRM.reviewDrafts[no] = {};
      DRM.reviewDrafts[no][k] = v;
    },
    onMarketChange: (code) => {
      DRM.targetRegion = code;
      const m = MARKET_OPTIONS.find(x => x.code === code);
      if (m) DRM.language = m.lang;
      render();
    },
    onNameInput: (v) => {
      DRM.productName = v;
      const btn = document.getElementById('drmMinSubmitBtn');
      if (btn) btn.disabled = !(DRM.images.length >= 1 && DRM.productName.trim().length > 0 && !DRM.submitting);
      const tEl = document.getElementById('drmLiveTitleEl');
      if (tEl) tEl.textContent = v.trim() || (DRM.images.length ? '你的商品' : '上传任意品类商品图');
    },
    onDetailInput: (v) => {
      DRM.productDetail = v;
      const cEl = document.getElementById('drmMinDetailLen');
      if (cEl) cEl.textContent = String(v.length);
      const warnSlot = document.getElementById('drmCompWarnSlot');
      if (warnSlot) {
        const hits = findComplianceHits(v);
        warnSlot.innerHTML = hits.length
          ? `<div class="ds-quiet-note err" style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:2px;"><span>检测到广告敏感词：${hits.map(h => esc(h.blocked_term)).join('、')}</span><button type="button" class="ds-white-btn" onclick="DramaStudio.sanitizeDetail()">一键去敏</button></div>`
          : '';
      }
    },
  };
})();
