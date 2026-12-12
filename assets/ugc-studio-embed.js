/* FlowAI UGC Seeding Studio — 42:58 Soft Dual-Panel + Anti-Ad 4-Beat Board & 3-Creator Matrix (商业视频 · UGC 种草)
 * Differentiated anti-ad DNA:
 * - Handheld smartphone 24-28mm perspective, natural window daylight, imperfect spoken cadence ("先抑后扬")
 * - Direct product truth lock with restrained native captions by default
 * - 2 cost tiers (pro_s25 high-fidelity native audio | volume_s20 ultra-low-cost matrix testing)
 * - 1-click 3-creator matrix mode (batch_hooks = 1 | 3) + post-delivery 3-persona remix
 */
(function () {
  if (window.UGCStudio) return;

  const RATIO_OPTIONS = [
    { id: '9:16', label: 'TikTok · 9:16', short: 'TikTok 9:16' },
    { id: '16:9', label: '亚马逊 · 16:9', short: '亚马逊 16:9' },
    { id: '1:1', label: '信息流 · 1:1', short: '信息流 1:1' },
  ];

  const DURATION_OPTIONS = [
    { val: 15, label: '15 秒（经典种草 · 推荐）' },
    { val: 10, label: '10 秒（极速跑量）' },
    { val: 20, label: '20 秒（深度实测）' },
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

  const DEFAULT_FORMATS = [
    {
      id: 'ugc_honest_review',
      name: '实话实说测评（先抑后扬）',
      tag: '全品类信任王牌',
      hands_only: false,
      hook_formula: '0–3s 真实犹豫/微吐槽破冰 → 拿出实物上手实测 → 近景细节佐证 → 朋友式大实话安利',
      beats_preview: [
        { time: '0–3s', role: '微吐槽破冰', desc: '手持自拍感开场：“老实说我一开始以为是智商税…”' },
        { time: '3–7s', role: '上手展示', desc: '自然拿起真实商品展示外观细节与日常尺寸参照' },
        { time: '7–12s', role: '感官实测', desc: '近景实操演示核心体验（质地/效果/真实拟音）' },
        { time: '12–15s', role: '大实话收尾', desc: '点出最打动自己的 1 个理由，像给闺蜜安利一样自然收口' },
      ],
    },
    {
      id: 'ugc_unbox_first',
      name: '真实快递开箱初体验',
      tag: '礼盒 / 食品 / 3C / 颜值品',
      hands_only: false,
      hook_formula: '0–3s 刚收快递随手拍拆封 → 第一眼颜值/细节惊喜 → 迫不及待现场试用 → 分享真实初印象',
      beats_preview: [
        { time: '0–3s', role: '拆箱钩子', desc: '窗边桌面随手拆封：“等了一周的快递终于到了！”' },
        { time: '3–7s', role: '第一眼细节', desc: '取出商品近景细看质感、配色与包装做工（100% 锁形）' },
        { time: '7–12s', role: '现场初试', desc: '当场打开/倒出/戴上/试用，捕捉真实惊喜微表情与拟音' },
        { time: '12–15s', role: '种草定格', desc: '自然点评第一印象，画面干净稳态收尾' },
      ],
    },
    {
      id: 'ugc_grwm_daily',
      name: 'GRWM 边用边聊随手拍',
      tag: '美妆 / 个护 / 营养 / 便携',
      hands_only: false,
      hook_formula: '0–3s 日常准备出门边聊边拿 → 顺手使用展示真实体感 → 自然分享最近离不开的理由 → 轻松种草',
      beats_preview: [
        { time: '0–3s', role: '日常切入', desc: '梳妆台/桌边手机架拍，像和朋友视频一样随性聊天' },
        { time: '3–7s', role: '顺手登场', desc: '自然拿起目标商品放进日常流程，毫无硬广生硬感' },
        { time: '7–12s', role: '真实上身', desc: '亲手涂抹/冲泡/使用并拉近给到真实质感与好状态' },
        { time: '12–15s', role: '顺口安利', desc: '轻松一句“最近每天都离不开它”，自然落幅' },
      ],
    },
    {
      id: 'ugc_compare_switch',
      name: '踩坑对比 · 为什么换它',
      tag: '升级替代 / 性价比 / 家居',
      hands_only: false,
      hook_formula: '0–3s 吐槽之前踩过的雷 → 展示换上这款后的肉眼差距 → 关键结构/细节特写 → 省钱避坑建议',
      beats_preview: [
        { time: '0–3s', role: '踩坑共鸣', desc: '“以前买过一堆踩雷的，直到换了它才懂差距…”' },
        { time: '3–7s', role: '亮点直击', desc: '把目标商品举到镜头前直指最解决痛点的核心设计' },
        { time: '7–12s', role: '对比实证', desc: '近景实测展示顺滑/好用/真材实料的肉眼差异' },
        { time: '12–15s', role: '避坑总结', desc: '干脆一句避坑建议，引导直接抄作业' },
      ],
    },
    {
      id: 'ugc_pov_hands',
      name: '第一视角纯手部实测',
      tag: '不露脸 · 极致真实 · 零人脸风险',
      hands_only: true,
      hook_formula: '0–3s 手机俯拍/第一视角开干 → 纯手部拆封实操演示 → 微距质感与真实拟音 → 轻松画外音种草',
      beats_preview: [
        { time: '0–3s', role: 'POV 开场', desc: '手机第一视角手部入画直接开启实操，配随性画外音' },
        { time: '3–7s', role: '细节展示', desc: '单手翻转/轻触展示商品真实轮廓、材质与工艺细节' },
        { time: '7–12s', role: '沉浸实测', desc: '一左一右双手真实演示使用过程与清晰操作拟音' },
        { time: '12–15s', role: '干净定格', desc: '手部轻放稳态收尾，画外音利落点出购买理由' },
      ],
    },
    {
      id: 'ugc_repurchase_share',
      name: '真实回购 · 忍不住安利',
      tag: '复购快消 / 食品 / 日用',
      hands_only: false,
      hook_formula: '0–3s 亮出“这是我第 N 次回购” → 边用边讲为什么全家/朋友都爱 → 细节佐证 → 真诚推荐',
      beats_preview: [
        { time: '0–3s', role: '回购钩子', desc: '“真不是吹，这已经是我今年回购第 3 次了…”' },
        { time: '3–7s', role: '高频场景', desc: '真实日常场景里顺手拿出使用，极具长期真实感' },
        { time: '7–12s', role: '质感背书', desc: '近景拉近呈现经得起考验的品质与体验细节' },
        { time: '12–15s', role: '朋友推荐', desc: '真诚一句“还在犹豫的闭眼冲”，自然温暖收口' },
      ],
    },
  ];

  const DEFAULT_PERSONAS = [
    { id: 'everyday_friend', name: '真实买家 / 闺蜜感', tag: '自然亲切 · 通杀' },
    { id: 'picky_reviewer', name: '挑剔成分党 / 测评派', tag: '理性重实测 · 高客单' },
    { id: 'busy_pro', name: '熬夜打工人 / 效率派', tag: '省时救急 · 办公居家' },
    { id: 'home_mom', name: '居家宝妈 / 务实派', tag: '重安全省心与耐用' },
  ];

  const UGC = {
    inited: false,
    view: 'setup',           // 'setup' | 'task'
    tasks: [],               // ugc_seeding tasks
    activeTaskId: null,
    activeTask: null,
    pollTimer: null,
    pasteBound: false,
    submitting: false,
    aiWriting: false,
    approving: false,
    remixing: false,
    // Tier 1–3 form state
    productId: null,
    images: [],              // [{ asset_id, url, name }] max 6
    productName: '',
    productDetail: '',
    formatId: 'ugc_honest_review',
    personaId: 'everyday_friend',
    ratio: '9:16',
    duration: 15,
    targetRegion: 'US',
    language: '英文',
    // Tier 4 collapsed settings
    costTier: 'pro_s25',     // pro_s25 (高保真原生音画 · 8点) | volume_s20 (极致跑量测款档 · 6点)
    reviewMode: 'smart',     // smart | always | never
    hostId: 'auto',
    locationId: 'auto',
    packStyle: 'sub_only',   // sub_only (UGC默认仅原生短字幕) | clean | full
    creativeReq: '',
    batchHooks: 1,           // 1 | 3 (3-creator matrix mode)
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

  function getFormats() {
    const cfg = (typeof window.__flowaiGetLiveCfg === 'function' ? window.__flowaiGetLiveCfg() : null) || {};
    const list = cfg.ugc_formats;
    return Array.isArray(list) && list.length ? list : DEFAULT_FORMATS;
  }

  function getPersonas() {
    const cfg = (typeof window.__flowaiGetLiveCfg === 'function' ? window.__flowaiGetLiveCfg() : null) || {};
    const list = cfg.ugc_personas;
    return Array.isArray(list) && list.length ? list : DEFAULT_PERSONAS;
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
    if (document.getElementById('ugcHistoryDrawer')) return;
    const host = document.createElement('div');
    host.innerHTML = `
      <!-- UGC History Slide-Over Drawer -->
      <div class="ds-drawer-mask" id="ugcHistoryDrawer" onclick="if(event.target===this)this.classList.remove('open')">
        <div class="ds-drawer-panel">
          <div style="display:flex;align-items:center;justify-content:space-between;padding:16px 20px;border-bottom:1px solid #eceef2;">
            <b style="font-size:15px;">历史 UGC 种草</b>
            <button type="button" class="ds-ghost-btn" onclick="document.getElementById('ugcHistoryDrawer').classList.remove('open')">关闭</button>
          </div>
          <div id="ugcHistoryDrawerBody" style="flex:1;overflow-y:auto;padding:14px 16px;"></div>
        </div>
      </div>

      <!-- UGC Asset / SKU Picker -->
      <div class="modal-mask" id="ugcLibPickerModal" onclick="if(event.target===this)this.classList.remove('open')">
        <div class="modal-box" style="max-width:680px;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
            <b style="font-size:15px;">从素材 / SKU 库选择商品图</b>
            <button type="button" class="ds-ghost-btn" onclick="document.getElementById('ugcLibPickerModal').classList.remove('open')">关闭</button>
          </div>
          <div class="ds-seg-quiet" style="margin-bottom:12px;">
            <button type="button" id="ugcLibTabAssets" class="active" onclick="UGCStudio.setLibTab('assets')">图片素材</button>
            <button type="button" id="ugcLibTabSkus" onclick="UGCStudio.setLibTab('skus')">商品 SKU（一键带入）</button>
          </div>
          <div id="ugcLibPickerBody" style="max-height:420px;overflow-y:auto;"></div>
        </div>
      </div>
    `;
    document.body.appendChild(host);
  }

  function bindGlobalPasteOnce() {
    if (UGC.pasteBound) return;
    UGC.pasteBound = true;
    document.addEventListener('paste', (e) => {
      const pageEl = document.getElementById('page-ugc');
      if (!pageEl || !pageEl.classList.contains('active') || UGC.view !== 'setup') return;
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
    if (!wl.ratios.some(r => r.id === UGC.ratio)) UGC.ratio = wl.ratios[0].id;
    if (!wl.langs.some(l => l.id === UGC.language)) UGC.language = wl.langs[0].id;

    UGC.inited = true;
    if (opts && opts.taskId) {
      await loadTaskHistory();
      await openTask(opts.taskId);
      return;
    }
    if (opts && opts.forceSetup) {
      stopPolling();
      UGC.view = 'setup';
      UGC.activeTaskId = null;
      UGC.activeTask = null;
    }
    render();
    await Promise.all([loadTaskHistory(), loadHostsAndLocations()]);
    render();
  }

  async function loadTaskHistory() {
    try {
      const res = await api('/api/v1/tasks?limit=100');
      UGC.tasks = (res.items || []).filter(t => t.pipeline_type === 'ugc_seeding');
    } catch (_) { /* ignore */ }
  }

  async function loadHostsAndLocations() {
    if (UGC.hosts.length || UGC.locations.length) return;
    try {
      const [hRes, lRes] = await Promise.all([
        api('/api/v1/hosts').catch(() => ({ items: [] })),
        api('/api/v1/locations').catch(() => ({ items: [] })),
      ]);
      UGC.hosts = hRes.items || [];
      UGC.locations = lRes.items || [];
    } catch (_) { /* ignore */ }
  }

  function startNewTask() {
    stopPolling();
    UGC.view = 'setup';
    UGC.activeTaskId = null;
    UGC.activeTask = null;
    UGC.reviewDrafts = {};
    document.getElementById('ugcHistoryDrawer')?.classList.remove('open');
    render();
  }

  function makeAnotherFromTask() {
    const t = UGC.activeTask;
    stopPolling();
    if (t) {
      const snap = t.input_snapshot || {};
      const p = snap.params || {};
      UGC.productName = t.product_name || snap.product_name || t.name.replace(/_UGC种草.*$/, '') || UGC.productName;
      if (snap.product_detail) UGC.productDetail = snap.product_detail;
      if (p.ratio) UGC.ratio = p.ratio;
      if (p.duration) UGC.duration = Number(p.duration) || UGC.duration;
      if (p.language) UGC.language = p.language;
      if (snap.target_region) UGC.targetRegion = snap.target_region;
      if (snap.ugc_format_id) UGC.formatId = snap.ugc_format_id;
      if (snap.ugc_persona_id) UGC.personaId = snap.ugc_persona_id;
      if (snap.ugc_cost_tier) UGC.costTier = snap.ugc_cost_tier;
      if (snap.review_mode) UGC.reviewMode = snap.review_mode;
      if (!UGC.images.length && Array.isArray(snap.image_asset_ids) && snap.image_asset_ids.length) {
        UGC.images = snap.image_asset_ids.slice(0, 6).map(aid => ({
          asset_id: aid,
          url: `/api/v1/assets/${encodeURIComponent(aid)}/content`,
          name: '',
        }));
      }
    }
    UGC.view = 'setup';
    UGC.activeTaskId = null;
    UGC.activeTask = null;
    UGC.reviewDrafts = {};
    render();
  }

  // ==================== UPLOADS & LIBRARY PICKER ====================
  async function uploadProductFiles(fileList) {
    const files = Array.from(fileList || []).filter(f => f && f.type && f.type.startsWith('image/'));
    if (!files.length) return;
    const room = 6 - UGC.images.length;
    if (room <= 0) { notify('最多上传 6 张商品图'); return; }
    for (const f of files.slice(0, room)) {
      try {
        const fd = new FormData();
        fd.append('file', f);
        fd.append('category', 'product');
        const up = await api('/api/v1/uploads', { method: 'POST', body: fd });
        const aid = up.asset_id || up.id;
        if (aid && !UGC.images.some(x => x.asset_id === aid)) {
          UGC.images.push({ asset_id: aid, url: up.url || `/api/v1/assets/${encodeURIComponent(aid)}/content`, name: up.title || f.name });
        }
      } catch (e) {
        notify('图片上传失败：' + e.message);
      }
    }
    render();
  }

  function makePrimaryImage(idx) {
    if (idx <= 0 || idx >= UGC.images.length) return;
    const [picked] = UGC.images.splice(idx, 1);
    UGC.images.unshift(picked);
    render();
  }

  function removeImage(idx) {
    UGC.images.splice(idx, 1);
    render();
  }

  async function openLibPicker() {
    ensureOverlaysMounted();
    document.getElementById('ugcLibPickerModal').classList.add('open');
    const body = document.getElementById('ugcLibPickerBody');
    body.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text-muted);font-size:12.5px;">正在加载素材与 SKU…</div>';
    try {
      const [aRes, pRes] = await Promise.all([api('/api/v1/assets?kind=image&limit=80'), api('/api/v1/products')]);
      UGC.libAssets = aRes.items || [];
      UGC.libProducts = pRes.items || [];
      renderLibPicker();
    } catch (e) {
      body.innerHTML = `<div style="padding:24px;color:var(--rose);font-size:12.5px;">加载失败：${esc(e.message)}</div>`;
    }
  }

  function renderLibPicker() {
    const body = document.getElementById('ugcLibPickerBody');
    if (!body) return;
    document.getElementById('ugcLibTabAssets')?.classList.toggle('active', UGC.libTab === 'assets');
    document.getElementById('ugcLibTabSkus')?.classList.toggle('active', UGC.libTab === 'skus');
    if (UGC.libTab === 'assets') {
      if (!UGC.libAssets.length) {
        body.innerHTML = '<div style="padding:36px;text-align:center;color:var(--text-muted);font-size:12.5px;">资产库暂无图片素材，可直接拖拽本地图片上传</div>';
        return;
      }
      body.innerHTML = `<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(108px,1fr));gap:10px;">
        ${UGC.libAssets.map(a => {
          const sel = UGC.images.some(x => x.asset_id === a.id);
          return `<button type="button" onclick="UGCStudio.toggleLibAsset('${a.id}')" style="border:1.5px solid ${sel ? '#0b2245' : '#e5e7eb'};border-radius:10px;overflow:hidden;background:#fff;padding:0;cursor:pointer;position:relative;text-align:left;">
            <img loading="lazy" src="${a.url}" style="width:100%;height:88px;object-fit:cover;display:block;" />
            <div style="padding:5px 7px;font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:#334155;">${esc(a.title || a.filename)}</div>
            ${sel ? '<span style="position:absolute;top:5px;right:5px;width:18px;height:18px;border-radius:50%;background:#0b2245;color:#fff;font-size:11px;display:grid;place-items:center;">✓</span>' : ''}
          </button>`;
        }).join('')}
      </div>`;
    } else {
      if (!UGC.libProducts.length) {
        body.innerHTML = '<div style="padding:36px;text-align:center;color:var(--text-muted);font-size:12.5px;">暂无商品 SKU</div>';
        return;
      }
      body.innerHTML = `<div style="display:flex;flex-direction:column;gap:8px;">
        ${UGC.libProducts.map(p => {
          const thumb = (p.images && p.images[0] && p.images[0].url) || '';
          return `<div style="display:flex;align-items:center;gap:12px;padding:10px 12px;border:1px solid #eceef2;border-radius:10px;background:#fafbfd;">
            ${thumb ? `<img loading="lazy" src="${thumb}" style="width:52px;height:52px;border-radius:8px;object-fit:cover;flex-shrink:0;" />` : '<div style="width:52px;height:52px;border-radius:8px;background:#eef1f5;display:grid;place-items:center;font-size:11px;color:#94a3b8;flex-shrink:0;">无图</div>'}
            <div style="flex:1;min-width:0;">
              <div style="font-size:13px;font-weight:700;color:#0f172a;">${esc(p.name)}</div>
              <div style="font-size:11.5px;color:#64748b;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc((p.detail || '').slice(0, 80))}</div>
            </div>
            <button type="button" class="ds-dark-btn sm" onclick="UGCStudio.applySku('${p.id}')">带入</button>
          </div>`;
        }).join('')}
      </div>`;
    }
  }

  function toggleLibAsset(aid) {
    const idx = UGC.images.findIndex(x => x.asset_id === aid);
    if (idx >= 0) {
      UGC.images.splice(idx, 1);
    } else {
      if (UGC.images.length >= 6) { notify('最多选择 6 张商品图'); return; }
      const a = UGC.libAssets.find(x => x.id === aid);
      if (a) UGC.images.push({ asset_id: a.id, url: a.url, name: a.title || a.filename });
    }
    renderLibPicker();
    render();
  }

  function applySku(pid) {
    const p = UGC.libProducts.find(x => x.id === pid);
    if (!p) return;
    UGC.productId = p.id;
    UGC.productName = p.name || UGC.productName;
    if (p.detail) UGC.productDetail = p.detail;
    const imgs = (p.images || []).slice(0, 6).map(im => ({ asset_id: im.asset_id || im.id, url: im.url, name: im.title || '' }));
    if (imgs.length) UGC.images = imgs;
    document.getElementById('ugcLibPickerModal')?.classList.remove('open');
    notify(`已带入 SKU「${p.name}」`);
    render();
  }

  // ==================== AI HELP WRITE & COMPLIANCE ====================
  async function aiWritePoints() {
    if (UGC.aiWriting) return;
    if (!UGC.images.length && !UGC.productName.trim()) {
      notify('请先上传商品图或填写产品名称，再使用 AI 帮写');
      return;
    }
    UGC.aiWriting = true;
    render();
    try {
      const res = await api('/api/v1/design/ai-write-points', {
        method: 'POST',
        body: JSON.stringify({
          design_mode: 'product_set',
          image_asset_ids: UGC.images.map(x => x.asset_id),
          product_name: UGC.productName,
          site: UGC.targetRegion || 'US',
          language: UGC.language,
        }),
      });
      if (res.text) {
        UGC.productDetail = res.text;
        notify('AI 已提炼真实买家体验卖点，将转化为自然口语种草');
      }
    } catch (e) {
      notify('AI 帮写失败：' + e.message);
    } finally {
      UGC.aiWriting = false;
      render();
    }
  }

  function sanitizeDetail() {
    const hits = findComplianceHits(UGC.productDetail);
    let txt = UGC.productDetail;
    for (const h of hits) {
      if (!h.blocked_term) continue;
      const re = new RegExp(String(h.blocked_term).replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi');
      txt = txt.replace(re, h.safe_alternative || '');
    }
    UGC.productDetail = txt.trim();
    notify('已替换为合规表达');
    render();
  }

  // ==================== SUBMIT, POLLING, SCRIPT APPROVAL, 3-CREATOR MATRIX REMIX ====================
  async function submitCreateTask() {
    if (UGC.submitting) return;
    if (!UGC.images.length) { notify('请先上传至少 1 张商品图'); return; }
    if (!UGC.productName.trim()) { notify('请填写产品名称'); return; }

    UGC.submitting = true;
    render();
    try {
      const showHook = UGC.packStyle === 'full';
      const showSub = UGC.packStyle !== 'clean';
      const showCta = UGC.packStyle === 'full';
      const dur = Number(UGC.duration) || 15;
      const effTier = (UGC.costTier === 'volume_s20' && dur <= 15) ? 'volume_s20' : 'pro_s25';
      const nBatch = UGC.batchHooks === 3 ? 3 : 1;

      const payload = {
        mode: 'ugc',
        name: `${UGC.productName.trim().slice(0, 24)}_UGC种草`,
        product_id: UGC.productId || null,
        product_name: UGC.productName.trim(),
        product_detail: UGC.productDetail.trim(),
        creative_requirements: UGC.creativeReq.trim(),
        engine_tier: 'high',
        image_asset_ids: UGC.images.map(x => x.asset_id),
        host_id: UGC.hostId !== 'auto' ? UGC.hostId : 'Z001',
        location_id: UGC.locationId !== 'auto' ? UGC.locationId : 'P001',
        ugc_format_id: UGC.formatId || 'ugc_honest_review',
        ugc_persona_id: UGC.personaId || 'everyday_friend',
        ugc_cost_tier: effTier,
        ugc_host_explicit: UGC.hostId !== 'auto',
        ugc_location_explicit: UGC.locationId !== 'auto',
        target_region: UGC.targetRegion || 'US',
        review_mode: UGC.reviewMode || 'smart',
        pause_before_render: UGC.reviewMode === 'always',
        show_hook_text: showHook,
        show_subtitles: showSub,
        show_cta_card: showCta,
        batch_hooks: nBatch,
        params: {
          duration: dur,
          resolution: '720p',
          ratio: UGC.ratio || '9:16',
          language: UGC.language || '英文',
        },
      };
      const created = await api('/api/v1/tasks', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      const firstTask = Array.isArray(created.items) ? created.items[0] : created;
      if (!firstTask || !firstTask.id) throw new Error('未返回有效任务编号');

      UGC.activeTaskId = firstTask.id;
      UGC.activeTask = firstTask;
      UGC.reviewDrafts = {};
      UGC.view = 'task';
      if (Array.isArray(created.items) && created.items.length > 1) {
        notify(`已 1 键生成 ${created.items.length} 条不同素人种草矩阵任务，可在左侧快速切换查看`);
      } else {
        notify(`已提交 ${dur}s UGC 种草任务，AI 正在撰写反广告感口语脚本`);
      }
      if (typeof window.refreshTasksAndVideos === 'function') window.refreshTasksAndVideos();
      await loadTaskHistory();
      render();
      startPolling();
    } catch (e) {
      notify('提交失败：' + e.message);
    } finally {
      UGC.submitting = false;
      render();
    }
  }

  async function openTask(taskId) {
    document.getElementById('ugcHistoryDrawer')?.classList.remove('open');
    UGC.activeTaskId = taskId;
    UGC.view = 'task';
    UGC.reviewDrafts = {};
    try {
      const full = await api(`/api/v1/tasks/${encodeURIComponent(taskId)}`);
      UGC.activeTask = full;
      seedReviewDrafts(full);
      render();
      if (full.status === 'queued' || full.status === 'running') {
        startPolling();
      } else {
        stopPolling();
      }
    } catch (e) {
      notify('加载 UGC 任务失败：' + e.message);
    }
  }

  function seedReviewDrafts(task) {
    const s1 = (task?.steps || []).find(s => s.step_key === 'ugc_step1_script');
    const beats = (s1 && s1.output_contract && s1.output_contract.beats) || [];
    const drafts = {};
    for (const b of beats) {
      const no = Number(b.beat_no || 0);
      if (!no) continue;
      drafts[no] = {
        voiceover_line: String(b.spoken_line || ''),
        on_screen_hook_text: String(b.native_caption || ''),
        video_motion_prompt: String(b.camera_and_action_en || ''),
      };
    }
    UGC.reviewDrafts = drafts;
  }

  function stopPolling() {
    if (UGC.pollTimer) {
      clearTimeout(UGC.pollTimer);
      UGC.pollTimer = null;
    }
  }

  function startPolling() {
    stopPolling();
    if (!UGC.activeTaskId || UGC.view !== 'task') return;
    UGC.pollTimer = setTimeout(async () => {
      const pageEl = document.getElementById('page-ugc');
      if (document.hidden || !pageEl || !pageEl.classList.contains('active')) {
        startPolling();
        return;
      }
      try {
        const fresh = await api(`/api/v1/tasks/${encodeURIComponent(UGC.activeTaskId)}`);
        const wasPaused = UGC.activeTask && UGC.activeTask.status === 'paused';
        UGC.activeTask = fresh;
        if (fresh.status === 'paused' && !wasPaused) seedReviewDrafts(fresh);
        if (fresh.batch_id) await loadTaskHistory();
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
    if (!UGC.activeTaskId || UGC.approving) return;
    UGC.approving = true;
    render();
    try {
      const shots = Object.keys(UGC.reviewDrafts).map(k => ({
        shot_no: Number(k),
        voiceover_line: UGC.reviewDrafts[k].voiceover_line,
        on_screen_hook_text: UGC.reviewDrafts[k].on_screen_hook_text,
        video_motion_prompt: UGC.reviewDrafts[k].video_motion_prompt,
      }));
      const updated = await api(`/api/v1/tasks/${encodeURIComponent(UGC.activeTaskId)}/approve-keyframes`, {
        method: 'POST',
        body: JSON.stringify({ shots }),
      });
      UGC.activeTask = updated;
      notify('已确认种草口语脚本，正在直出手机实拍原生音画');
      if (typeof window.refreshTasksAndVideos === 'function') window.refreshTasksAndVideos();
      render();
      startPolling();
    } catch (e) {
      notify('确认失败：' + e.message);
    } finally {
      UGC.approving = false;
      render();
    }
  }

  async function remixPersonasForActive() {
    if (!UGC.activeTaskId || UGC.remixing) return;
    UGC.remixing = true;
    render();
    try {
      const res = await api(`/api/v1/tasks/${encodeURIComponent(UGC.activeTaskId)}/remix-hooks`, {
        method: 'POST',
        body: JSON.stringify({ count: 3 }),
      });
      notify(`已裂变 ${res.count || 3} 条不同素人画像种草变体，可在「历史种草」查看`);
      await loadTaskHistory();
      if (typeof window.refreshTasksAndVideos === 'function') window.refreshTasksAndVideos();
    } catch (e) {
      notify('裂变失败：' + e.message);
    } finally {
      UGC.remixing = false;
      render();
    }
  }

  async function cancelActiveTask() {
    if (!UGC.activeTaskId) return;
    if (!confirm('确认取消当前 UGC 种草任务？未执行步骤会立即止损。')) return;
    try {
      const updated = await api(`/api/v1/tasks/${encodeURIComponent(UGC.activeTaskId)}/cancel`, { method: 'POST' });
      UGC.activeTask = updated;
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
    if (!UGC.activeTaskId) return;
    try {
      await api(`/api/v1/tasks/${encodeURIComponent(UGC.activeTaskId)}/retry`, { method: 'POST' });
      notify('已从断点重新提交，上游脚本自动复用');
      await openTask(UGC.activeTaskId);
    } catch (e) {
      notify('重试失败：' + e.message);
    }
  }

  // ==================== HISTORY DRAWER ====================
  function setHistoryScope(scope) {
    UGC.historyScope = scope === 'mine' ? 'mine' : 'all';
    openHistoryDrawer();
  }

  async function openHistoryDrawer() {
    ensureOverlaysMounted();
    await loadTaskHistory();
    const drawer = document.getElementById('ugcHistoryDrawer');
    const body = document.getElementById('ugcHistoryDrawerBody');
    if (!drawer || !body) return;
    const me = window.__flowaiMe || null;
    const isPersonal = Boolean(me && me.org_type === 'personal');
    const scope = isPersonal ? 'all' : UGC.historyScope;
    const list = UGC.tasks.filter(t => {
      if (scope === 'mine' && me && t.created_by && t.created_by !== me.id) return false;
      return true;
    });
    const stZh = { queued: '排队中', running: '拍摄中', paused: '待审脚本', completed: '已完成', failed: '未完成', cancelled: '已取消' };
    const scopeBar = !isPersonal ? `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
        <span style="font-size:12px;color:var(--text-muted);">共 ${list.length} 条记录</span>
        <div class="scope-seg">
          <button type="button" class="scope-seg-btn ${scope === 'all' ? 'active' : ''}" onclick="UGCStudio.setHistoryScope('all')">全部</button>
          <button type="button" class="scope-seg-btn ${scope === 'mine' ? 'active' : ''}" onclick="UGCStudio.setHistoryScope('mine')">只看我的</button>
        </div>
      </div>` : '';
    if (!list.length) {
      body.innerHTML = `${scopeBar}<div style="padding:48px 16px;text-align:center;color:var(--text-muted);font-size:13px;">暂无 UGC 种草记录</div>`;
    } else {
      body.innerHTML = `${scopeBar}<div style="display:flex;flex-direction:column;gap:8px;">${list.map(t => {
        const thumb = (t.video && t.video.poster_url) || t.cover_url || '';
        return `
        <button type="button" class="ds-hist-row ${UGC.activeTaskId === t.id ? 'active' : ''}" onclick="UGCStudio.openTask('${t.id}')">
          <div class="ds-hist-thumb">${thumb ? `<img loading="lazy" src="${esc(thumb)}" />` : '<span>种</span>'}</div>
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

  // ==================== RENDERERS (42:58 SOFT DUAL-PANEL + 4-BEAT ANTI-AD BOARD) ====================
  function renderPageHead() {
    const hasTask = UGC.view === 'task' && UGC.activeTask;
    return `
      <div class="i2v-page-head">
        <div>
          <div class="i2v-page-title">UGC 种草</div>
          <div class="i2v-page-sub">真实买家手机随手拍测评、开箱、GRWM 与纯手部实测，极致反广告感，支持 1 键生成 3 素人跑量矩阵</div>
        </div>
        <div style="display:flex;align-items:center;gap:8px;">
          <button type="button" class="ds-white-btn" style="height:34px;padding:0 13px;" onclick="UGCStudio.openHistoryDrawer()">历史种草${UGC.tasks.length ? ` (${UGC.tasks.length})` : ''}</button>
          ${hasTask ? `<button type="button" class="ds-dark-btn sm" style="height:34px;padding:0 14px;" onclick="UGCStudio.startNewTask()">+ 新拍一条</button>` : ''}
        </div>
      </div>`;
  }

  function renderSetupLeftForm() {
    const wl = getSpecWhitelist();
    const formats = getFormats();
    const personas = getPersonas();
    const curFmt = formats.find(f => f.id === UGC.formatId) || formats[0];
    const curPersona = personas.find(p => p.id === UGC.personaId) || personas[0];
    const hits = findComplianceHits(UGC.productDetail);
    const canSubmit = UGC.images.length >= 1 && UGC.productName.trim().length > 0 && !UGC.submitting;
    const isVolEligible = UGC.duration <= 15;
    const effCostTier = (UGC.costTier === 'volume_s20' && isVolEligible) ? 'volume_s20' : 'pro_s25';

    const tierLbl = effCostTier === 'volume_s20' ? '极致跑量档（6点）' : '高保真原生音画（8点）';
    const revLbl = UGC.reviewMode === 'always' ? '先审口语脚本' : '智能免审直出';
    const moreSum = [curFmt.hands_only ? '纯手部 POV' : curPersona.name.split('/')[0].trim(), tierLbl, revLbl, UGC.language].join(' · ');

    const submitLabel = UGC.submitting
      ? '正在提交编导与实拍…'
      : (UGC.batchHooks === 3
        ? `1 键生成 3 条 ${UGC.duration}s 素人种草矩阵`
        : `开始生成 ${UGC.duration}s UGC 种草`);

    return `
      <aside class="i2v-left-card">
        <div class="i2v-left-scroll">
          <!-- TIER 1A: 商品图 * -->
          <div class="ds-block">
            <div class="ds-block-head">
              <span class="ds-block-lbl">商品图 <em class="ds-req">*</em></span>
              <button type="button" class="ds-text-action" onclick="UGCStudio.openLibPicker()">从素材 / SKU 库选</button>
            </div>
            <div class="ds-photo-row"
                 ondragover="event.preventDefault();this.classList.add('dragover')"
                 ondragleave="this.classList.remove('dragover')"
                 ondrop="event.preventDefault();this.classList.remove('dragover');UGCStudio.uploadProductFiles(event.dataTransfer.files)">
              ${UGC.images.map((im, idx) => `
                <div class="ds-photo-tile">
                  <img src="${im.url}" alt="" />
                  ${idx === 0 ? '<span class="ds-photo-main">主图</span>' : `<button type="button" class="ds-photo-setmain" onclick="UGCStudio.makePrimaryImage(${idx})">设主图</button>`}
                  <button type="button" class="ds-photo-del" onclick="UGCStudio.removeImage(${idx})" title="移除">×</button>
                </div>`).join('')}
              ${UGC.images.length < 6 ? `
                <label class="ds-photo-add" title="上传商品图（支持拖拽或 Ctrl+V 粘贴）">
                  <input type="file" accept="image/*" multiple style="display:none;" onchange="UGCStudio.uploadProductFiles(this.files);this.value=''" />
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
                </label>` : ''}
            </div>
            <div class="ds-muted-hint">已选 ${UGC.images.length} / 6 张 · 原图直出零融图失真，保持真实日常质感（支持 Ctrl+V 粘贴）</div>
          </div>

          <!-- TIER 1B: 产品名称 * -->
          <div class="ds-block">
            <label class="ds-block-lbl" for="ugcMinName">产品名称 <em class="ds-req">*</em></label>
            <input id="ugcMinName" type="text" class="ds-soft-input" value="${esc(UGC.productName)}" placeholder="输入商品简称，如：鲜炖燕窝 / 便携果汁杯 / 玻尿酸精华" oninput="UGCStudio.onNameInput(this.value)" />
          </div>

          <!-- TIER 1C: 种草体裁 * -->
          <div class="ds-block" style="gap:8px;">
            <span class="ds-block-lbl">种草体裁 <em class="ds-req">*</em></span>
            <div class="rep-bp-grid">
              ${formats.map(fmt => `
                <button type="button" class="rep-bp-item ${UGC.formatId === fmt.id ? 'active' : ''}" onclick="UGCStudio.pickFormat('${esc(fmt.id)}')">
                  <div class="rep-bp-name">${esc(fmt.name)}</div>
                  <div class="rep-bp-tag">${esc(fmt.tag || '全品类通用')}</div>
                </button>`).join('')}
            </div>
          </div>

          <!-- TIER 2: 核心卖点 & 真实体验点 (选填) -->
          <div class="ds-block">
            <div class="ds-block-head">
              <label class="ds-block-lbl" for="ugcMinDetail">核心卖点 &amp; 真实体验点 <span class="ds-opt-tag">选填</span></label>
              <button type="button" class="ds-white-btn" onclick="UGCStudio.aiWritePoints()" ${UGC.aiWriting ? 'disabled' : ''}>${UGC.aiWriting ? '识别中…' : 'AI 帮写'}</button>
            </div>
            <textarea id="ugcMinDetail" class="ds-soft-input ds-soft-ta" rows="3" maxlength="900" placeholder="留空由 AI 看图自动写大实话口语；补充最打动买家的 1–2 个真实体验细节（如：一抹就化、不黏腻、30 秒出杯），种草信任度翻倍" oninput="UGCStudio.onDetailInput(this.value)">${esc(UGC.productDetail)}</textarea>
            <div class="ds-char-cnt"><span id="ugcMinDetailLen">${UGC.productDetail.length}</span> / 900</div>
            <div id="ugcCompWarnSlot">${hits.length ? `
              <div class="ds-quiet-note err" style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:2px;">
                <span>检测到广告敏感词：${hits.map(h => esc(h.blocked_term)).join('、')}</span>
                <button type="button" class="ds-white-btn" onclick="UGCStudio.sanitizeDetail()">一键去敏</button>
              </div>` : ''}</div>
          </div>

          <!-- TIER 3: 输出规格 -->
          <div class="ds-block" style="gap:11px;">
            <span class="ds-block-lbl">输出规格</span>
            <div>
              <span class="i2v-sub-lbl">投放平台与画幅</span>
              <div class="i2v-platform-seg">
                ${wl.ratios.map(r => `
                  <button type="button" class="i2v-platform-btn ${UGC.ratio === r.id ? 'active' : ''}" onclick="UGCStudio.setField('ratio', '${esc(r.id)}')">${esc(r.label)}</button>`).join('')}
              </div>
            </div>
            <div class="i2v-spec-2col">
              <div>
                <label class="i2v-sub-lbl" for="ugcDurSel">视频时长</label>
                <select id="ugcDurSel" class="ds-soft-input" style="padding:8.5px 11px;" onchange="UGCStudio.onDurationChange(Number(this.value))">
                  ${DURATION_OPTIONS.map(d => `<option value="${d.val}" ${UGC.duration === d.val ? 'selected' : ''}>${esc(d.label)}</option>`).join('')}
                </select>
              </div>
              <div>
                <label class="i2v-sub-lbl" for="ugcMarketSel">目标市场与口语</label>
                <select id="ugcMarketSel" class="ds-soft-input" style="padding:8.5px 11px;" onchange="UGCStudio.onMarketChange(this.value)">
                  ${MARKET_OPTIONS.map(m => `<option value="${m.code}" ${UGC.targetRegion === m.code ? 'selected' : ''}>${esc(m.label)}</option>`).join('')}
                </select>
              </div>
            </div>
          </div>

          <!-- TIER 4: 1-Line Collapsible 更多设置 -->
          <div class="ds-settings-quiet">
            <button type="button" class="ds-settings-toggle" onclick="UGCStudio.toggleMore()">
              <div>
                <div class="ds-block-lbl">更多设置</div>
                <div class="ds-settings-sum">${esc(moreSum)}</div>
              </div>
              <span class="ds-settings-act">${UGC.moreOpen ? '收起 ∧' : '展开 ∨'}</span>
            </button>
            ${UGC.moreOpen ? `
              <div class="ds-settings-drawer">
                <div>
                  <label class="ds-set-lbl">${curFmt.hands_only ? '画外音人设口吻' : '出镜素人画像'}</label>
                  <select class="ds-soft-input" onchange="UGCStudio.setField('personaId', this.value)">
                    ${personas.map(p => `<option value="${esc(p.id)}" ${UGC.personaId === p.id ? 'selected' : ''}>${esc(p.name)}（${esc(p.tag)}）</option>`).join('')}
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">画质与跑量档位</label>
                  <select class="ds-soft-input" onchange="UGCStudio.setField('costTier', this.value)">
                    <option value="pro_s25" ${effCostTier === 'pro_s25' ? 'selected' : ''}>高保真原生音画（推荐 · 8 点）</option>
                    <option value="volume_s20" ${effCostTier === 'volume_s20' ? 'selected' : ''} ${isVolEligible ? '' : 'disabled'}>极致跑量测款档（省 25% · 6 点${isVolEligible ? '' : ' · 限 15s 内'}）</option>
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">出片前脚本确认</label>
                  <select class="ds-soft-input" onchange="UGCStudio.setField('reviewMode', this.value)">
                    <option value="smart" ${UGC.reviewMode === 'smart' ? 'selected' : ''}>智能免审（无硬广腔自动直出）</option>
                    <option value="always" ${UGC.reviewMode === 'always' ? 'selected' : ''}>每次先确认口语脚本</option>
                    <option value="never" ${UGC.reviewMode === 'never' ? 'selected' : ''}>全程直出不暂停</option>
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">口语与字幕语言</label>
                  <select class="ds-soft-input" onchange="UGCStudio.setField('language', this.value)">
                    ${wl.langs.map(l => `<option value="${esc(l.id)}" ${UGC.language === l.id ? 'selected' : ''}>${esc(l.label)}</option>`).join('')}
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">指定出镜人物 <span class="ds-opt-tag">选填</span></label>
                  <select class="ds-soft-input" onchange="UGCStudio.setField('hostId', this.value)">
                    <option value="auto" ${UGC.hostId === 'auto' ? 'selected' : ''}>AI 自动匹配真实素人</option>
                    ${UGC.hosts.map(h => `<option value="${esc(h.id)}" ${UGC.hostId === h.id ? 'selected' : ''}>${esc(h.name)}</option>`).join('')}
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">指定日常场景 <span class="ds-opt-tag">选填</span></label>
                  <select class="ds-soft-input" onchange="UGCStudio.setField('locationId', this.value)">
                    <option value="auto" ${UGC.locationId === 'auto' ? 'selected' : ''}>AI 自动匹配居家/桌面实景</option>
                    ${UGC.locations.map(l => `<option value="${esc(l.id)}" ${UGC.locationId === l.id ? 'selected' : ''}>${esc(l.name)}</option>`).join('')}
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">原生字幕包装</label>
                  <select class="ds-soft-input" onchange="UGCStudio.setField('packStyle', this.value)">
                    <option value="sub_only" ${UGC.packStyle === 'sub_only' ? 'selected' : ''}>仅原生短字幕（最反广告感 · 推荐）</option>
                    <option value="clean" ${UGC.packStyle === 'clean' ? 'selected' : ''}>纯净无字原片（适合平台自带字幕）</option>
                    <option value="full" ${UGC.packStyle === 'full' ? 'selected' : ''}>大字 + 字幕 + 片尾卡</option>
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">额外口语要求 <span class="ds-opt-tag">选填</span></label>
                  <input type="text" class="ds-soft-input" value="${esc(UGC.creativeReq)}" placeholder="如：像给闺蜜发语音、不要提价格、强调成分温和" oninput="UGCStudio.setText('creativeReq', this.value)" />
                </div>
              </div>` : ''}
          </div>
        </div>

        <!-- Sticky Quiet Submit Footer with 1-Click 3-Creator Matrix Toggle -->
        <div class="i2v-left-foot" style="display:flex;flex-direction:column;gap:9px;">
          <div class="i2v-platform-seg" style="grid-template-columns:1fr 1.35fr;">
            <button type="button" class="i2v-platform-btn ${UGC.batchHooks === 1 ? 'active' : ''}" onclick="UGCStudio.setField('batchHooks', 1)">单条直出</button>
            <button type="button" class="i2v-platform-btn ${UGC.batchHooks === 3 ? 'active' : ''}" onclick="UGCStudio.setField('batchHooks', 3)">批量 3 素人矩阵 · 测款</button>
          </div>
          <button type="button" id="ugcMinSubmitBtn" class="ds-dark-btn full" onclick="UGCStudio.submitCreateTask()" ${canSubmit ? '' : 'disabled'}>
            ${submitLabel}
          </button>
        </div>
      </aside>`;
  }

  function renderSetupRightCanvas() {
    const formats = getFormats();
    const personas = getPersonas();
    const curFmt = formats.find(f => f.id === UGC.formatId) || formats[0];
    const curPersona = personas.find(p => p.id === UGC.personaId) || personas[0];
    const ratioMeta = RATIO_OPTIONS.find(r => r.id === UGC.ratio) || { short: UGC.ratio };
    const marketMeta = MARKET_OPTIONS.find(m => m.code === UGC.targetRegion) || MARKET_OPTIONS[0];
    const hasUpload = UGC.images.length > 0;
    const rawBeats = curFmt.beats_preview || [];
    const beats = UGC.duration <= 11 ? rawBeats.slice(0, 3) : rawBeats;

    const personaTag = UGC.batchHooks === 3
      ? '3 位不同素人同步测款'
      : (curFmt.hands_only ? '纯手部第一视角 · 不露脸' : curPersona.name);

    const topInputStrip = hasUpload
      ? `
        <div class="i2v-before-bar">
          <div style="display:flex;gap:8px;flex-shrink:0;">
            ${UGC.images.slice(0, 3).map(im => `<img src="${im.url}" alt="" style="width:64px;height:64px;border-radius:10px;border:1px solid #e6e9ef;object-fit:cover;display:block;" />`).join('')}
          </div>
          <div style="min-width:0;">
            <div style="font-size:13.5px;font-weight:600;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
              <span id="ugcLiveTitleEl">${esc(UGC.productName.trim() || '你的商品')}</span>
              <span style="font-weight:500;color:#64748b;margin-left:6px;font-size:12px;">× ${esc(curFmt.name.split('（')[0])}</span>
            </div>
            <div style="font-size:12px;color:#64748b;margin-top:4px;line-height:1.5;">
              ${esc(personaTag)} · 手机手持自然窗光实拍 · 原生口语不带硬广腔
            </div>
          </div>
        </div>`
      : `
        <div class="i2v-before-bar">
          <img class="i2v-before-thumb" src="/assets/design-showcase/set_input_white.jpg" alt="示例商品图" style="width:64px;height:64px;" />
          <div style="min-width:0;">
            <div style="font-size:13.5px;font-weight:600;color:#1e293b;">
              <span id="ugcLiveTitleEl">${esc(UGC.productName.trim() || '上传任意品类商品图')}</span>
              <span style="font-weight:500;color:#64748b;margin-left:6px;font-size:12px;">× ${esc(curFmt.name.split('（')[0])}</span>
            </div>
            <div style="font-size:12px;color:#94a3b8;margin-top:3px;">
              用「先抑后扬微吐槽 + 手机手持窗光 + 真实上手实测拟音」击穿观众 0.8 秒广告防御心理
            </div>
          </div>
        </div>`;

    return `
      <section class="i2v-right-panel">
        <div class="i2v-right-head">
          <div>
            <div class="i2v-right-title">${UGC.duration}s 反广告感种草节拍 <span class="i2v-sample-tag">${esc(ratioMeta.short)} · ${esc(marketMeta.short)} · ${esc(UGC.language)}</span></div>
            <div class="i2v-right-sub">告别棚拍精装与播音腔：像真实买家在窗边随手拍分享，自带“先抑后扬”高信任感与原生字幕。</div>
          </div>
        </div>

        <div class="i2v-showcase-card">
          ${topInputStrip}
          <div class="i2v-ai-divider"><span>${UGC.duration} 秒 ${beats.length} 段真实买家种草结构 ↓</span></div>

          <div class="ugc-beats-grid">
            ${beats.map((b, idx) => {
              const isProdHit = idx === 1 || idx === 2;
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
            <div class="drm-arch-pill"><b>反精装手机实拍</b> · 自然窗光 + 手持呼吸感，零硬广味</div>
            <div class="drm-arch-pill"><b>极致跑量省本</b> · 零融图直出，支持低耗测款档（6 点/条）</div>
            <div class="drm-arch-pill"><b>1 键 3 素人矩阵</b> · 同步生成闺蜜 / 成分党 / 打工人 3 版测款</div>
          </div>
        </div>
      </section>`;
  }

  function renderTaskSplitView() {
    const t = UGC.activeTask;
    if (!t) return renderSetupLeftForm() + renderSetupRightCanvas();
    const steps = t.steps || [];
    const stepMap = Object.fromEntries(steps.map(s => [s.step_key, s]));
    const stDef = [
      { key: 'ugc_step1_script', num: '1', label: '反广告感 UGC 编导' },
      { key: 'ugc_step2_video_gen', num: '2', label: '手机实拍原生生成' },
      { key: 'ugc_step3_master_pack', num: '3', label: '原生字幕成片交付' },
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
    const stZh = { queued: '排队', running: '拍摄中', paused: '待审', completed: '完成', failed: '中断', cancelled: '取消' };
    const batchSiblings = t.batch_id ? UGC.tasks.filter(x => x.batch_id === t.batch_id) : [];

    const leftSummary = `
      <aside class="i2v-left-card">
        <div class="i2v-left-scroll">
          <div class="ds-block">
            <span class="ds-block-lbl">本条种草商品</span>
            ${t.cover_url ? `<img src="${esc(t.cover_url)}" style="width:76px;height:76px;object-fit:cover;border-radius:10px;border:1px solid #eceef2;" />` : ''}
            <div style="font-size:14px;font-weight:700;color:#0f172a;margin-top:4px;">${esc(t.product_name || t.name)}</div>
            <div style="font-size:12px;color:#64748b;">${esc(t.spec_summary || '')}</div>
          </div>
          ${batchSiblings.length > 1 ? `
            <div class="ds-block" style="gap:6px;">
              <span class="ds-block-lbl">同批素人矩阵（${batchSiblings.length} 条）</span>
              <div style="display:flex;flex-direction:column;gap:5px;">
                ${batchSiblings.map(sb => `
                  <button type="button" onclick="UGCStudio.openTask('${sb.id}')" style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:7px 9px;border-radius:8px;border:1px solid ${sb.id === t.id ? '#0b2245' : '#e6e9ef'};background:${sb.id === t.id ? '#f5f7fb' : '#fff'};cursor:pointer;text-align:left;font-size:11.8px;">
                    <span style="font-weight:${sb.id === t.id ? '700' : '500'};color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(sb.name.split('_').slice(-1)[0] || sb.name)}</span>
                    <span class="ds-hist-st ${sb.status}" style="font-size:10.5px;padding:1px 6px;">${stZh[sb.status] || esc(sb.status)}</span>
                  </button>`).join('')}
              </div>
            </div>` : ''}
          ${t.auto_approved_by_ai ? `<div class="ds-quiet-note" style="background:#ecfdf5;color:#047857;">✓ AI 反广告感体检通过，已自动免审直出</div>` : ''}
          ${t.duration_sec ? `<div class="ds-quiet-note">已用时 ${Math.round(t.duration_sec)} 秒${t.creator_name ? ` · 创建人 ${esc(t.creator_name)}` : ''}</div>` : ''}
          ${t.status === 'failed' && t.error_message ? `<div class="ds-quiet-note err">${esc(t.error_message)}</div>` : ''}
        </div>
        <div class="i2v-left-foot" style="display:flex;flex-direction:column;gap:8px;">
          <button type="button" class="ds-dark-btn full" onclick="UGCStudio.makeAnotherFromTask()">用同商品再拍一条</button>
          ${(t.status === 'queued' || t.status === 'running' || t.status === 'paused') ? `<button type="button" class="ds-ghost-btn" style="width:100%;" onclick="UGCStudio.cancelActiveTask()">取消任务</button>` : ''}
        </div>
      </aside>`;

    let stageContent = '';
    if (t.status === 'paused') {
      const s1 = stepMap.ugc_step1_script || {};
      const out1 = s1.output_contract || {};
      const beats = out1.beats || [];
      const refAssets = out1.direct_ref_assets || [];
      const angle = out1.ugc_angle || {};
      stageContent = `
        <div style="display:flex;flex-direction:column;gap:14px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
            <div>
              <div style="font-size:14.5px;font-weight:700;color:#0f172a;">确认种草口语脚本：${esc(angle.title || t.name)}</div>
              <div style="font-size:12px;color:#64748b;margin-top:2px;">可微调每段口语与原生短字幕，确认后直接生成手机实拍原生音画视频</div>
            </div>
            <button type="button" class="ds-dark-btn" onclick="UGCStudio.approvePausedTask()" ${UGC.approving ? 'disabled' : ''}>
              ${UGC.approving ? '正在下发实拍…' : '确认脚本并开始拍摄'}
            </button>
          </div>
          ${refAssets.length ? `
            <div style="display:flex;align-items:center;gap:10px;padding:10px 12px;border-radius:10px;background:#f8f9fb;flex-wrap:wrap;">
              <span style="font-size:11.8px;font-weight:600;color:#475569;">锁形商品素材：</span>
              ${refAssets.map(ra => `
                <div style="display:inline-flex;align-items:center;gap:6px;background:#fff;border:1px solid #e6e9ef;border-radius:8px;padding:3px 8px 3px 3px;">
                  <img src="${esc(ra.url)}" style="width:32px;height:32px;border-radius:6px;object-fit:cover;" />
                  <span style="font-size:11px;font-weight:600;color:#334155;">${esc(ra.ref_tag)} · ${esc(ra.role_label || '')}</span>
                </div>`).join('')}
            </div>` : ''}
          <div style="display:flex;flex-direction:column;gap:10px;">
            ${beats.map(b => {
              const no = Number(b.beat_no || 0);
              const dr = UGC.reviewDrafts[no] || { voiceover_line: b.spoken_line || '', on_screen_hook_text: b.native_caption || '', video_motion_prompt: b.camera_and_action_en || '' };
              return `
                <div style="border:1px solid #eceef2;border-radius:11px;padding:12px 14px;background:#fafbfd;display:flex;flex-direction:column;gap:8px;">
                  <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
                    <span style="font-size:12.5px;font-weight:700;color:#0f172a;">第 0${no} 段 · ${Number(b.start_sec || 0).toFixed(1)}s–${Number(b.end_sec || 0).toFixed(1)}s · ${esc(b.beat_role || '')}</span>
                    <span style="font-size:11.2px;color:#64748b;">${b.product_visible ? '商品清晰入画' : '情绪开场'}${b.foley_cue ? ' · 含实拍拟音' : ''}</span>
                  </div>
                  <div style="display:grid;grid-template-columns:1.6fr 1fr;gap:10px;">
                    <div>
                      <label class="i2v-sub-lbl">自然口语台词</label>
                      <input type="text" class="ds-soft-input" style="background:#ffffff;border-color:#e5e7eb;" value="${esc(dr.voiceover_line)}" oninput="UGCStudio.setReviewDraft(${no},'voiceover_line',this.value)" />
                    </div>
                    <div>
                      <label class="i2v-sub-lbl">原生短字幕</label>
                      <input type="text" class="ds-soft-input" style="background:#ffffff;border-color:#e5e7eb;" value="${esc(dr.on_screen_hook_text)}" oninput="UGCStudio.setReviewDraft(${no},'on_screen_hook_text',this.value)" />
                    </div>
                  </div>
                  <details>
                    <summary style="cursor:pointer;font-size:11.5px;color:#64748b;font-weight:500;">补充镜头与动作要求（选填，留空沿用 AI 实拍编排）</summary>
                    <textarea class="ds-soft-input" rows="2" style="margin-top:6px;background:#ffffff;border-color:#e5e7eb;font-size:12px;" placeholder="可补充希望呈现的手持动作或特写细节，留空则保持 AI 自动规划" oninput="UGCStudio.setReviewDraft(${no},'video_motion_prompt',this.value)">${esc(dr.video_motion_prompt)}</textarea>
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
              <button type="button" class="ds-white-btn" onclick="UGCStudio.remixPersonasForActive()" ${UGC.remixing ? 'disabled' : ''}>${UGC.remixing ? '裂变中…' : '裂变 3 位不同素人'}</button>
              <button type="button" class="ds-white-btn" onclick="if(window.__flowaiOpenDiagModal)window.__flowaiOpenDiagModal('${t.id}')">不满意改一版</button>
              <button type="button" class="ds-ghost-btn" onclick="if(window.openVideoSub)window.openVideoSub('library')">成品视频库</button>
            </div>
          </div>
        </div>`;
    } else if (t.status === 'failed') {
      stageContent = `
        <div class="ds-center-wait">
          <div style="font-size:15px;font-weight:700;color:#be123c;">UGC 种草生成中断</div>
          <div class="ds-wait-s" style="max-width:460px;margin:8px auto 18px;">${esc(t.error_message || '临时网络或模型波动，已完成的口语脚本已保留，断点重试不会重复计费')}</div>
          <button type="button" class="ds-dark-btn" onclick="UGCStudio.retryActiveTask()">断点重试</button>
        </div>`;
    } else if (t.status === 'cancelled') {
      stageContent = `
        <div class="ds-center-wait">
          <div class="ds-wait-t">任务已取消</div>
          <div class="ds-wait-s" style="margin-bottom:16px;">未执行步骤已中止，可随时重新开拍</div>
          <button type="button" class="ds-dark-btn" onclick="UGCStudio.makeAnotherFromTask()">重新配置并拍摄</button>
        </div>`;
    } else {
      const pct = Math.max(5, Math.min(99, Math.round(Number(t.progress || 8))));
      stageContent = `
        <div class="ds-center-wait">
          <span class="ds-spinner"></span>
          <div class="ds-wait-t">${esc(runningLbl)} · ${pct}%</div>
          <div class="ds-wait-s">AI 正在以手机手持自然光风格 1 次直出原生口语种草视频（零融图锁死实物外观），预计 2–4 分钟</div>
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
    const root = document.getElementById('ugcStudioRoot');
    if (!root || !UGC.inited) return;
    const isTask = UGC.view === 'task';
    const bodyHtml = isTask
      ? renderTaskSplitView()
      : (renderSetupLeftForm() + renderSetupRightCanvas());
    root.innerHTML = `<div class="i2v-shell">${renderPageHead()}<div class="i2v-split${isTask ? ' is-task-view' : ''}">${bodyHtml}</div></div>`;
  }

  window.UGCStudio = {
    init,
    openTask,
    startNewTask,
    makeAnotherFromTask,
    uploadProductFiles,
    makePrimaryImage,
    removeImage,
    openLibPicker,
    setLibTab: (t) => { UGC.libTab = t; renderLibPicker(); },
    toggleLibAsset,
    applySku,
    aiWritePoints,
    sanitizeDetail,
    submitCreateTask,
    approvePausedTask,
    remixPersonasForActive,
    cancelActiveTask,
    retryActiveTask,
    openHistoryDrawer,
    setHistoryScope,
    stopPolling,
    toggleMore: () => { UGC.moreOpen = !UGC.moreOpen; render(); },
    setField: (k, v) => { UGC[k] = v; render(); },
    setText: (k, v) => { UGC[k] = v; },
    pickFormat: (id) => {
      UGC.formatId = id;
      render();
    },
    onDurationChange: (dur) => {
      UGC.duration = dur;
      if (dur > 15 && UGC.costTier === 'volume_s20') UGC.costTier = 'pro_s25';
      render();
    },
    setReviewDraft: (no, k, v) => {
      if (!UGC.reviewDrafts[no]) UGC.reviewDrafts[no] = {};
      UGC.reviewDrafts[no][k] = v;
    },
    onMarketChange: (code) => {
      UGC.targetRegion = code;
      const m = MARKET_OPTIONS.find(x => x.code === code);
      if (m) UGC.language = m.lang;
      render();
    },
    onNameInput: (v) => {
      UGC.productName = v;
      const btn = document.getElementById('ugcMinSubmitBtn');
      if (btn) btn.disabled = !(UGC.images.length >= 1 && UGC.productName.trim().length > 0 && !UGC.submitting);
      const tEl = document.getElementById('ugcLiveTitleEl');
      if (tEl) tEl.textContent = v.trim() || (UGC.images.length ? '你的商品' : '上传任意品类商品图');
    },
    onDetailInput: (v) => {
      UGC.productDetail = v;
      const cEl = document.getElementById('ugcMinDetailLen');
      if (cEl) cEl.textContent = String(v.length);
      const warnSlot = document.getElementById('ugcCompWarnSlot');
      if (warnSlot) {
        const hits = findComplianceHits(v);
        warnSlot.innerHTML = hits.length
          ? `<div class="ds-quiet-note err" style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:2px;"><span>检测到广告敏感词：${hits.map(h => esc(h.blocked_term)).join('、')}</span><button type="button" class="ds-white-btn" onclick="UGCStudio.sanitizeDetail()">一键去敏</button></div>`
          : '';
      }
    },
  };
})();
