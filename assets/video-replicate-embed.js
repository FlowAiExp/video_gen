/* FlowAI Universal Video Replication Studio — 42:58 Soft Dual-Panel + Full-Bleed Showcase (商业视频 · 视频复刻)
 * Category-agnostic commercial video replication powered by `video_replicate` pipeline:
 * - Setup View (42:58): Pure-white 4-tier form card (Ref Video / Universal Blueprint + Product Photos + Specs) + full-bleed showcase
 * - Task View (28:72): 4-stage live progress, inline minimalist Script Review & Approval sheet (when paused), HD playback + Hook Remix + AI Diagnosis Redo
 */
(function () {
  if (window.VideoReplicateStudio) return;

  const RATIO_OPTIONS = [
    { id: '9:16', label: 'TikTok · 9:16', short: 'TikTok 9:16' },
    { id: '16:9', label: '亚马逊 · 16:9', short: '亚马逊 16:9' },
    { id: '1:1', label: '信息流 · 1:1', short: '信息流 1:1' },
  ];

  const MARKET_OPTIONS = [
    { code: 'US', label: '美国（英文）', short: '美国', lang: '英文' },
    { code: 'UK', label: '英国（英文）', short: '英国', lang: '英文' },
    { code: 'EU', label: '欧洲（英文）', short: '欧洲', lang: '英文' },
    { code: 'CN', label: '中国（中文）', short: '中国', lang: '中文' },
    { code: 'JP', label: '日本（日文）', short: '日本', lang: '日文' },
    { code: 'KR', label: '韩国（韩文）', short: '韩国', lang: '韩文' },
    { code: 'SEA', label: '东南亚（英文）', short: '东南亚', lang: '英文' },
    { code: 'ME', label: '中东（英文）', short: '中东', lang: '英文' },
    { code: 'AU', label: '澳洲（英文）', short: '澳洲', lang: '英文' },
  ];

  const DEFAULT_BLUEPRINTS = [
    { id: 'bp_gen_pain_proof', name: '痛点反差实测', tag: '全品类通杀', hook_formula: '0–3s 强痛点反差抓停 → 直观实测验证 → 核心材质/结构特写 → 场景收尾促单', default_duration: 15 },
    { id: 'bp_gen_unbox_closeup', name: '开箱质感特写', tag: '食品 / 美妆 / 礼盒', hook_formula: '0–3s 高颜值开箱/拆封高光 → 质地与细节微距 → 真实使用享受 → 礼遇促单', default_duration: 15 },
    { id: 'bp_gen_before_after', name: '效果前后对比', tag: '个护 / 3C / 日用', hook_formula: '0–3s 直观效果对比反差 → 关键原理与细节 → 真实体验反馈 → 立即下单', default_duration: 15 },
    { id: 'bp_gen_lifestyle_ugc', name: '真实生活种草', tag: 'UGC 原生感', hook_formula: '0–3s 随手生活化开场 → 自然上手互动体验 → 核心卖点沉浸展示 → 温和种草', default_duration: 15 },
  ];

  const PLAY_SVG = '<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><polygon points="6 4 20 12 6 20 6 4"/></svg>';

  const REP = {
    inited: false,
    view: 'setup',            // 'setup' | 'task'
    tasks: [],                // video_replicate tasks
    activeTaskId: null,
    activeTask: null,
    pollTimer: null,
    pasteBound: false,
    submitting: false,
    uploadingVideo: false,
    aiWriting: false,
    approving: false,
    remixing: false,
    // Form state (4-tier hierarchy)
    sourceTab: 'video',       // 'video' | 'blueprint'
    refVideo: null,           // { asset_id, url, poster_url, name, duration_ms, width, height }
    blueprintId: 'bp_gen_pain_proof',
    productId: null,
    images: [],               // [{ asset_id, url, name }] max 6
    productName: '',
    productDetail: '',
    ratio: '9:16',
    duration: 15,
    targetRegion: 'US',
    language: '英文',
    // Tier 4 collapsed settings
    humanPresence: 'auto_match_ref',   // auto_match_ref | local_talent | hands_only | none
    sceneStrategy: 'follow_ref_vibe',  // follow_ref_vibe | regional_localize | studio_clean
    reviewMode: 'smart',               // smart | always | never
    generationMode: 'script_direct',   // script_direct | per_shot
    packStyle: 'full',                 // full | sub_only | clean
    creativeReq: '',
    moreOpen: false,
    // Inline script review edits (keyed by shot_no)
    reviewDrafts: {},
    // History & Library Pickers
    historyScope: 'all',
    libTab: 'assets',         // 'assets' | 'skus'
    libAssets: [],
    libProducts: [],
    refLibVideos: [],
  };

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function notify(msg) {
    if (typeof window.toast === 'function') window.toast(msg);
  }

  function fmtDurBadge(sec) {
    const n = Math.max(1, Math.round(Number(sec) || 15));
    return `00:${String(n).padStart(2, '0')}`;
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

  function getBlueprints() {
    const cfg = (typeof window.__flowaiGetLiveCfg === 'function' ? window.__flowaiGetLiveCfg() : null) || {};
    const list = cfg.generic_blueprints;
    return Array.isArray(list) && list.length ? list : DEFAULT_BLUEPRINTS;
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

    const rawDurs = Array.isArray(specs.durations) && specs.durations.length ? specs.durations.filter(isEnabled) : [];
    const durations = rawDurs
      .map(d => Number(typeof d === 'object' ? (d.val ?? d.value ?? d.id) : d))
      .filter(n => Number.isFinite(n) && n >= 10 && n <= 15);

    const rawLangs = Array.isArray(specs.languages) && specs.languages.length ? specs.languages.filter(isEnabled) : [];
    const fallbackLangs = [
      { id: '英文', label: '英文' },
      { id: '中文', label: '中文' },
      { id: '日文', label: '日文' },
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
      durations: durations.length ? durations : [10, 15],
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
    if (document.getElementById('repHistoryDrawer')) return;
    const host = document.createElement('div');
    host.innerHTML = `
      <!-- Generic Replicate History Slide-Over Drawer -->
      <div class="ds-drawer-mask" id="repHistoryDrawer" onclick="if(event.target===this)this.classList.remove('open')">
        <div class="ds-drawer-panel">
          <div style="display:flex;align-items:center;justify-content:space-between;padding:16px 20px;border-bottom:1px solid #eceef2;">
            <b style="font-size:15px;">历史视频复刻</b>
            <button type="button" class="ds-ghost-btn" onclick="document.getElementById('repHistoryDrawer').classList.remove('open')">关闭</button>
          </div>
          <div id="repHistoryDrawerBody" style="flex:1;overflow-y:auto;padding:14px 16px;"></div>
        </div>
      </div>

      <!-- Product Image / SKU Library Picker -->
      <div class="modal-mask" id="repLibPickerModal" onclick="if(event.target===this)this.classList.remove('open')">
        <div class="modal-box" style="max-width:680px;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
            <b style="font-size:15px;">从素材 / SKU 库选择商品图</b>
            <button type="button" class="ds-ghost-btn" onclick="document.getElementById('repLibPickerModal').classList.remove('open')">关闭</button>
          </div>
          <div class="ds-seg-quiet" style="margin-bottom:12px;">
            <button type="button" id="repLibTabAssets" class="active" onclick="VideoReplicateStudio.setLibTab('assets')">图片素材</button>
            <button type="button" id="repLibTabSkus" onclick="VideoReplicateStudio.setLibTab('skus')">商品 SKU（一键带入）</button>
          </div>
          <div id="repLibPickerBody" style="max-height:420px;overflow-y:auto;"></div>
        </div>
      </div>

      <!-- Reference Video Library Picker -->
      <div class="modal-mask" id="repRefVideoPickerModal" onclick="if(event.target===this)this.classList.remove('open')">
        <div class="modal-box" style="max-width:680px;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
            <b style="font-size:15px;">从视频素材库选择参考爆款</b>
            <button type="button" class="ds-ghost-btn" onclick="document.getElementById('repRefVideoPickerModal').classList.remove('open')">关闭</button>
          </div>
          <div id="repRefVideoPickerBody" style="max-height:440px;overflow-y:auto;"></div>
        </div>
      </div>
    `;
    document.body.appendChild(host);
  }

  function bindGlobalPasteOnce() {
    if (REP.pasteBound) return;
    REP.pasteBound = true;
    document.addEventListener('paste', (e) => {
      const pageEl = document.getElementById('page-replicate');
      if (!pageEl || !pageEl.classList.contains('active') || REP.view !== 'setup') return;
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
    if (!wl.ratios.some(r => r.id === REP.ratio)) REP.ratio = wl.ratios[0].id;
    if (!wl.durations.includes(REP.duration)) REP.duration = wl.durations.includes(15) ? 15 : wl.durations[0];
    if (!wl.langs.some(l => l.id === REP.language)) REP.language = wl.langs[0].id;

    REP.inited = true;
    if (opts && opts.taskId) {
      await loadTaskHistory();
      await openTask(opts.taskId);
      return;
    }
    if (opts && opts.forceSetup) {
      stopPolling();
      REP.view = 'setup';
      REP.activeTaskId = null;
      REP.activeTask = null;
    }
    render();
    await loadTaskHistory();
    render();
  }

  async function loadTaskHistory() {
    try {
      const res = await api('/api/v1/tasks?limit=100');
      REP.tasks = (res.items || []).filter(t => t.pipeline_type === 'video_replicate');
    } catch (_) { /* ignore */ }
  }

  function startNewTask() {
    stopPolling();
    REP.view = 'setup';
    REP.activeTaskId = null;
    REP.activeTask = null;
    REP.reviewDrafts = {};
    document.getElementById('repHistoryDrawer')?.classList.remove('open');
    render();
  }

  function makeAnotherFromTask() {
    const t = REP.activeTask;
    stopPolling();
    if (t) {
      const snap = t.input_snapshot || {};
      const p = snap.params || {};
      REP.productName = t.product_name || snap.product_name || t.name.replace(/_视频复刻.*$/, '') || REP.productName;
      if (snap.product_detail) REP.productDetail = snap.product_detail;
      if (p.ratio) REP.ratio = p.ratio;
      if (p.duration) REP.duration = Number(p.duration) || REP.duration;
      if (p.language) REP.language = p.language;
      if (snap.target_region) REP.targetRegion = snap.target_region;
      if (snap.blueprint_id) REP.blueprintId = snap.blueprint_id;
      if (snap.scene_strategy) REP.sceneStrategy = snap.scene_strategy;
      if (snap.human_presence) REP.humanPresence = snap.human_presence;
      if (snap.review_mode) REP.reviewMode = snap.review_mode;
      if (!REP.images.length && Array.isArray(snap.image_asset_ids) && snap.image_asset_ids.length) {
        REP.images = snap.image_asset_ids.slice(0, 6).map(aid => ({
          asset_id: aid,
          url: `/api/v1/assets/${encodeURIComponent(aid)}/content`,
          name: '',
        }));
      }
      if (snap.reference_video_asset_id && !REP.refVideo) {
        REP.sourceTab = 'video';
        REP.refVideo = {
          asset_id: snap.reference_video_asset_id,
          url: `/api/v1/assets/${encodeURIComponent(snap.reference_video_asset_id)}/content`,
          poster_url: '',
          name: '上次参考视频',
          duration_ms: (Number(p.duration) || 15) * 1000,
        };
      }
    }
    REP.view = 'setup';
    REP.activeTaskId = null;
    REP.activeTask = null;
    REP.reviewDrafts = {};
    render();
  }

  function setRefVideoFromExternal(asset) {
    if (!asset) return;
    const aid = asset.asset_id || asset.id;
    if (!aid) return;
    REP.sourceTab = 'video';
    REP.refVideo = {
      asset_id: aid,
      url: asset.url || `/api/v1/assets/${encodeURIComponent(aid)}/content`,
      poster_url: asset.poster_url || '',
      name: asset.title || asset.name || asset.filename || '参考爆款视频',
      duration_ms: Number(asset.duration_ms || 0),
      width: Number(asset.width || 0),
      height: Number(asset.height || 0),
    };
    autoSyncFromRefVideo(REP.refVideo);
    REP.view = 'setup';
    if (REP.inited) render();
  }

  function autoSyncFromRefVideo(rv) {
    if (!rv) return;
    const wl = getSpecWhitelist();
    if (rv.width && rv.height) {
      const r = rv.width / rv.height;
      const inferred = r > 1.15 ? '16:9' : (r < 0.85 ? '9:16' : '1:1');
      if (wl.ratios.some(x => x.id === inferred)) REP.ratio = inferred;
    }
    if (rv.duration_ms && rv.duration_ms > 0) {
      const sec = rv.duration_ms / 1000;
      const best = sec <= 12 ? 10 : 15;
      if (wl.durations.includes(best)) REP.duration = best;
    }
  }

  // ==================== UPLOADS & LIBRARY PICKERS ====================
  async function uploadRefVideo(fileList) {
    const file = Array.from(fileList || []).find(f => f && (f.type.startsWith('video/') || /\.(mp4|mov|webm|m4v)$/i.test(f.name || '')));
    if (!file) { notify('请选择 MP4 / MOV / WebM 视频文件'); return; }
    if (file.size > 150 * 1024 * 1024) { notify('参考视频建议不超过 150MB'); return; }
    REP.uploadingVideo = true;
    render();
    try {
      const fd = new FormData();
      fd.append('file', file);
      fd.append('category', 'reference_video');
      const up = await api('/api/v1/uploads', { method: 'POST', body: fd });
      const aid = up.asset_id || up.id;
      REP.sourceTab = 'video';
      REP.refVideo = {
        asset_id: aid,
        url: up.url || `/api/v1/assets/${encodeURIComponent(aid)}/content`,
        poster_url: up.poster_url || '',
        name: up.title || up.filename || file.name,
        duration_ms: Number(up.duration_ms || 0),
        width: Number(up.width || 0),
        height: Number(up.height || 0),
      };
      autoSyncFromRefVideo(REP.refVideo);
      notify('参考爆款视频已上传，已自动匹配画幅与时长');
    } catch (e) {
      notify('视频上传失败：' + e.message);
    } finally {
      REP.uploadingVideo = false;
      render();
    }
  }

  async function uploadProductFiles(fileList) {
    const files = Array.from(fileList || []).filter(f => f && f.type && f.type.startsWith('image/'));
    if (!files.length) return;
    const room = 6 - REP.images.length;
    if (room <= 0) { notify('最多上传 6 张商品参考图'); return; }
    for (const f of files.slice(0, room)) {
      try {
        const fd = new FormData();
        fd.append('file', f);
        fd.append('category', 'product');
        const up = await api('/api/v1/uploads', { method: 'POST', body: fd });
        const aid = up.asset_id || up.id;
        if (aid && !REP.images.some(x => x.asset_id === aid)) {
          REP.images.push({ asset_id: aid, url: up.url || `/api/v1/assets/${encodeURIComponent(aid)}/content`, name: up.title || f.name });
        }
      } catch (e) {
        notify('图片上传失败：' + e.message);
      }
    }
    render();
  }

  function makePrimaryImage(idx) {
    if (idx <= 0 || idx >= REP.images.length) return;
    const [picked] = REP.images.splice(idx, 1);
    REP.images.unshift(picked);
    render();
  }

  function removeImage(idx) {
    REP.images.splice(idx, 1);
    render();
  }

  function clearRefVideo() {
    REP.refVideo = null;
    render();
  }

  async function openRefVideoPicker() {
    ensureOverlaysMounted();
    document.getElementById('repRefVideoPickerModal').classList.add('open');
    const body = document.getElementById('repRefVideoPickerBody');
    body.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text-muted);font-size:12.5px;">正在加载视频素材…</div>';
    try {
      const res = await api('/api/v1/assets?kind=video&limit=60');
      REP.refLibVideos = (res.items || []).slice().sort((a, b) => Number(Boolean(b.is_viral)) - Number(Boolean(a.is_viral)));
      if (!REP.refLibVideos.length) {
        body.innerHTML = '<div style="padding:36px;text-align:center;color:var(--text-muted);font-size:12.5px;">素材库暂无视频素材，可直接拖拽本地 MP4/MOV 上传</div>';
        return;
      }
      body.innerHTML = `<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:10px;">
        ${REP.refLibVideos.map(v => {
          const sel = REP.refVideo && REP.refVideo.asset_id === v.id;
          const durStr = v.duration_ms ? `${Math.round(v.duration_ms / 1000)}秒` : '';
          return `<button type="button" onclick="VideoReplicateStudio.pickRefLibVideo('${v.id}')" style="border:1.5px solid ${sel ? '#0b2245' : (v.is_viral ? '#f59e0b' : '#e5e7eb')};border-radius:10px;overflow:hidden;background:#fff;padding:0;cursor:pointer;text-align:left;position:relative;">
            <div style="height:108px;background:#0f172a;position:relative;overflow:hidden;">
              ${v.poster_url ? `<img loading="lazy" src="${esc(v.poster_url)}" style="width:100%;height:100%;object-fit:cover;display:block;" />` : `<video muted preload="metadata" src="${esc(v.url)}#t=0.2" style="width:100%;height:100%;object-fit:cover;display:block;"></video>`}
              ${v.is_viral ? '<span style="position:absolute;left:6px;top:6px;background:rgba(217,119,6,0.94);color:#fff;font-size:10px;font-weight:700;padding:1.5px 6px;border-radius:4px;">爆款</span>' : ''}
              ${durStr ? `<span style="position:absolute;right:6px;bottom:6px;background:rgba(15,23,42,0.7);color:#fff;font-size:10.5px;padding:1.5px 6px;border-radius:4px;">${durStr}</span>` : ''}
            </div>
            <div style="padding:7px 9px;font-size:11.8px;font-weight:600;color:#1e293b;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(v.title || v.filename)}</div>
          </button>`;
        }).join('')}
      </div>`;
    } catch (e) {
      body.innerHTML = `<div style="padding:24px;color:var(--rose);font-size:12.5px;">加载失败：${esc(e.message)}</div>`;
    }
  }

  function pickRefLibVideo(vidId) {
    const v = REP.refLibVideos.find(x => x.id === vidId);
    if (!v) return;
    setRefVideoFromExternal(v);
    document.getElementById('repRefVideoPickerModal')?.classList.remove('open');
    notify(`已选用参考视频「${v.title || v.filename}」`);
  }

  async function openLibPicker() {
    ensureOverlaysMounted();
    document.getElementById('repLibPickerModal').classList.add('open');
    const body = document.getElementById('repLibPickerBody');
    body.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text-muted);font-size:12.5px;">正在加载素材与 SKU…</div>';
    try {
      const [aRes, pRes] = await Promise.all([api('/api/v1/assets?kind=image&limit=80'), api('/api/v1/products')]);
      REP.libAssets = aRes.items || [];
      REP.libProducts = pRes.items || [];
      renderLibPicker();
    } catch (e) {
      body.innerHTML = `<div style="padding:24px;color:var(--rose);font-size:12.5px;">加载失败：${esc(e.message)}</div>`;
    }
  }

  function renderLibPicker() {
    const body = document.getElementById('repLibPickerBody');
    if (!body) return;
    document.getElementById('repLibTabAssets')?.classList.toggle('active', REP.libTab === 'assets');
    document.getElementById('repLibTabSkus')?.classList.toggle('active', REP.libTab === 'skus');
    if (REP.libTab === 'assets') {
      if (!REP.libAssets.length) {
        body.innerHTML = '<div style="padding:36px;text-align:center;color:var(--text-muted);font-size:12.5px;">资产库暂无图片素材，可直接拖拽本地图片上传</div>';
        return;
      }
      body.innerHTML = `<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(108px,1fr));gap:10px;">
        ${REP.libAssets.map(a => {
          const sel = REP.images.some(x => x.asset_id === a.id);
          return `<button type="button" onclick="VideoReplicateStudio.toggleLibAsset('${a.id}')" style="border:1.5px solid ${sel ? '#0b2245' : '#e5e7eb'};border-radius:10px;overflow:hidden;background:#fff;padding:0;cursor:pointer;position:relative;text-align:left;">
            <img loading="lazy" src="${a.url}" style="width:100%;height:88px;object-fit:cover;display:block;" />
            <div style="padding:5px 7px;font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:#334155;">${esc(a.title || a.filename)}</div>
            ${sel ? '<span style="position:absolute;top:5px;right:5px;width:18px;height:18px;border-radius:50%;background:#0b2245;color:#fff;font-size:11px;display:grid;place-items:center;">✓</span>' : ''}
          </button>`;
        }).join('')}
      </div>`;
    } else {
      if (!REP.libProducts.length) {
        body.innerHTML = '<div style="padding:36px;text-align:center;color:var(--text-muted);font-size:12.5px;">暂无商品 SKU</div>';
        return;
      }
      body.innerHTML = `<div style="display:flex;flex-direction:column;gap:8px;">
        ${REP.libProducts.map(p => {
          const thumb = (p.images && p.images[0] && p.images[0].url) || '';
          return `<div style="display:flex;align-items:center;gap:12px;padding:10px 12px;border:1px solid #eceef2;border-radius:10px;background:#fafbfd;">
            ${thumb ? `<img loading="lazy" src="${thumb}" style="width:52px;height:52px;border-radius:8px;object-fit:cover;flex-shrink:0;" />` : '<div style="width:52px;height:52px;border-radius:8px;background:#eef1f5;display:grid;place-items:center;font-size:11px;color:#94a3b8;flex-shrink:0;">无图</div>'}
            <div style="flex:1;min-width:0;">
              <div style="font-size:13px;font-weight:700;color:#0f172a;">${esc(p.name)}</div>
              <div style="font-size:11.5px;color:#64748b;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc((p.detail || '').slice(0, 80))}</div>
            </div>
            <button type="button" class="ds-dark-btn sm" onclick="VideoReplicateStudio.applySku('${p.id}')">带入</button>
          </div>`;
        }).join('')}
      </div>`;
    }
  }

  function toggleLibAsset(aid) {
    const idx = REP.images.findIndex(x => x.asset_id === aid);
    if (idx >= 0) {
      REP.images.splice(idx, 1);
    } else {
      if (REP.images.length >= 6) { notify('最多选择 6 张商品图'); return; }
      const a = REP.libAssets.find(x => x.id === aid);
      if (a) REP.images.push({ asset_id: a.id, url: a.url, name: a.title || a.filename });
    }
    renderLibPicker();
    render();
  }

  function applySku(pid) {
    const p = REP.libProducts.find(x => x.id === pid);
    if (!p) return;
    REP.productId = p.id;
    REP.productName = p.name || REP.productName;
    if (p.detail) REP.productDetail = p.detail;
    const imgs = (p.images || []).slice(0, 6).map(im => ({ asset_id: im.asset_id || im.id, url: im.url, name: im.title || '' }));
    if (imgs.length) REP.images = imgs;
    document.getElementById('repLibPickerModal')?.classList.remove('open');
    notify(`已带入 SKU「${p.name}」`);
    render();
  }

  // ==================== AI HELP WRITE & COMPLIANCE ====================
  async function aiWritePoints() {
    if (REP.aiWriting) return;
    if (!REP.images.length && !REP.productName.trim()) {
      notify('请先上传商品图或填写产品名称，再使用 AI 帮写');
      return;
    }
    REP.aiWriting = true;
    render();
    try {
      const res = await api('/api/v1/design/ai-write-points', {
        method: 'POST',
        body: JSON.stringify({
          design_mode: 'product_set',
          image_asset_ids: REP.images.map(x => x.asset_id),
          product_name: REP.productName,
          site: REP.targetRegion || 'US',
          language: REP.language,
        }),
      });
      if (res.text) {
        REP.productDetail = res.text;
        notify('AI 已根据商品图提炼核心卖点，可直接微调');
      }
    } catch (e) {
      notify('AI 帮写失败：' + e.message);
    } finally {
      REP.aiWriting = false;
      render();
    }
  }

  function sanitizeDetail() {
    const hits = findComplianceHits(REP.productDetail);
    let txt = REP.productDetail;
    for (const h of hits) {
      if (!h.blocked_term) continue;
      const re = new RegExp(String(h.blocked_term).replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi');
      txt = txt.replace(re, h.safe_alternative || '');
    }
    REP.productDetail = txt.trim();
    notify('已替换为合规表达');
    render();
  }

  // ==================== SUBMIT, POLLING, SCRIPT REVIEW, HOOK REMIX ====================
  async function submitCreateTask() {
    if (REP.submitting) return;
    if (REP.sourceTab === 'video' && !REP.refVideo) { notify('请先上传 1 段参考爆款视频，或切换至「选爆款模板」'); return; }
    if (!REP.images.length) { notify('请先上传至少 1 张你的商品图'); return; }
    if (!REP.productName.trim()) { notify('请填写产品名称'); return; }

    REP.submitting = true;
    render();
    try {
      const showHook = REP.packStyle === 'full';
      const showSub = REP.packStyle !== 'clean';
      const showCta = REP.packStyle === 'full';
      const payload = {
        mode: 'replicate',
        name: `${REP.productName.trim().slice(0, 26)}_视频复刻`,
        product_id: REP.productId || null,
        product_name: REP.productName.trim(),
        product_detail: REP.productDetail.trim(),
        creative_requirements: REP.creativeReq.trim(),
        engine_tier: 'sofa_rep_pro',
        image_asset_ids: REP.images.map(x => x.asset_id),
        reference_video_asset_id: REP.sourceTab === 'video' && REP.refVideo ? REP.refVideo.asset_id : null,
        blueprint_id: REP.sourceTab === 'blueprint' ? REP.blueprintId : '',
        target_region: REP.targetRegion || 'US',
        human_presence: REP.humanPresence || 'auto_match_ref',
        scene_strategy: REP.sceneStrategy || 'follow_ref_vibe',
        generation_mode: REP.generationMode || 'script_direct',
        review_mode: REP.reviewMode || 'smart',
        pause_before_render: REP.reviewMode === 'always',
        show_hook_text: showHook,
        show_subtitles: showSub,
        show_cta_card: showCta,
        params: {
          duration: Number(REP.duration) || 15,
          resolution: '720p',
          ratio: REP.ratio || '9:16',
          language: REP.language || '英文',
        },
      };
      const created = await api('/api/v1/tasks', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      REP.activeTaskId = created.id;
      REP.activeTask = created;
      REP.reviewDrafts = {};
      REP.view = 'task';
      notify('已提交视频复刻任务，AI 正在拉片拆解与构思分镜');
      if (typeof window.refreshTasksAndVideos === 'function') window.refreshTasksAndVideos();
      await loadTaskHistory();
      render();
      startPolling();
    } catch (e) {
      notify('提交失败：' + e.message);
    } finally {
      REP.submitting = false;
      render();
    }
  }

  async function openTask(taskId) {
    document.getElementById('repHistoryDrawer')?.classList.remove('open');
    REP.activeTaskId = taskId;
    REP.view = 'task';
    REP.reviewDrafts = {};
    try {
      const full = await api(`/api/v1/tasks/${encodeURIComponent(taskId)}`);
      REP.activeTask = full;
      seedReviewDrafts(full);
      render();
      if (full.status === 'queued' || full.status === 'running') {
        startPolling();
      } else {
        stopPolling();
      }
    } catch (e) {
      notify('加载复刻任务失败：' + e.message);
    }
  }

  function seedReviewDrafts(task) {
    const s2 = (task?.steps || []).find(s => s.step_key === 'rep_step2_script');
    const shots = (s2 && s2.output_contract && s2.output_contract.shots) || [];
    const drafts = {};
    for (const sh of shots) {
      const no = Number(sh.shot_no || 0);
      if (!no) continue;
      drafts[no] = {
        voiceover_line: String(sh.voiceover_line || ''),
        on_screen_hook_text: String(sh.on_screen_hook_text || ''),
        video_motion_prompt: String(sh.video_motion_prompt || ''),
      };
    }
    REP.reviewDrafts = drafts;
  }

  function stopPolling() {
    if (REP.pollTimer) {
      clearTimeout(REP.pollTimer);
      REP.pollTimer = null;
    }
  }

  function startPolling() {
    stopPolling();
    if (!REP.activeTaskId || REP.view !== 'task') return;
    REP.pollTimer = setTimeout(async () => {
      const pageEl = document.getElementById('page-replicate');
      if (document.hidden || !pageEl || !pageEl.classList.contains('active')) {
        startPolling();
        return;
      }
      try {
        const fresh = await api(`/api/v1/tasks/${encodeURIComponent(REP.activeTaskId)}`);
        const wasPaused = REP.activeTask && REP.activeTask.status === 'paused';
        REP.activeTask = fresh;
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
    if (!REP.activeTaskId || REP.approving) return;
    REP.approving = true;
    render();
    try {
      const shots = Object.keys(REP.reviewDrafts).map(k => ({
        shot_no: Number(k),
        voiceover_line: REP.reviewDrafts[k].voiceover_line,
        on_screen_hook_text: REP.reviewDrafts[k].on_screen_hook_text,
        video_motion_prompt: REP.reviewDrafts[k].video_motion_prompt,
      }));
      const updated = await api(`/api/v1/tasks/${encodeURIComponent(REP.activeTaskId)}/approve-keyframes`, {
        method: 'POST',
        body: JSON.stringify({ shots }),
      });
      REP.activeTask = updated;
      notify('已确认分镜剧本，正在下发 AI 视频生成');
      if (typeof window.refreshTasksAndVideos === 'function') window.refreshTasksAndVideos();
      render();
      startPolling();
    } catch (e) {
      notify('确认失败：' + e.message);
    } finally {
      REP.approving = false;
      render();
    }
  }

  async function remixHooksForActive() {
    if (!REP.activeTaskId || REP.remixing) return;
    REP.remixing = true;
    render();
    try {
      const res = await api(`/api/v1/tasks/${encodeURIComponent(REP.activeTaskId)}/remix-hooks`, {
        method: 'POST',
        body: JSON.stringify({ count: 3 }),
      });
      notify(`已生成 ${res.count || 3} 条不同前 3 秒开头裂变任务，可在「历史复刻」或「生成任务队列」查看`);
      await loadTaskHistory();
      if (typeof window.refreshTasksAndVideos === 'function') window.refreshTasksAndVideos();
    } catch (e) {
      notify('开头裂变失败：' + e.message);
    } finally {
      REP.remixing = false;
      render();
    }
  }

  async function cancelActiveTask() {
    if (!REP.activeTaskId) return;
    if (!confirm('确认取消当前复刻任务？未执行步骤会立即止损。')) return;
    try {
      const updated = await api(`/api/v1/tasks/${encodeURIComponent(REP.activeTaskId)}/cancel`, { method: 'POST' });
      REP.activeTask = updated;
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
    if (!REP.activeTaskId) return;
    try {
      await api(`/api/v1/tasks/${encodeURIComponent(REP.activeTaskId)}/retry`, { method: 'POST' });
      notify('已从断点重新提交，上游拉片与脚本自动复用');
      await openTask(REP.activeTaskId);
    } catch (e) {
      notify('重试失败：' + e.message);
    }
  }

  // ==================== HISTORY DRAWER ====================
  function setHistoryScope(scope) {
    REP.historyScope = scope === 'mine' ? 'mine' : 'all';
    openHistoryDrawer();
  }

  async function openHistoryDrawer() {
    ensureOverlaysMounted();
    await loadTaskHistory();
    const drawer = document.getElementById('repHistoryDrawer');
    const body = document.getElementById('repHistoryDrawerBody');
    if (!drawer || !body) return;
    const me = window.__flowaiMe || null;
    const isPersonal = Boolean(me && me.org_type === 'personal');
    const scope = isPersonal ? 'all' : REP.historyScope;
    const list = REP.tasks.filter(t => {
      if (scope === 'mine' && me && t.created_by && t.created_by !== me.id) return false;
      return true;
    });
    const stZh = { queued: '排队中', running: '复刻中', paused: '待审剧本', completed: '已完成', failed: '未完成', cancelled: '已取消' };
    const scopeBar = !isPersonal ? `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
        <span style="font-size:12px;color:var(--text-muted);">共 ${list.length} 条记录</span>
        <div class="scope-seg">
          <button type="button" class="scope-seg-btn ${scope === 'all' ? 'active' : ''}" onclick="VideoReplicateStudio.setHistoryScope('all')">全部</button>
          <button type="button" class="scope-seg-btn ${scope === 'mine' ? 'active' : ''}" onclick="VideoReplicateStudio.setHistoryScope('mine')">只看我的</button>
        </div>
      </div>` : '';
    if (!list.length) {
      body.innerHTML = `${scopeBar}<div style="padding:48px 16px;text-align:center;color:var(--text-muted);font-size:13px;">暂无视频复刻记录</div>`;
    } else {
      body.innerHTML = `${scopeBar}<div style="display:flex;flex-direction:column;gap:8px;">${list.map(t => {
        const thumb = (t.video && t.video.poster_url) || t.cover_url || '';
        return `
        <button type="button" class="ds-hist-row ${REP.activeTaskId === t.id ? 'active' : ''}" onclick="VideoReplicateStudio.openTask('${t.id}')">
          <div class="ds-hist-thumb">${thumb ? `<img loading="lazy" src="${esc(thumb)}" />` : '<span>复</span>'}</div>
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

  // ==================== RENDERERS (42:58 SOFT DUAL-PANEL + FULL-BLEED SHOWCASE) ====================
  function renderPageHead() {
    const hasTask = REP.view === 'task' && REP.activeTask;
    return `
      <div class="i2v-page-head">
        <div>
          <div class="i2v-page-title">视频复刻</div>
          <div class="i2v-page-sub">上传爆款参考视频（或选通用模板）+ 你的商品图，全品类一键复刻同款分镜节奏与高转化成片</div>
        </div>
        <div style="display:flex;align-items:center;gap:8px;">
          <button type="button" class="ds-white-btn" style="height:34px;padding:0 13px;" onclick="VideoReplicateStudio.openHistoryDrawer()">历史复刻${REP.tasks.length ? ` (${REP.tasks.length})` : ''}</button>
          ${hasTask ? `<button type="button" class="ds-dark-btn sm" style="height:34px;padding:0 14px;" onclick="VideoReplicateStudio.startNewTask()">+ 新建复刻</button>` : ''}
        </div>
      </div>`;
  }

  function renderSetupLeftForm() {
    const wl = getSpecWhitelist();
    const bps = getBlueprints();
    const hits = findComplianceHits(REP.productDetail);
    const hasSource = REP.sourceTab === 'blueprint' || Boolean(REP.refVideo);
    const canSubmit = hasSource && REP.images.length >= 1 && REP.productName.trim().length > 0 && !REP.submitting && !REP.uploadingVideo;

    const hpLabels = { auto_match_ref: '自动跟随原片人物', local_talent: '真人出镜', hands_only: '纯手部实操', none: '纯商品空镜' };
    const revLabels = { smart: '智能免审直出', always: '每次先审剧本', never: '全程直出' };
    const moreSum = [
      hpLabels[REP.humanPresence] || '自动跟随原片人物',
      revLabels[REP.reviewMode] || '智能免审直出',
      REP.language,
    ].join(' · ');

    const refSourceBody = REP.sourceTab === 'video'
      ? (REP.refVideo
        ? `
          <div class="rep-ref-picked">
            <div class="rep-ref-thumb">
              ${REP.refVideo.poster_url
                ? `<img src="${esc(REP.refVideo.poster_url)}" alt="" />`
                : `<video muted preload="metadata" src="${esc(REP.refVideo.url)}#t=0.2"></video>`}
            </div>
            <div style="flex:1;min-width:0;">
              <div style="font-size:12.8px;font-weight:600;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(REP.refVideo.name)}</div>
              <div style="font-size:11.5px;color:#64748b;margin-top:3px;">
                ${REP.refVideo.duration_ms ? `${Math.round(REP.refVideo.duration_ms / 1000)} 秒` : '已就绪'}${REP.refVideo.width && REP.refVideo.height ? ` · ${REP.refVideo.width}×${REP.refVideo.height}` : ''}
              </div>
            </div>
            <div style="display:flex;gap:8px;flex-shrink:0;">
              <label class="ds-text-action" style="cursor:pointer;">更换<input type="file" accept="video/mp4,video/quicktime,video/webm" style="display:none;" onchange="VideoReplicateStudio.uploadRefVideo(this.files);this.value=''" /></label>
              <button type="button" class="ds-text-action" onclick="VideoReplicateStudio.clearRefVideo()">移除</button>
            </div>
          </div>`
        : `
          <label class="rep-video-drop"
                 ondragover="event.preventDefault();this.classList.add('dragover')"
                 ondragleave="this.classList.remove('dragover')"
                 ondrop="event.preventDefault();this.classList.remove('dragover');VideoReplicateStudio.uploadRefVideo(event.dataTransfer.files)">
            <input type="file" accept="video/mp4,video/quicktime,video/webm" style="display:none;" onchange="VideoReplicateStudio.uploadRefVideo(this.files);this.value=''" />
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" style="color:#64748b;flex-shrink:0;"><rect x="2" y="4" width="20" height="16" rx="3"/><polygon points="10 9 15 12 10 15 10 9" fill="currentColor" stroke="none"/></svg>
            <div style="min-width:0;text-align:left;">
              <div style="font-size:12.8px;font-weight:600;color:#1e293b;">${REP.uploadingVideo ? '正在上传并解析参考视频…' : '点击或拖拽上传参考爆款视频'}</div>
              <div style="font-size:11.4px;color:#94a3b8;margin-top:2px;">支持 MP4 / MOV / WebM，建议 10–30 秒，自动拆解镜头节奏与光影氛围</div>
            </div>
          </label>`)
      : `
        <div class="rep-bp-grid">
          ${bps.map(bp => `
            <button type="button" class="rep-bp-item ${REP.blueprintId === bp.id ? 'active' : ''}" onclick="VideoReplicateStudio.setField('blueprintId', '${esc(bp.id)}')">
              <div class="rep-bp-name">${esc(bp.name)}</div>
              <div class="rep-bp-tag">${esc(bp.tag || '通用结构')}</div>
            </button>`).join('')}
        </div>`;

    return `
      <aside class="i2v-left-card">
        <div class="i2v-left-scroll">
          <!-- TIER 1A (REQUIRED): 参考爆款来源 * -->
          <div class="ds-block" style="gap:9px;">
            <div class="ds-block-head">
              <span class="ds-block-lbl">参考爆款 <em class="ds-req">*</em></span>
              ${REP.sourceTab === 'video' ? `<button type="button" class="ds-text-action" onclick="VideoReplicateStudio.openRefVideoPicker()">从视频素材库选</button>` : ''}
            </div>
            <div class="i2v-platform-seg">
              <button type="button" class="i2v-platform-btn ${REP.sourceTab === 'video' ? 'active' : ''}" onclick="VideoReplicateStudio.setField('sourceTab', 'video')">上传参考视频</button>
              <button type="button" class="i2v-platform-btn ${REP.sourceTab === 'blueprint' ? 'active' : ''}" onclick="VideoReplicateStudio.setField('sourceTab', 'blueprint')">选爆款模板</button>
            </div>
            ${refSourceBody}
          </div>

          <!-- TIER 1B (REQUIRED): 你的商品图 * -->
          <div class="ds-block">
            <div class="ds-block-head">
              <span class="ds-block-lbl">商品图 <em class="ds-req">*</em></span>
              <button type="button" class="ds-text-action" onclick="VideoReplicateStudio.openLibPicker()">从素材 / SKU 库选</button>
            </div>
            <div class="ds-photo-row"
                 ondragover="event.preventDefault();this.classList.add('dragover')"
                 ondragleave="this.classList.remove('dragover')"
                 ondrop="event.preventDefault();this.classList.remove('dragover');VideoReplicateStudio.uploadProductFiles(event.dataTransfer.files)">
              ${REP.images.map((im, idx) => `
                <div class="ds-photo-tile">
                  <img src="${im.url}" alt="" />
                  ${idx === 0 ? '<span class="ds-photo-main">主图</span>' : `<button type="button" class="ds-photo-setmain" onclick="VideoReplicateStudio.makePrimaryImage(${idx})">设主图</button>`}
                  <button type="button" class="ds-photo-del" onclick="VideoReplicateStudio.removeImage(${idx})" title="移除">×</button>
                </div>`).join('')}
              ${REP.images.length < 6 ? `
                <label class="ds-photo-add" title="上传商品图（支持拖拽或 Ctrl+V 粘贴）">
                  <input type="file" accept="image/*" multiple style="display:none;" onchange="VideoReplicateStudio.uploadProductFiles(this.files);this.value=''" />
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
                </label>` : ''}
            </div>
            <div class="ds-muted-hint">已选 ${REP.images.length} / 6 张 · 支持任意品类实物图（第一张锁定主色与主体，支持 Ctrl+V 粘贴）</div>
          </div>

          <!-- TIER 1C (REQUIRED): 产品名称 * -->
          <div class="ds-block">
            <label class="ds-block-lbl" for="repMinName">产品名称 <em class="ds-req">*</em></label>
            <input id="repMinName" type="text" class="ds-soft-input" value="${esc(REP.productName)}" placeholder="输入商品简称，如：鲜炖燕窝礼盒 / 降噪蓝牙耳机 / 陶瓷冷雾加湿器" oninput="VideoReplicateStudio.onNameInput(this.value)" />
          </div>

          <!-- TIER 2 (RECOMMENDED OPTIONAL): 商品卖点 & 要求 -->
          <div class="ds-block">
            <div class="ds-block-head">
              <label class="ds-block-lbl" for="repMinDetail">商品卖点 &amp; 要求 <span class="ds-opt-tag">选填</span></label>
              <button type="button" class="ds-white-btn" onclick="VideoReplicateStudio.aiWritePoints()" ${REP.aiWriting ? 'disabled' : ''}>${REP.aiWriting ? '识别中…' : 'AI 帮写'}</button>
            </div>
            <textarea id="repMinDetail" class="ds-soft-input ds-soft-ta" rows="3" maxlength="900" placeholder="留空由 AI 看图自动提炼；补充核心参数、材质、使用痛点或优惠信息，复刻口播转化更高" oninput="VideoReplicateStudio.onDetailInput(this.value)">${esc(REP.productDetail)}</textarea>
            <div class="ds-char-cnt"><span id="repMinDetailLen">${REP.productDetail.length}</span> / 900</div>
            <div id="repCompWarnSlot">${hits.length ? `
              <div class="ds-quiet-note err" style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:2px;">
                <span>检测到广告敏感词：${hits.map(h => esc(h.blocked_term)).join('、')}</span>
                <button type="button" class="ds-white-btn" onclick="VideoReplicateStudio.sanitizeDetail()">一键去敏</button>
              </div>` : ''}</div>
          </div>

          <!-- TIER 3 (COMMON DECISIONS): 输出规格 -->
          <div class="ds-block" style="gap:11px;">
            <span class="ds-block-lbl">输出规格</span>
            <div>
              <span class="i2v-sub-lbl">投放平台与画幅</span>
              <div class="i2v-platform-seg">
                ${wl.ratios.map(r => `
                  <button type="button" class="i2v-platform-btn ${REP.ratio === r.id ? 'active' : ''}" onclick="VideoReplicateStudio.setField('ratio', '${esc(r.id)}')">${esc(r.label)}</button>`).join('')}
              </div>
            </div>
            <div class="i2v-spec-2col">
              <div>
                <label class="i2v-sub-lbl" for="repDurSel">视频时长（秒）</label>
                <select id="repDurSel" class="ds-soft-input" style="padding:8.5px 11px;" onchange="VideoReplicateStudio.setField('duration', Number(this.value))">
                  ${wl.durations.map(d => `<option value="${d}" ${REP.duration === d ? 'selected' : ''}>${d} 秒</option>`).join('')}
                </select>
              </div>
              <div>
                <label class="i2v-sub-lbl" for="repMarketSel">目标市场与口播</label>
                <select id="repMarketSel" class="ds-soft-input" style="padding:8.5px 11px;" onchange="VideoReplicateStudio.onMarketChange(this.value)">
                  ${MARKET_OPTIONS.map(m => `<option value="${m.code}" ${REP.targetRegion === m.code ? 'selected' : ''}>${esc(m.label)}</option>`).join('')}
                </select>
              </div>
            </div>
          </div>

          <!-- TIER 4 (LOW-FREQUENCY DEFAULTS): 1-Line Collapsible 更多设置 -->
          <div class="ds-settings-quiet">
            <button type="button" class="ds-settings-toggle" onclick="VideoReplicateStudio.toggleMore()">
              <div>
                <div class="ds-block-lbl">更多设置</div>
                <div class="ds-settings-sum">${esc(moreSum)}</div>
              </div>
              <span class="ds-settings-act">${REP.moreOpen ? '收起 ∧' : '展开 ∨'}</span>
            </button>
            ${REP.moreOpen ? `
              <div class="ds-settings-drawer">
                <div>
                  <label class="ds-set-lbl">人物出镜方式</label>
                  <select class="ds-soft-input" onchange="VideoReplicateStudio.setField('humanPresence', this.value)">
                    <option value="auto_match_ref" ${REP.humanPresence === 'auto_match_ref' ? 'selected' : ''}>自动跟随原片（推荐）</option>
                    <option value="local_talent" ${REP.humanPresence === 'local_talent' ? 'selected' : ''}>本土真人出镜</option>
                    <option value="hands_only" ${REP.humanPresence === 'hands_only' ? 'selected' : ''}>纯手部实操演示</option>
                    <option value="none" ${REP.humanPresence === 'none' ? 'selected' : ''}>纯商品空镜</option>
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">场景氛围策略</label>
                  <select class="ds-soft-input" onchange="VideoReplicateStudio.setField('sceneStrategy', this.value)">
                    <option value="follow_ref_vibe" ${REP.sceneStrategy === 'follow_ref_vibe' ? 'selected' : ''}>复刻原片氛围景色（推荐）</option>
                    <option value="regional_localize" ${REP.sceneStrategy === 'regional_localize' ? 'selected' : ''}>按品类与市场本土化</option>
                    <option value="studio_clean" ${REP.sceneStrategy === 'studio_clean' ? 'selected' : ''}>极简商业影棚</option>
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">出片前剧本确认</label>
                  <select class="ds-soft-input" onchange="VideoReplicateStudio.setField('reviewMode', this.value)">
                    <option value="smart" ${REP.reviewMode === 'smart' ? 'selected' : ''}>智能免审（无穿帮自动直出）</option>
                    <option value="always" ${REP.reviewMode === 'always' ? 'selected' : ''}>每次先确认分镜剧本</option>
                    <option value="never" ${REP.reviewMode === 'never' ? 'selected' : ''}>全程直出不暂停</option>
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">配音与字幕语言</label>
                  <select class="ds-soft-input" onchange="VideoReplicateStudio.setField('language', this.value)">
                    ${wl.langs.map(l => `<option value="${esc(l.id)}" ${REP.language === l.id ? 'selected' : ''}>${esc(l.label)}</option>`).join('')}
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">生成方式</label>
                  <select class="ds-soft-input" onchange="VideoReplicateStudio.setField('generationMode', this.value)">
                    <option value="script_direct" ${REP.generationMode === 'script_direct' ? 'selected' : ''}>整片一体直出（推荐 · 省75%）</option>
                    <option value="per_shot" ${REP.generationMode === 'per_shot' ? 'selected' : ''}>逐镜独立生成（精细控制）</option>
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">成片字幕包装</label>
                  <select class="ds-soft-input" onchange="VideoReplicateStudio.setField('packStyle', this.value)">
                    <option value="full" ${REP.packStyle === 'full' ? 'selected' : ''}>大字 + 字幕 + 片尾卡</option>
                    <option value="sub_only" ${REP.packStyle === 'sub_only' ? 'selected' : ''}>仅保留屏幕字幕</option>
                    <option value="clean" ${REP.packStyle === 'clean' ? 'selected' : ''}>纯净无字原片</option>
                  </select>
                </div>
                <div style="grid-column:1/-1;">
                  <label class="ds-set-lbl">额外创意要求 <span class="ds-opt-tag">选填</span></label>
                  <input type="text" class="ds-soft-input" value="${esc(REP.creativeReq)}" placeholder="如：节奏更紧凑、强调清透质感、结尾突出限时折扣" oninput="VideoReplicateStudio.setText('creativeReq', this.value)" />
                </div>
              </div>` : ''}
          </div>
        </div>

        <!-- Sticky Quiet Submit Footer -->
        <div class="i2v-left-foot">
          <button type="button" id="repMinSubmitBtn" class="ds-dark-btn full" onclick="VideoReplicateStudio.submitCreateTask()" ${canSubmit ? '' : 'disabled'}>
            ${REP.submitting ? '正在提交复刻…' : '开始复刻视频'}
          </button>
        </div>
      </aside>`;
  }

  function renderSetupRightCanvas() {
    const durBadge = fmtDurBadge(REP.duration);
    const ratioMeta = RATIO_OPTIONS.find(r => r.id === REP.ratio) || { short: REP.ratio };
    const marketMeta = MARKET_OPTIONS.find(m => m.code === REP.targetRegion) || MARKET_OPTIONS[0];
    const bps = getBlueprints();
    const curBp = bps.find(b => b.id === REP.blueprintId) || bps[0];
    const hasUpload = REP.images.length > 0;

    // Top Equation Bar: [Ref Source] + [Your Product]
    const refPill = (REP.sourceTab === 'video' && REP.refVideo)
      ? `<div style="display:flex;align-items:center;gap:10px;min-width:0;">
           <div class="rep-eq-thumb dark">
             ${REP.refVideo.poster_url ? `<img src="${esc(REP.refVideo.poster_url)}" />` : `<video muted preload="metadata" src="${esc(REP.refVideo.url)}#t=0.2"></video>`}
           </div>
           <div style="min-width:0;">
             <div style="font-size:12.5px;font-weight:600;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:160px;">${esc(REP.refVideo.name)}</div>
             <div style="font-size:11.5px;color:#64748b;margin-top:2px;">参考爆款原片</div>
           </div>
         </div>`
      : `<div style="display:flex;align-items:center;gap:10px;min-width:0;">
           <div class="rep-eq-thumb soft">模板</div>
           <div style="min-width:0;">
             <div style="font-size:12.5px;font-weight:600;color:#0f172a;">${REP.sourceTab === 'blueprint' ? esc(curBp.name) : '参考爆款视频'}</div>
             <div style="font-size:11.5px;color:#64748b;margin-top:2px;">${REP.sourceTab === 'blueprint' ? esc(curBp.tag || '通用结构') : '上传视频或选内置模板'}</div>
           </div>
         </div>`;

    const prodPill = hasUpload
      ? `<div style="display:flex;align-items:center;gap:10px;min-width:0;">
           <div style="display:flex;gap:5px;flex-shrink:0;">
             ${REP.images.slice(0, 2).map(im => `<div class="rep-eq-thumb"><img src="${im.url}" /></div>`).join('')}
           </div>
           <div style="min-width:0;">
             <div style="font-size:12.5px;font-weight:600;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:180px;" id="repLiveTitleEl">${esc(REP.productName.trim() || '你的商品')}</div>
             <div style="font-size:11.5px;color:#64748b;margin-top:2px;">已选 ${REP.images.length} 张实物图</div>
           </div>
         </div>`
      : `<div style="display:flex;align-items:center;gap:10px;min-width:0;">
           <div class="rep-eq-thumb"><img src="/assets/design-showcase/set_input_white.jpg" style="object-fit:contain;padding:4px;background:#fff;" /></div>
           <div style="min-width:0;">
             <div style="font-size:12.5px;font-weight:600;color:#1e293b;" id="repLiveTitleEl">${esc(REP.productName.trim() || '上传你的商品图')}</div>
             <div style="font-size:11.5px;color:#94a3b8;margin-top:2px;">不限品类 · 自动锁形去污</div>
           </div>
         </div>`;

    // Bottom Full-Width Visual Area
    let bodyVisualHtml = '';
    if (REP.sourceTab === 'video' && REP.refVideo) {
      // User uploaded a real reference video -> Balanced full-width 2-col preview (playable video + 4-step replication breakdown)
      bodyVisualHtml = `
        <div class="rep-ref-stage">
          <div class="rep-ref-player-wrap">
            <video controls muted playsinline src="${esc(REP.refVideo.url)}" poster="${esc(REP.refVideo.poster_url || '')}"></video>
            <span class="i2v-chip-tl">参考原片</span>
          </div>
          <div class="rep-flow-list">
            <div class="rep-flow-item">
              <span class="rep-flow-no">01</span>
              <div>
                <div class="rep-flow-t">多模态拉片拆解</div>
                <div class="rep-flow-s">自动抽帧提取原片景别切换、光影氛围、人物形态与前 3 秒留人钩子</div>
              </div>
            </div>
            <div class="rep-flow-item">
              <span class="rep-flow-no">02</span>
              <div>
                <div class="rep-flow-t">商品原貌视觉锁形</div>
                <div class="rep-flow-s">剔除原图水印杂字，严格区分刚体结构与自然物理动态，不限品类零变形</div>
              </div>
            </div>
            <div class="rep-flow-item">
              <span class="rep-flow-no">03</span>
              <div>
                <div class="rep-flow-t">地道本土口播与防穿帮质检</div>
                <div class="rep-flow-s">按「${esc(marketMeta.short)} · ${esc(REP.language)}」重构高转化脚本，内置防穿帮门禁自动体检</div>
              </div>
            </div>
            <div class="rep-flow-item">
              <span class="rep-flow-no">04</span>
              <div>
                <div class="rep-flow-t">统一多镜原生音画直出</div>
                <div class="rep-flow-s">人物、光线与原生配音全片高度连贯，支持完成后一键裂变 3 套前 3 秒开头</div>
              </div>
            </div>
          </div>
        </div>`;
    } else {
      // Full-bleed ratio-matched showcase (zero empty voids!)
      if (REP.ratio === '16:9') {
        bodyVisualHtml = `
          <div class="i2v-hero-169">
            <img class="i2v-media-img" src="/assets/design-showcase/set_02_scene1.jpg" alt="16:9 复刻示例" style="object-position:center 58%;" />
            <span class="i2v-chip-tl">亚马逊 16:9 复刻示例</span>
            <span class="i2v-play-bl">${PLAY_SVG}</span>
            <span class="i2v-dur-br">${durBadge}</span>
          </div>`;
      } else if (REP.ratio === '1:1') {
        bodyVisualHtml = `
          <div class="i2v-grid-11">
            <div class="i2v-card-11">
              <img class="i2v-media-img" src="/assets/design-showcase/set_02_scene1.jpg" alt="视觉反差开场" />
              <span class="i2v-chip-tl">01 视觉抓停开场</span>
              <span class="i2v-play-bl">${PLAY_SVG}</span>
            </div>
            <div class="i2v-card-11">
              <img class="i2v-media-img" src="/assets/design-showcase/set_03_scene2.jpg" alt="场景转化收尾" />
              <span class="i2v-chip-tl">02 场景转化收尾</span>
              <span class="i2v-dur-br">${durBadge}</span>
            </div>
          </div>`;
      } else {
        bodyVisualHtml = `
          <div class="i2v-grid-916">
            <div class="i2v-card-916">
              <img class="i2v-media-img" src="/assets/design-showcase/set_02_scene1.jpg" alt="01 前3秒抓停" />
              <span class="i2v-chip-tl">01 前3秒抓停</span>
              <span class="i2v-play-bl">${PLAY_SVG}</span>
            </div>
            <div class="i2v-card-916">
              <img class="i2v-media-img" src="/assets/design-showcase/set_04_closeup.jpg" alt="02 细节实测" />
              <span class="i2v-chip-tl">02 细节实测</span>
            </div>
            <div class="i2v-card-916">
              <img class="i2v-media-img" src="/assets/design-showcase/set_03_scene2.jpg" alt="03 场景促单" />
              <span class="i2v-chip-tl">03 场景促单</span>
              <span class="i2v-dur-br">${durBadge}</span>
            </div>
          </div>`;
      }
      if (REP.sourceTab === 'blueprint' && curBp && curBp.hook_formula) {
        bodyVisualHtml += `<div class="ds-quiet-note" style="margin-top:2px;"><b style="color:#0f172a;">当前模板节奏：</b>${esc(curBp.hook_formula)}</div>`;
      }
    }

    return `
      <section class="i2v-right-panel">
        <div class="i2v-right-head">
          <div>
            <div class="i2v-right-title">全品类爆款视频复刻 <span class="i2v-sample-tag">${esc(ratioMeta.short)} · ${REP.duration}秒 · ${esc(marketMeta.short)}</span></div>
            <div class="i2v-right-sub">AI 忠实提取爆款视频的切镜节奏、真实景色氛围与留人结构，替换并锁死你的真实商品原貌，生成防穿帮原生音画广告成片。</div>
          </div>
        </div>

        <div class="i2v-showcase-card">
          <div class="rep-eq-bar">
            ${refPill}
            <span class="rep-eq-plus">+</span>
            ${prodPill}
          </div>
          <div class="i2v-ai-divider"><span>AI 同款节奏复刻 ↓</span></div>
          ${bodyVisualHtml}
        </div>
      </section>`;
  }

  function renderTaskSplitView() {
    const t = REP.activeTask;
    if (!t) return renderSetupLeftForm() + renderSetupRightCanvas();
    const steps = t.steps || [];
    const stepMap = Object.fromEntries(steps.map(s => [s.step_key, s]));

    // 4 clean macro stages mapped from the 6 backend steps
    const stageState = (keys) => {
      const list = keys.map(k => stepMap[k]).filter(Boolean);
      if (!list.length) return '';
      if (list.some(s => s.status === 'failed')) return 'paused';
      if (t.status === 'paused' && keys.includes(t.current_step)) return 'paused';
      if (list.some(s => s.status === 'running')) return 'active';
      if (list.every(s => s.status === 'succeeded' || s.status === 'skipped')) return 'done';
      return '';
    };
    const macroStages = [
      { num: '1', label: '爆款拉片', st: stageState(['rep_step0_deconstruct']) },
      { num: '2', label: '商品档案与分镜', st: stageState(['rep_step1_sofa_market', 'rep_step2_script']) },
      { num: '3', label: 'AI 视频合成', st: stageState(['rep_step3_keyframe_fusion', 'rep_step4_shot_video_tts']) },
      { num: '4', label: '成片交付', st: stageState(['rep_step5_edit_pack']) },
    ];
    const runningStep = steps.find(s => s.status === 'running');
    const runningLbl = runningStep ? runningStep.step_label : '排队准备中';

    const leftSummary = `
      <aside class="i2v-left-card">
        <div class="i2v-left-scroll">
          <div class="ds-block">
            <span class="ds-block-lbl">本次复刻商品</span>
            ${t.cover_url ? `<img src="${esc(t.cover_url)}" style="width:76px;height:76px;object-fit:cover;border-radius:10px;border:1px solid #eceef2;" />` : ''}
            <div style="font-size:14px;font-weight:700;color:#0f172a;margin-top:4px;">${esc(t.product_name || t.name)}</div>
            <div style="font-size:12px;color:#64748b;">${esc(t.spec_summary || '')}</div>
          </div>
          ${t.auto_approved_by_ai ? `<div class="ds-quiet-note" style="background:#ecfdf5;color:#047857;">✓ AI 防穿帮体检通过，已自动免审直出</div>` : ''}
          ${t.duration_sec ? `<div class="ds-quiet-note">已用时 ${Math.round(t.duration_sec)} 秒${t.creator_name ? ` · 创建人 ${esc(t.creator_name)}` : ''}</div>` : ''}
          ${t.status === 'failed' && t.error_message ? `<div class="ds-quiet-note err">${esc(t.error_message)}</div>` : ''}
        </div>
        <div class="i2v-left-foot" style="display:flex;flex-direction:column;gap:8px;">
          <button type="button" class="ds-dark-btn full" onclick="VideoReplicateStudio.makeAnotherFromTask()">用同商品再复刻一条</button>
          ${(t.status === 'queued' || t.status === 'running' || t.status === 'paused') ? `<button type="button" class="ds-ghost-btn" style="width:100%;" onclick="VideoReplicateStudio.cancelActiveTask()">取消任务</button>` : ''}
        </div>
      </aside>`;

    let stageContent = '';
    if (t.status === 'paused') {
      const s2 = stepMap.rep_step2_script || {};
      const out2 = s2.output_contract || {};
      const shots = out2.shots || [];
      const refAssets = out2.direct_ref_assets || [];
      stageContent = `
        <div style="display:flex;flex-direction:column;gap:14px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
            <div>
              <div style="font-size:14.5px;font-weight:700;color:#0f172a;">确认复刻分镜与口播剧本</div>
              <div style="font-size:12px;color:#64748b;margin-top:2px;">可微调每镜口播词与大字，确认无误后将立即下发 AI 视频合成</div>
            </div>
            <button type="button" class="ds-dark-btn" onclick="VideoReplicateStudio.approvePausedTask()" ${REP.approving ? 'disabled' : ''}>
              ${REP.approving ? '正在下发生成…' : '确认剧本并开始生成视频'}
            </button>
          </div>
          ${refAssets.length ? `
            <div style="display:flex;align-items:center;gap:10px;padding:10px 12px;border-radius:10px;background:#f8f9fb;flex-wrap:wrap;">
              <span style="font-size:11.8px;font-weight:600;color:#475569;">锁形参考图：</span>
              ${refAssets.map(ra => `
                <div style="display:inline-flex;align-items:center;gap:6px;background:#fff;border:1px solid #e6e9ef;border-radius:8px;padding:3px 8px 3px 3px;">
                  <img src="${esc(ra.url)}" style="width:32px;height:32px;border-radius:6px;object-fit:cover;" />
                  <span style="font-size:11px;font-weight:600;color:#334155;">${esc(ra.ref_tag)} · ${esc(ra.role_label || '')}</span>
                </div>`).join('')}
            </div>` : ''}
          <div style="display:flex;flex-direction:column;gap:12px;">
            ${shots.map(sh => {
              const no = Number(sh.shot_no || 0);
              const dr = REP.reviewDrafts[no] || { voiceover_line: sh.voiceover_line || '', on_screen_hook_text: sh.on_screen_hook_text || '', video_motion_prompt: sh.video_motion_prompt || '' };
              return `
                <div style="border:1px solid #eceef2;border-radius:11px;padding:13px 15px;background:#fafbfd;display:flex;flex-direction:column;gap:9px;">
                  <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
                    <span style="font-size:12.5px;font-weight:700;color:#0f172a;">镜头 0${no} · ${Number(sh.start_sec || 0).toFixed(1)}s – ${Number(sh.end_sec || 0).toFixed(1)}s</span>
                    <span style="font-size:11.2px;color:#64748b;">${esc(sh.why_this_second_retains || sh.retention_check || '')}</span>
                  </div>
                  <div style="display:grid;grid-template-columns:${sh.ref_frame_url ? '92px minmax(0,1fr)' : '1fr'};gap:12px;align-items:start;">
                    ${sh.ref_frame_url ? `<img src="${esc(sh.ref_frame_url)}" style="width:92px;height:120px;border-radius:8px;object-fit:cover;border:1px solid #e6e9ef;" title="原片对应镜头参考帧" />` : ''}
                    <div style="display:flex;flex-direction:column;gap:8px;">
                      <div>
                        <label class="i2v-sub-lbl">口播台词</label>
                        <input type="text" class="ds-soft-input" style="background:#ffffff;border-color:#e5e7eb;" value="${esc(dr.voiceover_line)}" oninput="VideoReplicateStudio.setReviewDraft(${no},'voiceover_line',this.value)" />
                      </div>
                      <div>
                        <label class="i2v-sub-lbl">屏幕大字（选填）</label>
                        <input type="text" class="ds-soft-input" style="background:#ffffff;border-color:#e5e7eb;" value="${esc(dr.on_screen_hook_text)}" oninput="VideoReplicateStudio.setReviewDraft(${no},'on_screen_hook_text',this.value)" />
                      </div>
                      <details>
                        <summary style="cursor:pointer;font-size:11.5px;color:#64748b;font-weight:500;">展开查看 / 编辑画面运镜提示词</summary>
                        <textarea class="ds-soft-input" rows="3" style="margin-top:6px;background:#ffffff;border-color:#e5e7eb;font-size:12px;" oninput="VideoReplicateStudio.setReviewDraft(${no},'video_motion_prompt',this.value)">${esc(dr.video_motion_prompt)}</textarea>
                      </details>
                    </div>
                  </div>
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
              <button type="button" class="ds-white-btn" onclick="VideoReplicateStudio.remixHooksForActive()" ${REP.remixing ? 'disabled' : ''}>${REP.remixing ? '裂变中…' : '裂变 3 版开头'}</button>
              <button type="button" class="ds-white-btn" onclick="if(window.__flowaiOpenDiagModal)window.__flowaiOpenDiagModal('${t.id}')">不满意改一版</button>
              <button type="button" class="ds-ghost-btn" onclick="if(window.openVideoSub)window.openVideoSub('library')">成品视频库</button>
            </div>
          </div>
        </div>`;
    } else if (t.status === 'failed') {
      stageContent = `
        <div class="ds-center-wait">
          <div style="font-size:15px;font-weight:700;color:#be123c;">视频复刻意外中断</div>
          <div class="ds-wait-s" style="max-width:460px;margin:8px auto 18px;">${esc(t.error_message || '临时网络或模型波动，已完成的上游拉片与脚本已保留，断点重试不会重复计费')}</div>
          <button type="button" class="ds-dark-btn" onclick="VideoReplicateStudio.retryActiveTask()">断点重试</button>
        </div>`;
    } else if (t.status === 'cancelled') {
      stageContent = `
        <div class="ds-center-wait">
          <div class="ds-wait-t">任务已取消</div>
          <div class="ds-wait-s" style="margin-bottom:16px;">未执行步骤已中止，可随时重新发起</div>
          <button type="button" class="ds-dark-btn" onclick="VideoReplicateStudio.makeAnotherFromTask()">重新配置并复刻</button>
        </div>`;
    } else {
      const pct = Math.max(5, Math.min(99, Math.round(Number(t.progress || 8))));
      stageContent = `
        <div class="ds-center-wait">
          <span class="ds-spinner"></span>
          <div class="ds-wait-t">${esc(runningLbl)} · ${pct}%</div>
          <div class="ds-wait-s">AI 正在自动拉片拆解原片节奏、锁形防穿帮构思分镜并合成原生音画成片，预计 3–6 分钟</div>
        </div>`;
    }

    const rightStage = `
      <section class="i2v-right-panel">
        <div class="i2v-showcase-card" style="gap:18px;">
          <div class="ds-steps-clean">
            ${macroStages.map((s, idx) => `
              ${idx > 0 ? '<div class="ds-step-rail"></div>' : ''}
              <div class="ds-step-node ${s.st}">
                <span class="ds-step-dot">${s.st === 'done' ? '✓' : s.num}</span>
                <span>${s.label}</span>
              </div>`).join('')}
          </div>
          ${stageContent}
        </div>
      </section>`;

    return leftSummary + rightStage;
  }

  function render() {
    const root = document.getElementById('videoReplicateRoot');
    if (!root || !REP.inited) return;
    const isTask = REP.view === 'task';
    const bodyHtml = isTask
      ? renderTaskSplitView()
      : (renderSetupLeftForm() + renderSetupRightCanvas());
    root.innerHTML = `<div class="i2v-shell">${renderPageHead()}<div class="i2v-split${isTask ? ' is-task-view' : ''}">${bodyHtml}</div></div>`;
  }

  window.VideoReplicateStudio = {
    init,
    openTask,
    startNewTask,
    makeAnotherFromTask,
    setRefVideoFromExternal,
    uploadRefVideo,
    clearRefVideo,
    openRefVideoPicker,
    pickRefLibVideo,
    uploadProductFiles,
    makePrimaryImage,
    removeImage,
    openLibPicker,
    setLibTab: (t) => { REP.libTab = t; renderLibPicker(); },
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
    toggleMore: () => { REP.moreOpen = !REP.moreOpen; render(); },
    setField: (k, v) => { REP[k] = v; render(); },
    setText: (k, v) => { REP[k] = v; },
    setReviewDraft: (no, k, v) => {
      if (!REP.reviewDrafts[no]) REP.reviewDrafts[no] = {};
      REP.reviewDrafts[no][k] = v;
    },
    onMarketChange: (code) => {
      REP.targetRegion = code;
      const m = MARKET_OPTIONS.find(x => x.code === code);
      if (m) REP.language = m.lang;
      render();
    },
    onNameInput: (v) => {
      REP.productName = v;
      const hasSource = REP.sourceTab === 'blueprint' || Boolean(REP.refVideo);
      const btn = document.getElementById('repMinSubmitBtn');
      if (btn) btn.disabled = !(hasSource && REP.images.length >= 1 && REP.productName.trim().length > 0 && !REP.submitting && !REP.uploadingVideo);
      const tEl = document.getElementById('repLiveTitleEl');
      if (tEl) tEl.textContent = v.trim() || (REP.images.length ? '你的商品' : '上传你的商品图');
    },
    onDetailInput: (v) => {
      REP.productDetail = v;
      const cEl = document.getElementById('repMinDetailLen');
      if (cEl) cEl.textContent = String(v.length);
      const warnSlot = document.getElementById('repCompWarnSlot');
      if (warnSlot) {
        const hits = findComplianceHits(v);
        warnSlot.innerHTML = hits.length
          ? `<div class="ds-quiet-note err" style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:2px;"><span>检测到广告敏感词：${hits.map(h => esc(h.blocked_term)).join('、')}</span><button type="button" class="ds-white-btn" onclick="VideoReplicateStudio.sanitizeDetail()">一键去敏</button></div>`
          : '';
      }
    },
  };
})();
