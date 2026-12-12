/* FlowAI Image-to-Video Studio — Serene Minimalist Editorial Split-Pane (图生视频)
 * Aligned 1:1 with Commercial Design Studio visual grammar:
 * - Setup View: 44:56 comfortable form (only 2 true required fields) + light showcase/live preview
 * - Task View:  28:72 smooth wide stage for 3-step progress + HD video playback & diagnosis redo
 */
(function () {
  if (window.Img2VidStudio) return;

  const SHOWCASE_SHOTS = [
    {
      no: '01',
      title: '商业场景开场',
      sub: 'AI 锁定商品外观，自然融入高转化实景',
      img: '/assets/design-showcase/set_02_scene1.jpg',
      headline: 'PURE CALM AT HOME',
      caption: 'Ultra-quiet mist for effortless comfort all night.',
    },
    {
      no: '02',
      title: '细节质感运镜',
      sub: '2.5D 推进特写，放大材质与结构工艺',
      img: '/assets/design-showcase/set_04_closeup.jpg',
      headline: 'CRAFTED IN DETAIL',
      caption: 'Natural oak base paired with matte ceramic finish.',
    },
    {
      no: '03',
      title: '核心卖点卡片',
      sub: '自动提炼 3 条高亮卖点，强化决策理由',
      img: '/assets/design-showcase/set_01_selling.jpg',
      headline: 'WHY BUYERS SWITCH',
      caption: '22dB whisper quiet · 12H runtime · Auto shut-off.',
    },
    {
      no: '04',
      title: '品牌 CTA 尾帧',
      sub: '洁净收尾聚焦转化，支持直接投放 Reels / TikTok',
      img: '/assets/design-showcase/set_03_scene2.jpg',
      headline: 'UPGRADE YOUR SPACE',
      caption: 'Shop direct today — limited seasonal offer.',
    },
  ];

  const RATIO_OPTIONS = [
    { id: '9:16', label: 'TikTok · 9:16', short: 'TikTok 9:16' },
    { id: '16:9', label: '亚马逊 · 16:9', short: '亚马逊 16:9' },
    { id: '1:1', label: '信息流 · 1:1', short: '信息流 1:1' },
  ];

  const PLAY_SVG = '<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><polygon points="6 4 20 12 6 20 6 4"/></svg>';

  function fmtDurBadge(sec) {
    const n = Math.max(1, Number(sec) || 15);
    return `00:${String(n).padStart(2, '0')}`;
  }

  const I2V = {
    inited: false,
    view: 'setup',         // 'setup' | 'task'
    tasks: [],             // img2vid tasks sorted desc
    activeTaskId: null,
    activeTask: null,
    pollTimer: null,
    pasteBound: false,
    submitting: false,
    aiWriting: false,
    // Form state (4-tier hierarchy: 2 required -> optional selling points -> common specs -> collapsed more)
    productId: null,
    images: [],            // [{asset_id, url, name}] max 4, index 0 = 主图
    previewImgIdx: 0,
    productName: '',
    productDetail: '',
    ratio: '9:16',
    duration: 15,
    language: '英文',
    resolution: '1080p',
    captionEnabled: true,
    taskName: '',
    moreOpen: false,
    // Right canvas interactive state
    showcaseShotIdx: 0,
    showSafeZone: false,   // OFF by default for clean serenity
    // History & Library picker state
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
      .filter(n => Number.isFinite(n) && n > 0 && n <= 30);

    const rawLangs = Array.isArray(specs.languages) && specs.languages.length ? specs.languages.filter(isEnabled) : [];
    const fallbackLangs = [
      { id: '英文', label: '英文' },
      { id: '中文', label: '中文' },
      { id: '西班牙语', label: '西班牙语' },
      { id: '德语', label: '德语' },
      { id: '法语', label: '法语' },
      { id: '日语', label: '日语' },
    ];
    const langs = (rawLangs.length ? rawLangs : fallbackLangs).map(l => {
      const rawLbl = typeof l === 'string' ? l : String(l.label || l.val || l.id || '');
      const clean = rawLbl.replace(/^[^\u4e00-\u9fa5A-Za-z]+/, '').trim() || rawLbl.trim();
      return clean ? { id: clean, label: clean } : null;
    }).filter(Boolean);

    return {
      ratios: ratios.length ? ratios : RATIO_OPTIONS,
      durations: durations.length ? durations : [10, 15, 20],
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
    if (document.getElementById('i2vHistoryDrawer')) return;
    const host = document.createElement('div');
    host.innerHTML = `
      <!-- I2V History Slide-Over Drawer -->
      <div class="ds-drawer-mask" id="i2vHistoryDrawer" onclick="if(event.target===this)this.classList.remove('open')">
        <div class="ds-drawer-panel">
          <div style="display:flex;align-items:center;justify-content:space-between;padding:16px 20px;border-bottom:1px solid #eceef2;">
            <b style="font-size:15px;">历史图生视频</b>
            <button type="button" class="ds-ghost-btn" onclick="document.getElementById('i2vHistoryDrawer').classList.remove('open')">关闭</button>
          </div>
          <div id="i2vHistoryDrawerBody" style="flex:1;overflow-y:auto;padding:14px 16px;"></div>
        </div>
      </div>

      <!-- I2V Asset / SKU Picker Modal -->
      <div class="modal-mask" id="i2vLibPickerModal" onclick="if(event.target===this)this.classList.remove('open')">
        <div class="modal-box" style="max-width:680px;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
            <b style="font-size:15px;">从素材 / SKU 库选择商品图</b>
            <button type="button" class="ds-ghost-btn" onclick="document.getElementById('i2vLibPickerModal').classList.remove('open')">关闭</button>
          </div>
          <div class="ds-seg-quiet" style="margin-bottom:12px;">
            <button type="button" id="i2vLibTabAssets" class="active" onclick="Img2VidStudio.setLibTab('assets')">图片素材</button>
            <button type="button" id="i2vLibTabSkus" onclick="Img2VidStudio.setLibTab('skus')">商品 SKU（一键带入）</button>
          </div>
          <div id="i2vLibPickerBody" style="max-height:420px;overflow-y:auto;"></div>
        </div>
      </div>
    `;
    document.body.appendChild(host);
  }

  function bindGlobalPasteOnce() {
    if (I2V.pasteBound) return;
    I2V.pasteBound = true;
    document.addEventListener('paste', (e) => {
      const pageEl = document.getElementById('page-img2vid');
      if (!pageEl || !pageEl.classList.contains('active') || I2V.view !== 'setup') return;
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
        uploadFiles(files);
      }
    });
  }

  async function init(opts = {}) {
    ensureOverlaysMounted();
    bindGlobalPasteOnce();
    const wl = getSpecWhitelist();
    if (!wl.ratios.some(r => r.id === I2V.ratio)) I2V.ratio = wl.ratios[0].id;
    if (!wl.durations.includes(I2V.duration)) I2V.duration = wl.durations.includes(15) ? 15 : wl.durations[0];
    if (!wl.langs.some(l => l.id === I2V.language)) I2V.language = wl.langs[0].id;

    I2V.inited = true;
    if (opts && opts.taskId) {
      await loadTaskHistory();
      await openTask(opts.taskId);
      return;
    }
    if (opts && opts.forceSetup) {
      stopPolling();
      I2V.view = 'setup';
      I2V.activeTaskId = null;
      I2V.activeTask = null;
    }
    render();
    await loadTaskHistory();
    render();
  }

  async function loadTaskHistory() {
    try {
      const res = await api('/api/v1/tasks?limit=80');
      I2V.tasks = (res.items || []).filter(t => t.pipeline_type === 'img2vid');
    } catch (_) { /* ignore */ }
  }

  function startNewTask() {
    stopPolling();
    I2V.view = 'setup';
    I2V.activeTaskId = null;
    I2V.activeTask = null;
    document.getElementById('i2vHistoryDrawer')?.classList.remove('open');
    render();
  }

  function makeAnotherFromTask() {
    const t = I2V.activeTask;
    stopPolling();
    if (t) {
      const snap = t.input_snapshot || {};
      I2V.productName = t.product_name || snap.product_name || t.name.replace(/_图生视频$/, '') || I2V.productName;
      if (snap.product_detail) I2V.productDetail = snap.product_detail;
      if (snap.ratio) I2V.ratio = snap.ratio;
      if (snap.duration) I2V.duration = Number(snap.duration) || I2V.duration;
      if (snap.language) I2V.language = snap.language;
      if (!I2V.images.length && Array.isArray(snap.image_asset_ids) && snap.image_asset_ids.length) {
        I2V.images = snap.image_asset_ids.slice(0, 4).map(aid => ({
          asset_id: aid,
          url: `/api/v1/assets/${encodeURIComponent(aid)}/content`,
          name: '',
        }));
      }
    }
    I2V.view = 'setup';
    I2V.activeTaskId = null;
    I2V.activeTask = null;
    render();
  }

  function addImagesFromExternal(assetList, prodInfo) {
    if (Array.isArray(assetList)) {
      for (const a of assetList) {
        if (I2V.images.length >= 4) break;
        const aid = a.asset_id || a.id;
        if (aid && !I2V.images.some(x => x.asset_id === aid)) {
          I2V.images.push({ asset_id: aid, url: a.url || `/api/v1/assets/${aid}/content`, name: a.name || a.title || '' });
        }
      }
    }
    if (prodInfo) {
      if (prodInfo.id) I2V.productId = prodInfo.id;
      if (prodInfo.name) I2V.productName = prodInfo.name;
      if (prodInfo.detail) I2V.productDetail = prodInfo.detail;
    }
    I2V.view = 'setup';
    I2V.previewImgIdx = 0;
    if (I2V.inited) render();
  }

  // ==================== UPLOADS & LIBRARY PICKER ====================
  async function uploadFiles(fileList) {
    const files = Array.from(fileList || []).filter(f => f && f.type && f.type.startsWith('image/'));
    if (!files.length) return;
    const room = 4 - I2V.images.length;
    if (room <= 0) {
      notify('最多上传 4 张商品参考图');
      return;
    }
    for (const f of files.slice(0, room)) {
      try {
        const fd = new FormData();
        fd.append('file', f);
        fd.append('category', 'product');
        const up = await api('/api/v1/uploads', { method: 'POST', body: fd });
        const aid = up.asset_id || up.id;
        if (aid && !I2V.images.some(x => x.asset_id === aid)) {
          I2V.images.push({ asset_id: aid, url: up.url || `/api/v1/assets/${aid}/content`, name: up.title || f.name });
        }
      } catch (e) {
        notify('上传失败：' + e.message);
      }
    }
    I2V.previewImgIdx = Math.min(I2V.previewImgIdx, Math.max(0, I2V.images.length - 1));
    render();
  }

  function makePrimaryImage(idx) {
    if (idx <= 0 || idx >= I2V.images.length) return;
    const [picked] = I2V.images.splice(idx, 1);
    I2V.images.unshift(picked);
    I2V.previewImgIdx = 0;
    render();
  }

  function removeImage(idx) {
    I2V.images.splice(idx, 1);
    I2V.previewImgIdx = Math.min(I2V.previewImgIdx, Math.max(0, I2V.images.length - 1));
    render();
  }

  async function openLibPicker() {
    ensureOverlaysMounted();
    document.getElementById('i2vLibPickerModal').classList.add('open');
    const body = document.getElementById('i2vLibPickerBody');
    body.innerHTML = '<div style="padding:32px;text-align:center;color:var(--text-muted);font-size:12.5px;">正在加载素材与 SKU…</div>';
    try {
      const [aRes, pRes] = await Promise.all([api('/api/v1/assets?kind=image&limit=80'), api('/api/v1/products')]);
      I2V.libAssets = aRes.items || [];
      I2V.libProducts = pRes.items || [];
      renderLibPicker();
    } catch (e) {
      body.innerHTML = `<div style="padding:24px;color:var(--rose);font-size:12.5px;">加载失败：${esc(e.message)}</div>`;
    }
  }

  function renderLibPicker() {
    const body = document.getElementById('i2vLibPickerBody');
    if (!body) return;
    document.getElementById('i2vLibTabAssets')?.classList.toggle('active', I2V.libTab === 'assets');
    document.getElementById('i2vLibTabSkus')?.classList.toggle('active', I2V.libTab === 'skus');
    if (I2V.libTab === 'assets') {
      if (!I2V.libAssets.length) {
        body.innerHTML = '<div style="padding:36px;text-align:center;color:var(--text-muted);font-size:12.5px;">资产库暂无图片素材，可直接拖拽本地图片上传</div>';
        return;
      }
      body.innerHTML = `<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(108px,1fr));gap:10px;">
        ${I2V.libAssets.map(a => {
          const sel = I2V.images.some(x => x.asset_id === a.id);
          return `<button type="button" onclick="Img2VidStudio.toggleLibAsset('${a.id}')" style="border:1.5px solid ${sel ? '#0b2245' : '#e5e7eb'};border-radius:10px;overflow:hidden;background:#fff;padding:0;cursor:pointer;position:relative;text-align:left;">
            <img loading="lazy" src="${a.url}" style="width:100%;height:88px;object-fit:cover;display:block;" />
            <div style="padding:5px 7px;font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:#334155;">${esc(a.title || a.filename)}</div>
            ${sel ? '<span style="position:absolute;top:5px;right:5px;width:18px;height:18px;border-radius:50%;background:#0b2245;color:#fff;font-size:11px;display:grid;place-items:center;">✓</span>' : ''}
          </button>`;
        }).join('')}
      </div>`;
    } else {
      if (!I2V.libProducts.length) {
        body.innerHTML = '<div style="padding:36px;text-align:center;color:var(--text-muted);font-size:12.5px;">暂无商品 SKU</div>';
        return;
      }
      body.innerHTML = `<div style="display:flex;flex-direction:column;gap:8px;">
        ${I2V.libProducts.map(p => {
          const thumb = (p.images && p.images[0] && p.images[0].url) || '';
          return `<div style="display:flex;align-items:center;gap:12px;padding:10px 12px;border:1px solid #eceef2;border-radius:10px;background:#fafbfd;">
            ${thumb ? `<img loading="lazy" src="${thumb}" style="width:52px;height:52px;border-radius:8px;object-fit:cover;flex-shrink:0;" />` : '<div style="width:52px;height:52px;border-radius:8px;background:#eef1f5;display:grid;place-items:center;font-size:11px;color:#94a3b8;flex-shrink:0;">无图</div>'}
            <div style="flex:1;min-width:0;">
              <div style="font-size:13px;font-weight:700;color:#0f172a;">${esc(p.name)}</div>
              <div style="font-size:11.5px;color:#64748b;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc((p.detail || '').slice(0, 80))}</div>
            </div>
            <button type="button" class="ds-dark-btn sm" onclick="Img2VidStudio.applySku('${p.id}')">带入</button>
          </div>`;
        }).join('')}
      </div>`;
    }
  }

  function toggleLibAsset(aid) {
    const idx = I2V.images.findIndex(x => x.asset_id === aid);
    if (idx >= 0) {
      I2V.images.splice(idx, 1);
    } else {
      if (I2V.images.length >= 4) { notify('最多选择 4 张商品图'); return; }
      const a = I2V.libAssets.find(x => x.id === aid);
      if (a) I2V.images.push({ asset_id: a.id, url: a.url, name: a.title || a.filename });
    }
    I2V.previewImgIdx = Math.min(I2V.previewImgIdx, Math.max(0, I2V.images.length - 1));
    renderLibPicker();
    render();
  }

  function applySku(pid) {
    const p = I2V.libProducts.find(x => x.id === pid);
    if (!p) return;
    I2V.productId = p.id;
    I2V.productName = p.name || I2V.productName;
    if (p.detail) I2V.productDetail = p.detail;
    const imgs = (p.images || []).slice(0, 4).map(im => ({ asset_id: im.asset_id || im.id, url: im.url, name: im.title || '' }));
    if (imgs.length) I2V.images = imgs;
    I2V.previewImgIdx = 0;
    document.getElementById('i2vLibPickerModal')?.classList.remove('open');
    notify(`已带入 SKU「${p.name}」`);
    render();
  }

  // ==================== AI HELP WRITE SELLING POINTS ====================
  async function aiWritePoints() {
    if (I2V.aiWriting) return;
    if (!I2V.images.length && !I2V.productName.trim()) {
      notify('请先上传商品图或填写商品名称，再使用 AI 帮写');
      return;
    }
    I2V.aiWriting = true;
    render();
    try {
      const res = await api('/api/v1/design/ai-write-points', {
        method: 'POST',
        body: JSON.stringify({
          design_mode: 'product_set',
          image_asset_ids: I2V.images.map(x => x.asset_id),
          product_name: I2V.productName,
          site: 'US',
          language: I2V.language,
        }),
      });
      if (res.text) {
        I2V.productDetail = res.text;
        notify('AI 已根据商品图提炼核心卖点，可直接微调');
      }
    } catch (e) {
      notify('AI 帮写失败：' + e.message);
    } finally {
      I2V.aiWriting = false;
      render();
    }
  }

  function sanitizeDetail() {
    const hits = findComplianceHits(I2V.productDetail);
    let txt = I2V.productDetail;
    for (const h of hits) {
      if (!h.blocked_term) continue;
      const re = new RegExp(String(h.blocked_term).replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi');
      txt = txt.replace(re, h.safe_alternative || '');
    }
    I2V.productDetail = txt.trim();
    notify('已替换为合规表达');
    render();
  }

  // ==================== SUBMIT & POLLING ====================
  async function submitCreateTask() {
    if (I2V.submitting) return;
    if (!I2V.images.length) { notify('请先上传至少 1 张商品图'); return; }
    if (!I2V.productName.trim()) { notify('请填写商品名称'); return; }

    I2V.submitting = true;
    render();
    try {
      const payload = {
        mode: 'img2vid',
        name: I2V.taskName.trim() || `${I2V.productName.trim().slice(0, 28)}_图生视频`,
        product_id: I2V.productId || null,
        product_name: I2V.productName.trim(),
        product_detail: I2V.productDetail.trim(),
        engine_tier: 'i2v_pro',
        image_asset_ids: I2V.images.map(x => x.asset_id),
        caption_style: {
          enabled: Boolean(I2V.captionEnabled),
          position: 'bottom_compact',
        },
        params: {
          duration: Number(I2V.duration) || 15,
          resolution: I2V.resolution || '1080p',
          ratio: I2V.ratio || '9:16',
          language: I2V.language || '英文',
        },
      };
      const created = await api('/api/v1/tasks', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      I2V.activeTaskId = created.id;
      I2V.activeTask = created;
      I2V.view = 'task';
      notify('已提交图生视频任务，正在生成场景与运镜');
      if (typeof window.refreshTasksAndVideos === 'function') window.refreshTasksAndVideos();
      await loadTaskHistory();
      render();
      startPolling();
    } catch (e) {
      notify('提交失败：' + e.message);
    } finally {
      I2V.submitting = false;
      render();
    }
  }

  async function openTask(taskId) {
    document.getElementById('i2vHistoryDrawer')?.classList.remove('open');
    I2V.activeTaskId = taskId;
    I2V.view = 'task';
    try {
      const full = await api(`/api/v1/tasks/${encodeURIComponent(taskId)}`);
      I2V.activeTask = full;
      render();
      if (full.status === 'queued' || full.status === 'running') {
        startPolling();
      } else {
        stopPolling();
      }
    } catch (e) {
      notify('加载任务失败：' + e.message);
    }
  }

  function stopPolling() {
    if (I2V.pollTimer) {
      clearTimeout(I2V.pollTimer);
      I2V.pollTimer = null;
    }
  }

  function startPolling() {
    stopPolling();
    if (!I2V.activeTaskId || I2V.view !== 'task') return;
    I2V.pollTimer = setTimeout(async () => {
      const pageEl = document.getElementById('page-img2vid');
      if (document.hidden || !pageEl || !pageEl.classList.contains('active')) {
        startPolling();
        return;
      }
      try {
        const fresh = await api(`/api/v1/tasks/${encodeURIComponent(I2V.activeTaskId)}`);
        I2V.activeTask = fresh;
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
    }, 4000);
  }

  async function cancelActiveTask() {
    if (!I2V.activeTaskId) return;
    if (!confirm('确认取消当前生成任务？未执行步骤不会继续消耗。')) return;
    try {
      const updated = await api(`/api/v1/tasks/${encodeURIComponent(I2V.activeTaskId)}/cancel`, { method: 'POST' });
      I2V.activeTask = updated;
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
    if (!I2V.activeTaskId) return;
    try {
      await api(`/api/v1/tasks/${encodeURIComponent(I2V.activeTaskId)}/retry`, { method: 'POST' });
      notify('已从断点重新提交，自动复用上游融图');
      await openTask(I2V.activeTaskId);
    } catch (e) {
      notify('重试失败：' + e.message);
    }
  }

  // ==================== HISTORY DRAWER ====================
  function setHistoryScope(scope) {
    I2V.historyScope = scope === 'mine' ? 'mine' : 'all';
    openHistoryDrawer();
  }

  async function openHistoryDrawer() {
    ensureOverlaysMounted();
    await loadTaskHistory();
    const drawer = document.getElementById('i2vHistoryDrawer');
    const body = document.getElementById('i2vHistoryDrawerBody');
    if (!drawer || !body) return;
    const me = window.__flowaiMe || null;
    const isPersonal = Boolean(me && me.org_type === 'personal');
    const scope = isPersonal ? 'all' : I2V.historyScope;
    const list = I2V.tasks.filter(t => {
      if (scope === 'mine' && me && t.created_by && t.created_by !== me.id) return false;
      return true;
    });
    const stZh = { queued: '排队中', running: '生成中', completed: '已完成', failed: '未完成', cancelled: '已取消', paused: '待确认' };
    const scopeBar = !isPersonal ? `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
        <span style="font-size:12px;color:var(--text-muted);">共 ${list.length} 条记录</span>
        <div class="scope-seg">
          <button type="button" class="scope-seg-btn ${scope === 'all' ? 'active' : ''}" onclick="Img2VidStudio.setHistoryScope('all')">全部</button>
          <button type="button" class="scope-seg-btn ${scope === 'mine' ? 'active' : ''}" onclick="Img2VidStudio.setHistoryScope('mine')">只看我的</button>
        </div>
      </div>` : '';
    if (!list.length) {
      body.innerHTML = `${scopeBar}<div style="padding:48px 16px;text-align:center;color:var(--text-muted);font-size:13px;">暂无图生视频历史记录</div>`;
    } else {
      body.innerHTML = `${scopeBar}<div style="display:flex;flex-direction:column;gap:8px;">${list.map(t => {
        const thumb = (t.video && t.video.poster_url) || t.cover_url || '';
        return `
        <button type="button" class="ds-hist-row ${I2V.activeTaskId === t.id ? 'active' : ''}" onclick="Img2VidStudio.openTask('${t.id}')">
          <div class="ds-hist-thumb">${thumb ? `<img loading="lazy" src="${esc(thumb)}" />` : '<span>视</span>'}</div>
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
    const hasTask = I2V.view === 'task' && I2V.activeTask;
    return `
      <div class="i2v-page-head">
        <div>
          <div class="i2v-page-title">图生视频</div>
          <div class="i2v-page-sub">生成 TikTok / 亚马逊商品主图视频，AI 自动融图搭景并直出 1080p 成片</div>
        </div>
        <div style="display:flex;align-items:center;gap:8px;">
          <button type="button" class="ds-white-btn" style="height:34px;padding:0 13px;" onclick="Img2VidStudio.openHistoryDrawer()">历史成片${I2V.tasks.length ? ` (${I2V.tasks.length})` : ''}</button>
          ${hasTask ? `<button type="button" class="ds-dark-btn sm" style="height:34px;padding:0 14px;" onclick="Img2VidStudio.startNewTask()">+ 新建视频</button>` : ''}
        </div>
      </div>`;
  }

  function renderSetupLeftForm() {
    const wl = getSpecWhitelist();
    const hits = findComplianceHits(I2V.productDetail);
    const canSubmit = I2V.images.length >= 1 && I2V.productName.trim().length > 0 && !I2V.submitting;
    const moreSum = [
      `${I2V.resolution} 高清`,
      I2V.captionEnabled ? '字幕开（贴底不遮图）' : '字幕关',
      I2V.taskName.trim() ? `任务名：${I2V.taskName.trim().slice(0, 12)}` : '',
    ].filter(Boolean).join(' · ');

    return `
      <aside class="i2v-left-card">
        <div class="i2v-left-scroll">
          <!-- TIER 1 (REQUIRED): 商品图 * -->
          <div class="ds-block">
            <div class="ds-block-head">
              <span class="ds-block-lbl">商品图 <em class="ds-req">*</em></span>
              <button type="button" class="ds-text-action" onclick="Img2VidStudio.openLibPicker()">从素材 / SKU 库选</button>
            </div>
            <div class="ds-photo-row"
                 ondragover="event.preventDefault();this.classList.add('dragover')"
                 ondragleave="this.classList.remove('dragover')"
                 ondrop="event.preventDefault();this.classList.remove('dragover');Img2VidStudio.uploadFiles(event.dataTransfer.files)">
              ${I2V.images.map((im, idx) => `
                <div class="ds-photo-tile">
                  <img src="${im.url}" alt="" onclick="Img2VidStudio.pickPreviewImg(${idx})" style="cursor:pointer;" />
                  ${idx === 0 ? '<span class="ds-photo-main">主图</span>' : `<button type="button" class="ds-photo-setmain" onclick="Img2VidStudio.makePrimaryImage(${idx})">设主图</button>`}
                  <button type="button" class="ds-photo-del" onclick="Img2VidStudio.removeImage(${idx})" title="移除">×</button>
                </div>`).join('')}
              ${I2V.images.length < 4 ? `
                <label class="ds-photo-add" title="上传商品图（支持拖拽或 Ctrl+V 粘贴）">
                  <input type="file" accept="image/*" multiple style="display:none;" onchange="Img2VidStudio.uploadFiles(this.files);this.value=''" />
                  <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
                </label>` : ''}
            </div>
            <div class="ds-muted-hint">已选 ${I2V.images.length} / 4 张 · 第一张作为主视觉参考（支持拖拽或 Ctrl+V 粘贴）</div>
          </div>

          <!-- TIER 1 (REQUIRED): 商品名称 * -->
          <div class="ds-block">
            <label class="ds-block-lbl" for="i2vMinName">产品名称 <em class="ds-req">*</em></label>
            <input id="i2vMinName" type="text" class="ds-soft-input" value="${esc(I2V.productName)}" placeholder="输入商品简称，如：北欧三防科技布云朵沙发 / 2.5L 冷雾加湿器" oninput="Img2VidStudio.onNameInput(this.value)" />
          </div>

          <!-- TIER 2 (RECOMMENDED OPTIONAL): 商品卖点 & 要求 -->
          <div class="ds-block">
            <div class="ds-block-head">
              <label class="ds-block-lbl" for="i2vMinDetail">商品卖点 &amp; 要求 <span class="ds-opt-tag">选填</span></label>
              <button type="button" class="ds-white-btn" onclick="Img2VidStudio.aiWritePoints()" ${I2V.aiWriting ? 'disabled' : ''}>${I2V.aiWriting ? '识别中…' : 'AI 帮写'}</button>
            </div>
            <textarea id="i2vMinDetail" class="ds-soft-input ds-soft-ta" rows="4" maxlength="900" placeholder="留空由 AI 看图自动提炼；补充核心参数、适用场景或痛点，口播与卖点卡转化更高&#10;例：纳米三防科技布，咖啡一擦即净；高回弹云感深座深；宽 280cm 可拆洗" oninput="Img2VidStudio.onDetailInput(this.value)">${esc(I2V.productDetail)}</textarea>
            <div class="ds-char-cnt"><span id="i2vMinDetailLen">${I2V.productDetail.length}</span> / 900</div>
            <div id="i2vCompWarnSlot">${hits.length ? `
              <div class="ds-quiet-note err" style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:2px;">
                <span>检测到广告敏感词：${hits.map(h => esc(h.blocked_term)).join('、')}</span>
                <button type="button" class="ds-white-btn" onclick="Img2VidStudio.sanitizeDetail()">一键去敏</button>
              </div>` : ''}</div>
          </div>

          <!-- TIER 3 (COMMON DECISIONS): 输出清单（1 组平台分段 + 1 排双下拉，拒绝按钮堆叠） -->
          <div class="ds-block" style="gap:11px;">
            <span class="ds-block-lbl">输出规格</span>
            <div>
              <span class="i2v-sub-lbl">投放平台与画幅</span>
              <div class="i2v-platform-seg">
                ${wl.ratios.map(r => `
                  <button type="button" class="i2v-platform-btn ${I2V.ratio === r.id ? 'active' : ''}" onclick="Img2VidStudio.setField('ratio', '${esc(r.id)}')">${esc(r.label)}</button>`).join('')}
              </div>
            </div>
            <div class="i2v-spec-2col">
              <div>
                <label class="i2v-sub-lbl" for="i2vDurSel">视频时长（秒）</label>
                <select id="i2vDurSel" class="ds-soft-input" style="padding:8.5px 11px;" onchange="Img2VidStudio.setField('duration', Number(this.value))">
                  ${wl.durations.map(d => `<option value="${d}" ${I2V.duration === d ? 'selected' : ''}>${d} 秒</option>`).join('')}
                </select>
              </div>
              <div>
                <label class="i2v-sub-lbl" for="i2vLangSel">配音与字幕语言</label>
                <select id="i2vLangSel" class="ds-soft-input" style="padding:8.5px 11px;" onchange="Img2VidStudio.setField('language', this.value)">
                  ${wl.langs.map(l => `<option value="${esc(l.id)}" ${I2V.language === l.id ? 'selected' : ''}>${esc(l.label)}</option>`).join('')}
                </select>
              </div>
            </div>
          </div>

          <!-- TIER 4 (LOW-FREQUENCY DEFAULTS): 1-Line Collapsible 更多设置 -->
          <div class="ds-settings-quiet">
            <button type="button" class="ds-settings-toggle" onclick="Img2VidStudio.toggleMore()">
              <div>
                <div class="ds-block-lbl">更多设置</div>
                <div class="ds-settings-sum">${esc(moreSum)}</div>
              </div>
              <span class="ds-settings-act">${I2V.moreOpen ? '收起 ∧' : '展开 ∨'}</span>
            </button>
            ${I2V.moreOpen ? `
              <div class="ds-settings-drawer">
                <div>
                  <label class="ds-set-lbl">输出清晰度</label>
                  <select class="ds-soft-input" onchange="Img2VidStudio.setField('resolution', this.value)">
                    <option value="1080p" ${I2V.resolution === '1080p' ? 'selected' : ''}>1080p 高清（推荐）</option>
                    <option value="720p" ${I2V.resolution === '720p' ? 'selected' : ''}>720p 标清</option>
                  </select>
                </div>
                <div>
                  <label class="ds-set-lbl">屏幕字幕</label>
                  <select class="ds-soft-input" onchange="Img2VidStudio.setField('captionEnabled', this.value === '1')">
                    <option value="1" ${I2V.captionEnabled ? 'selected' : ''}>开启（贴底不遮图）</option>
                    <option value="0" ${!I2V.captionEnabled ? 'selected' : ''}>关闭字幕</option>
                  </select>
                </div>
                <div style="grid-column:1/-1;">
                  <label class="ds-set-lbl">自定义任务名称 <span class="ds-opt-tag">选填</span></label>
                  <input type="text" class="ds-soft-input" value="${esc(I2V.taskName)}" placeholder="留空自动按「商品名_图生视频」命名" oninput="Img2VidStudio.setText('taskName', this.value)" />
                </div>
              </div>` : ''}
          </div>
        </div>

        <!-- Sticky Quiet Submit Footer -->
        <div class="i2v-left-foot">
          <button type="button" id="i2vMinSubmitBtn" class="ds-dark-btn full" onclick="Img2VidStudio.submitCreateTask()" ${canSubmit ? '' : 'disabled'}>
            ${I2V.submitting ? '正在提交生成…' : '开始生成'}
          </button>
        </div>
      </aside>`;
  }

  function renderSetupRightCanvas() {
    const durBadge = fmtDurBadge(I2V.duration);
    const ratioMeta = RATIO_OPTIONS.find(r => r.id === I2V.ratio) || { short: I2V.ratio };
    const hasUpload = I2V.images.length > 0;

    // Top Before Strip: reacts cleanly to user's uploaded real product photos without collapsing the right canvas!
    const beforeHtml = hasUpload
      ? `
        <div class="i2v-before-bar">
          <div style="display:flex;gap:8px;flex-shrink:0;">
            ${I2V.images.slice(0, 3).map(im => `<img src="${im.url}" alt="" style="width:68px;height:68px;border-radius:10px;border:1px solid #e6e9ef;object-fit:cover;display:block;" />`).join('')}
          </div>
          <div style="min-width:0;">
            <div style="font-size:13.5px;font-weight:600;color:#0f172a;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
              <span id="i2vLiveTitleEl">${esc(I2V.productName.trim() || '已上传商品图')}</span>
              <span style="font-weight:500;color:#64748b;margin-left:6px;font-size:12px;">共 ${I2V.images.length} 张参考图</span>
            </div>
            <div style="font-size:12px;color:#64748b;margin-top:4px;line-height:1.5;">
              已锁定商品原貌 · 点击左侧「开始生成」后，将按 <b>${esc(ratioMeta.short)} · ${I2V.duration}秒 · ${esc(I2V.resolution)} · ${esc(I2V.language)}</b> 自动融图搭景并合成视频
            </div>
          </div>
        </div>`
      : `
        <div class="i2v-before-bar">
          <img class="i2v-before-thumb" src="/assets/design-showcase/set_input_white.jpg" alt="上传商品图" />
          <div>
            <div style="font-size:13.5px;font-weight:600;color:#1e293b;">上传 1 张商品白底图</div>
            <div style="font-size:12px;color:#94a3b8;margin-top:3px;">自动锁定产品外观、材质与比例，延展真实商业光影实景</div>
          </div>
        </div>`;

    // Bottom After Media: ALWAYS fills 100% of showcase card width cleanly across 16:9 / 9:16 / 1:1 (zero empty void!)
    let afterMediaHtml = '';
    if (I2V.ratio === '16:9') {
      afterMediaHtml = `
        <div class="i2v-hero-169">
          <img class="i2v-media-img" src="/assets/design-showcase/set_02_scene1.jpg" alt="亚马逊 16:9 示例" style="object-position:center 58%;" />
          <span class="i2v-chip-tl">亚马逊 16:9 示例</span>
          <span class="i2v-play-bl">${PLAY_SVG}</span>
          <span class="i2v-dur-br">${durBadge}</span>
        </div>`;
    } else if (I2V.ratio === '1:1') {
      afterMediaHtml = `
        <div class="i2v-grid-11">
          <div class="i2v-card-11">
            <img class="i2v-media-img" src="/assets/design-showcase/set_02_scene1.jpg" alt="场景主镜" />
            <span class="i2v-chip-tl">信息流 1:1 · 场景主镜</span>
            <span class="i2v-play-bl">${PLAY_SVG}</span>
          </div>
          <div class="i2v-card-11">
            <img class="i2v-media-img" src="/assets/design-showcase/set_03_scene2.jpg" alt="居家应用" />
            <span class="i2v-chip-tl">多场景运镜</span>
            <span class="i2v-dur-br">${durBadge}</span>
          </div>
        </div>`;
    } else {
      afterMediaHtml = `
        <div class="i2v-grid-916">
          <div class="i2v-card-916">
            <img class="i2v-media-img" src="/assets/design-showcase/set_02_scene1.jpg" alt="01 实景开场" />
            <span class="i2v-chip-tl">01 实景开场</span>
            <span class="i2v-play-bl">${PLAY_SVG}</span>
          </div>
          <div class="i2v-card-916">
            <img class="i2v-media-img" src="/assets/design-showcase/set_04_closeup.jpg" alt="02 材质特写" />
            <span class="i2v-chip-tl">02 材质特写</span>
          </div>
          <div class="i2v-card-916">
            <img class="i2v-media-img" src="/assets/design-showcase/set_03_scene2.jpg" alt="03 卖点收尾" />
            <span class="i2v-chip-tl">03 卖点收尾</span>
            <span class="i2v-dur-br">${durBadge}</span>
          </div>
        </div>`;
    }

    return `
      <section class="i2v-right-panel">
        <div class="i2v-right-head">
          <div>
            <div class="i2v-right-title">商品主图视频 <span class="i2v-sample-tag">${esc(ratioMeta.short)} · ${I2V.duration}秒</span></div>
            <div class="i2v-right-sub">上传商品图，自动生成符合亚马逊、TikTok 规范的高清商业商品视频，AI 锁形融图并同步自然配音。</div>
          </div>
        </div>

        <div class="i2v-showcase-card">
          ${beforeHtml}
          <div class="i2v-ai-divider"><span>AI 生成效果示意 ↓</span></div>
          ${afterMediaHtml}
        </div>
      </section>`;
  }

  function renderTaskSplitView() {
    const t = I2V.activeTask;
    if (!t) return renderSetupLeftForm() + renderSetupRightCanvas();
    const steps = t.steps || [];
    const stDef = [
      { key: 'i2v_scene_fusion', num: '1', label: 'AI 场景融图' },
      { key: 'i2v_storyboard_tts', num: '2', label: '分镜脚本与配音' },
      { key: 'i2v_video_gen', num: '3', label: '高清视频合成' },
    ];
    const stepState = (key) => {
      const hit = steps.find(s => s.step_key === key);
      if (!hit) return '';
      if (hit.status === 'succeeded') return 'done';
      if (hit.status === 'running') return 'active';
      if (hit.status === 'failed') return 'paused';
      return '';
    };
    const runningStep = steps.find(s => s.status === 'running');
    const runningLbl = runningStep ? runningStep.step_label : '排队准备中';

    const leftSummary = `
      <aside class="i2v-left-card">
        <div class="i2v-left-scroll">
          <div class="ds-block">
            <span class="ds-block-lbl">本任务商品</span>
            ${t.cover_url ? `<img src="${esc(t.cover_url)}" style="width:76px;height:76px;object-fit:cover;border-radius:10px;border:1px solid #eceef2;" />` : ''}
            <div style="font-size:14px;font-weight:700;color:#0f172a;margin-top:4px;">${esc(t.product_name || t.name)}</div>
            <div style="font-size:12px;color:#64748b;">${esc(t.spec_summary || '')}</div>
          </div>
          ${t.duration_sec ? `<div class="ds-quiet-note">已用时 ${Math.round(t.duration_sec)} 秒${t.creator_name ? ` · 创建人 ${esc(t.creator_name)}` : ''}</div>` : ''}
          ${t.status === 'failed' && t.error_message ? `<div class="ds-quiet-note err">${esc(t.error_message)}</div>` : ''}
        </div>
        <div class="i2v-left-foot" style="display:flex;flex-direction:column;gap:8px;">
          <button type="button" class="ds-dark-btn full" onclick="Img2VidStudio.makeAnotherFromTask()">用同商品再做一条</button>
          ${(t.status === 'queued' || t.status === 'running') ? `<button type="button" class="ds-ghost-btn" style="width:100%;" onclick="Img2VidStudio.cancelActiveTask()">取消任务</button>` : ''}
        </div>
      </aside>`;

    let stageContent = '';
    if (t.status === 'completed' && t.video) {
      stageContent = `
        <div style="display:flex;flex-direction:column;align-items:center;gap:16px;padding-top:6px;">
          <video controls playsinline src="${esc(t.video.url)}" poster="${esc(t.video.poster_url || '')}" style="max-width:100%;max-height:540px;border-radius:12px;background:#0f172a;box-shadow:0 12px 32px rgba(10,22,40,0.12);"></video>
          <div style="width:100%;display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;padding-top:14px;border-top:1px solid #f0f2f5;">
            <div style="font-size:12.5px;color:#64748b;">
              <b style="color:#0f172a;">${esc(t.video.name || t.name)}</b> · ${esc(t.video.spec_summary || t.spec_summary || '')}
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              <a class="ds-dark-btn sm" style="text-decoration:none;" href="${esc(t.video.url)}" download>下载高清 MP4</a>
              <button type="button" class="ds-white-btn" onclick="if(window.__flowaiOpenDiagModal)window.__flowaiOpenDiagModal('${t.id}')">不满意改一版</button>
              <button type="button" class="ds-ghost-btn" onclick="if(window.openVideoSub)window.openVideoSub('library')">成品视频库</button>
            </div>
          </div>
        </div>`;
    } else if (t.status === 'failed') {
      stageContent = `
        <div class="ds-center-wait">
          <div style="font-size:15px;font-weight:700;color:#be123c;">视频生成意外中断</div>
          <div class="ds-wait-s" style="max-width:460px;margin:8px auto 18px;">${esc(t.error_message || '临时网络或模型波动，已完成的上游融图已保留，断点重试不会重复计费')}</div>
          <button type="button" class="ds-dark-btn" onclick="Img2VidStudio.retryActiveTask()">断点重试</button>
        </div>`;
    } else if (t.status === 'cancelled') {
      stageContent = `
        <div class="ds-center-wait">
          <div class="ds-wait-t">任务已取消</div>
          <div class="ds-wait-s" style="margin-bottom:16px;">未执行步骤已中止，可随时重新发起</div>
          <button type="button" class="ds-dark-btn" onclick="Img2VidStudio.makeAnotherFromTask()">重新配置并生成</button>
        </div>`;
    } else {
      stageContent = `
        <div class="ds-center-wait">
          <span class="ds-spinner"></span>
          <div class="ds-wait-t">${esc(runningLbl)} · ${intProgress(t.progress)}%</div>
          <div class="ds-wait-s">AI 正在自动融图搭建商业场景、撰写配音并渲染 1080p 高清广告视频，预计 1–2 分钟</div>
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

  function intProgress(p) {
    return Math.max(5, Math.min(99, Math.round(Number(p || 8))));
  }

  function render() {
    const root = document.getElementById('img2vidStudioRoot');
    if (!root || !I2V.inited) return;
    const isTask = I2V.view === 'task';
    const bodyHtml = isTask
      ? renderTaskSplitView()
      : (renderSetupLeftForm() + renderSetupRightCanvas());
    root.innerHTML = `<div class="i2v-shell">${renderPageHead()}<div class="i2v-split${isTask ? ' is-task-view' : ''}">${bodyHtml}</div></div>`;
  }

  window.Img2VidStudio = {
    init,
    openTask,
    startNewTask,
    makeAnotherFromTask,
    addImagesFromExternal,
    uploadFiles,
    makePrimaryImage,
    removeImage,
    openLibPicker,
    setLibTab: (t) => { I2V.libTab = t; renderLibPicker(); },
    toggleLibAsset,
    applySku,
    aiWritePoints,
    sanitizeDetail,
    submitCreateTask,
    cancelActiveTask,
    retryActiveTask,
    openHistoryDrawer,
    setHistoryScope,
    stopPolling,
    pickShowcaseShot: (idx) => { I2V.showcaseShotIdx = idx; render(); },
    pickPreviewImg: (idx) => { I2V.previewImgIdx = idx; render(); },
    toggleSafeZone: () => { I2V.showSafeZone = !I2V.showSafeZone; render(); },
    toggleMore: () => { I2V.moreOpen = !I2V.moreOpen; render(); },
    setField: (k, v) => { I2V[k] = v; render(); },
    setText: (k, v) => { I2V[k] = v; },
    onNameInput: (v) => {
      I2V.productName = v;
      const btn = document.getElementById('i2vMinSubmitBtn');
      if (btn) btn.disabled = !(I2V.images.length >= 1 && I2V.productName.trim().length > 0 && !I2V.submitting);
      const tEl = document.getElementById('i2vLiveTitleEl');
      if (tEl) tEl.textContent = v.trim() || '已上传商品图';
    },
    onDetailInput: (v) => {
      I2V.productDetail = v;
      const cEl = document.getElementById('i2vMinDetailLen');
      if (cEl) cEl.textContent = String(v.length);
      const capEl = document.getElementById('i2vLiveCapEl');
      if (capEl) {
        const first = v.split(/[\n；;。]/).map(s => s.replace(/^[0-9一二三四]+[\.、\s]+/, '').trim()).find(Boolean);
        if (I2V.captionEnabled && first) {
          capEl.textContent = first.length > 34 ? first.slice(0, 34) + '…' : first;
          capEl.style.display = 'block';
        } else {
          capEl.style.display = 'none';
        }
      }
      const warnSlot = document.getElementById('i2vCompWarnSlot');
      if (warnSlot) {
        const hits = findComplianceHits(v);
        warnSlot.innerHTML = hits.length
          ? `<div class="ds-quiet-note err" style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:2px;"><span>检测到广告敏感词：${hits.map(h => esc(h.blocked_term)).join('、')}</span><button type="button" class="ds-white-btn" onclick="Img2VidStudio.sanitizeDetail()">一键去敏</button></div>`
          : '';
      }
    },
  };
})();
