/* ═══════════════════════════════════════════════════════════════════
   app.js — 界面逻辑
   ─────────────────────────────────────────────────────────────────
   约定：
   · 所有用户数据用 textContent 写入，绝不拼 innerHTML（防注入）
   · 每个数据区域都有 loading / empty / error / full 四态
   · 状态写入 URL hash，刷新/返回能回到原处
   ═══════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  const $  = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.prototype.slice.call((r || document).querySelectorAll(s));

  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };

  /* ── 状态 ──────────────────────────────────────────────────── */
  const S = {
    page: 'orders',
    filter: 'all',
    keyword: '',
    rows: [],
    groups: [],
    sel: -1,          // 键盘选中行
    selectMode: false,   // 批量选择模式
    selected: new Set(),
    loading: false,
    loadSeq: 0,
    error: null,
    theme: 'dark',
    settings: {},
  };

  const PAGE_META = {
    orders:     { title: '全部订单', showFilters: true },
    kilns:      { title: '窑口',     showFilters: false },
    products:   { title: '商品库',   showFilters: false },
    imports:    { title: '导入记录', showFilters: false },
    settings:   { title: '设置',     showFilters: false },
  };

  /* ── 主题 ──────────────────────────────────────────────────── */
  const systemDark = () =>
    !!(globalThis.matchMedia && globalThis.matchMedia('(prefers-color-scheme: dark)').matches);

  function applyTheme(mode) {
    S.theme = mode;
    const real = mode === 'system' ? (systemDark() ? 'dark' : 'light') : mode;
    document.documentElement.setAttribute('data-theme', real);
    $$('#theme-switch button').forEach(b =>
      b.classList.toggle('on', b.dataset.setTheme === mode));
    try { localStorage.setItem('fx.theme', mode); } catch (_) {}
    API.setTheme(real);   // 让 Python 侧同步标题栏颜色
  }

  function initTheme() {
    let saved = null;
    try { saved = localStorage.getItem('fx.theme'); } catch (_) {}
    applyTheme(saved || 'dark');
    // 后端的设置更可靠：WebView2 默认不清 storage 但也不保证，双保险
    API.getSettings().then(r => {
      if (r.ok && r.data && r.data.theme && r.data.theme !== S.theme) applyTheme(r.data.theme);
    });
    if (globalThis.matchMedia) {
      globalThis.matchMedia('(prefers-color-scheme: dark)')
        .addEventListener('change', () => { if (S.theme === 'system') applyTheme('system'); });
    }
  }

  /* ── Toast ─────────────────────────────────────────────────── */
  let toastTimer;
  function toast(msg, kind) {
    const box = $('#toasts');
    box.textContent = '';
    const t = el('div', 'toast' + (kind === 'warn' ? ' warn' : ''));
    t.appendChild(el('span', 'dot'));
    t.appendChild(el('span', null, msg));
    box.appendChild(t);
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { box.textContent = ''; }, 2600);
  }

  /* ── 数据加载 ──────────────────────────────────────────────── */
  async function load(page) {
    page = page || S.page;
    // 快速切页时，先发出去的请求可能后回来，拿旧数据糊掉当前页。
    // 每次 load 领一个序号，回来时对不上就直接丢弃。
    const seq = ++S.loadSeq;
    S.loading = true;
    S.error = null;
    render();

    if (page === 'orders') {
      const r = await API.orders(S.filter, S.keyword);
      if (seq !== S.loadSeq) return;
      S.loading = false;
      if (!r.ok) { S.error = r.error; S.rows = []; }
      else { S.rows = r.data.rows || []; S.counts = r.data.counts || {}; }
      render();
    } else if (page === 'kilns') {
      const r = await API.kilns();
      if (seq !== S.loadSeq) return;
      S.loading = false;
      if (!r.ok) { S.error = r.error; S.kilns = []; }
      else S.kilns = r.data || [];
      render();
    } else if (page === 'products') {
      const r = await API.products();
      if (seq !== S.loadSeq) return;
      S.loading = false;
      if (!r.ok) { S.error = r.error; S.rows = []; }
      else S.rows = r.data || [];
      render();
    } else if (page === 'imports') {
      const r = await API.imports();
      if (seq !== S.loadSeq) return;
      S.loading = false;
      if (!r.ok) { S.error = r.error; S.rows = []; }
      else S.rows = r.data || [];
      render();
    } else if (page === 'settings') {
      const r = await API.getSettings();
      if (seq !== S.loadSeq) return;
      S.loading = false;
      if (r.ok) S.settings = r.data || {};
      render();
    }
    refreshNav();
    updateSub();
  }

  function refreshNav() {
    const c = S.counts || {};
    $('#nav-orders').textContent = c.total != null ? c.total : '–';
    $('#nav-prod').textContent = (c.confirm || 0) + (c.producing || 0) || '–';
  }

  function updateSub() {
    const c = S.counts || {};
    if (S.page === 'orders') {
      const urgent = (c.confirm || 0) + (c.producing || 0);
      $('#page-sub').textContent = '共 ' + (c.total || S.rows.length) + ' 单'
        + (urgent ? '，其中 ' + urgent + ' 单待确认或待生产' : '') + '，按导入时间倒序';
    } else if (S.page === 'kilns') {
      const n = (S.kilns || []).length;
      $('#page-sub').textContent = n
        ? `${n} 个窑口，共 ${(S.kilns || []).reduce((a, k) => a + k.orders, 0)} 单`
        : '还没有订单，导入后会按商品名自动分出窑口';
    } else {
      $('#page-sub').textContent = '';
    }
  }

  /* ── 渲染 ──────────────────────────────────────────────────── */
  /* 顶部那三个按钮不是全局的：
     设置页不需要新建订单，商品库也不需要导入订单。
     主题切换是全局设置，永远留着。 */
  const HEAD_BTNS = {
    orders:   ['btn-new', 'btn-search', 'btn-import'],
    kilns:    ['btn-new', 'btn-search', 'btn-import'],
    products: ['btn-new', 'btn-search'],
    imports:  ['btn-import'],
    settings: [],
  };
  // 「新建」按钮在不同页是不同东西：订单 / 窑口 / 商品
  const NEW_LABEL = { orders: '新建订单', kilns: '新建窑口', products: '新建商品' };

  function renderHeadActions() {
    const allow = HEAD_BTNS[S.page] || [];
    ['btn-new', 'btn-search', 'btn-import'].forEach(id => {
      const b = document.getElementById(id);
      if (b) b.style.display = allow.includes(id) ? '' : 'none';
    });
    const nb = document.getElementById('btn-new');
    if (nb) {
      const t = NEW_LABEL[S.page] || '新建';
      const span = nb.querySelector('.lbl');
      if (span) span.textContent = t;
      else nb.textContent = t;
      nb.title = t;
    }
  }

  function renderTools() {
    const box = $('#tools-right');
    if (!box) return;
    box.textContent = '';
    if (S.page === 'products') {
      const purge = el('button', 'btn btn-quiet', '清理空商品');
      purge.id = 'btn-purge';
      purge.title = '删掉一笔订单都没有的商品';
      purge.addEventListener('click', purgeOrphans);
      box.appendChild(purge);
    }
    if (canSelect() && S.rows.length) {
      const b = el('button', 'btn btn-ghost', S.selectMode ? '取消选择' : '选择');
      b.addEventListener('click', S.selectMode ? exitSelect : enterSelect);
      box.appendChild(b);
    }
  }

  function render() {
    const meta = PAGE_META[S.page];
    $('#page-title').textContent = meta.title;
    $('#tools').style.display = meta.showFilters ? '' : 'none';
    renderHeadActions();
    renderTools();
    renderBulk();
    $$('.nav').forEach(b => b.classList.toggle('on', b.dataset.page === S.page));

    const list = $('#list');
    list.textContent = '';

    if (S.loading) return renderSkeleton(list);
    if (S.error) return renderError(list, S.error);

    if (S.page === 'orders') {
      if (!S.rows.length) return renderEmpty(list, S.keyword
        ? '没有找到「' + S.keyword + '」相关订单'
        : '还没有订单', S.keyword ? '换个关键词试试' : '导入一份 CSV 就能开始');
      renderFlat(list, S.rows);
    } else if (S.page === 'kilns') {
      if (!S.kilns || !S.kilns.length) {
        return renderEmpty(list, '还没有窑口', '导入订单后，会按商品名的第一段自动分出窑口');
      }
      renderKilns(list);
    } else if (S.page === 'products') {
      if (!S.rows.length) return renderEmpty(list, '商品库还是空的', '导入订单时会自动建立商品');
      renderProducts(list);
    } else if (S.page === 'imports') {
      if (!S.rows.length) return renderEmpty(list, '还没有导入记录', '每次导入都会留档');
      renderImports(list);
    } else if (S.page === 'settings') {
      renderSettings(list);
    }
  }

  function renderSkeleton(list) {
    for (let i = 0; i < 8; i++) {
      const r = el('div', 'skel');
      r.appendChild(el('i')); r.appendChild(el('i')); r.appendChild(el('i'));
      list.appendChild(r);
    }
  }

  function renderError(list, msg) {
    const box = el('div', 'err');
    box.appendChild(el('div', 't', '读取失败'));
    box.appendChild(el('div', 'd', msg || '未知错误'));
    const b = el('button', 'btn btn-ghost', '重试');
    b.style.marginTop = '10px';
    b.addEventListener('click', () => load());
    box.appendChild(b);
    list.appendChild(box);
  }

  function renderEmpty(list, title, desc) {
    const box = el('div', 'blank');
    box.appendChild(el('div', 't', title));
    if (desc) box.appendChild(el('div', 'd', desc));
    list.appendChild(box);
  }

  const fmtMoney = n => '¥' + Number(n || 0).toLocaleString('zh-CN');

  function rowEl(o, urgent) {
    const r = el('div', 'row' + (urgent ? ' urgent' : ''));
    r.dataset.id = o.id;

    // 选择模式下整行变成一个可勾选的条目，点哪都能选中
    if (S.selectMode) {
      const on = S.selected.has(o.id);
      r.classList.add('pickable');
      if (on) r.classList.add('picked');
      const tick = el('span', 'tick' + (on ? ' on' : ''));
      r.appendChild(tick);
      r.addEventListener('click', ev => {
        ev.stopPropagation();
        if (S.selected.has(o.id)) S.selected.delete(o.id);
        else S.selected.add(o.id);
        render();
      });
      // 选中时只显示内容，不显示行内操作，避免误点
      r.appendChild(el('div', 'cust', o.receiver_name || o.customer || '—'));
      const item = el('div', 'item');
      item.appendChild(el('div', 'g', o.goods_name || o.product_name || '未命名商品'));
      const m = el('div', 'm');
      if (o.spec) m.append(o.spec + '　');
      if (o.order_no) m.appendChild(el('i', null, o.order_no));
      item.appendChild(m);
      r.appendChild(item);
      r.appendChild(el('div', 'qty', '×' + (o.quantity || 1)));
      const st = el('div', 'state st-' + statusClass(o.status));
      st.appendChild(el('span', 'dot'));
      st.append(statusLabel(o.status));
      r.appendChild(st);
      r.appendChild(el('div', 'acts'));
      return r;
    }

    r.appendChild(el('div', 'cust', o.receiver_name || o.customer || '—'));

    const item = el('div', 'item');
    item.appendChild(el('div', 'g', o.goods_name || o.product_name || '未命名商品'));
    const m = el('div', 'm');
    if (o.spec) m.append(o.spec + '　');
    if (o.notes) m.append(o.notes + '　');
    const no = el('i', null, o.order_no || '');
    m.appendChild(no);
    item.appendChild(m);
    r.appendChild(item);

    r.appendChild(el('div', 'qty', '×' + (o.quantity || 1)));

    const st = el('div', 'state st-' + statusClass(o.status));
    st.appendChild(el('span', 'dot'));
    st.append(statusLabel(o.status));
    r.appendChild(st);

    const acts = el('div', 'acts');
    const primary = primaryAction(o);
    if (primary) {
      const b = el('button', 'act' + (urgent ? ' primary' : ''), primary.text);
      b.addEventListener('click', ev => { ev.stopPropagation(); primary.fn(o); });
      acts.appendChild(b);
    }
    const more = el('button', 'act ellipsis', '⋯');
    more.addEventListener('click', ev => { ev.stopPropagation(); openDrawer(o); });
    acts.appendChild(more);
    r.appendChild(acts);

    r.addEventListener('click', () => openDrawer(o));
    return r;
  }

  function statusClass(s) {
    return ({ confirm: 'wait', producing: 'prod', ready: 'ship',
              stored: 'hold', shipped: 'done', done: 'done' })[s] || 'hold';
  }
  function statusLabel(s) {
    return ({ confirm: '待确认延发', producing: '待生产', ready: '待发货',
              stored: '已挂账', shipped: '已发货', done: '已完成',
              pending: '待发货', completed: '已完成', cancelled: '已取消' })[s] || s || '—';
  }
  function primaryAction(o) {
    if (o.status === 'confirm')   return { text: '标记已同意', fn: x => setStatus(x, 'producing') };
    if (o.status === 'producing') return { text: '查看生产单', fn: x => {
      const kiln = String(x.goods_name || '').split('·')[0].trim();
      go('kilns');
      setTimeout(() => {
        const h = [...document.querySelectorAll('#list .group-head h2')]
          .find(n => n.textContent.trim() === kiln);
        if (h) h.closest('.group').scrollIntoView({ block: 'start', behavior: 'smooth' });
      }, 320);
    } };
    if (o.status === 'ready')     return { text: '去发货',    fn: x => setStatus(x, 'shipped') };
    if (o.status === 'shipped')   return { text: '标记完成',  fn: x => setStatus(x, 'done') };
    return null;
  }

  function renderFlat(list, rows) {
    const grp = el('div', 'group');
    const cols = el('div', 'cols' + (S.selectMode ? ' with-tick' : ''));
    const titles = ['客户', '商品', '数量', '状态', '操作'];
    if (S.selectMode) cols.appendChild(el('span', 'tickcol', ''));
    titles.forEach((t, i) => {
      cols.appendChild(el('span', i === 2 ? 'num' : (i === 4 ? 'act' : null), t));
    });
    grp.appendChild(cols);
    rows.forEach(o => grp.appendChild(rowEl(o, false)));
    list.appendChild(grp);
  }

  function renderKilns(list) {
    S.kilns.forEach(k => {
      const grp = el('div', 'group');
      const head = el('div', 'group-head');
      head.appendChild(el('h2', null, k.name));
      head.appendChild(el('span', 'cnt',
        k.products.length + ' 款 · 待生产 ' + k.pending + ' 件'));
      head.appendChild(el('span', 'hint', '累计 ' + k.orders + ' 单'));
      const btn = el('button', 'more', '导出生产单');
      btn.addEventListener('click', () => exportKiln(k));
      head.appendChild(btn);

      const wipe = el('button', 'more danger', '清空');
      wipe.title = '删掉这个窑口下的所有商品和订单';
      wipe.addEventListener('click', async () => {
        if (!wipe.dataset.armed) {
          wipe.dataset.armed = '1';
          wipe.textContent = '会删 ' + k.orders + ' 单，再点';
          setTimeout(() => { delete wipe.dataset.armed; wipe.textContent = '清空'; }, 4000);
          return;
        }
        delete wipe.dataset.armed;
        wipe.disabled = true;
        const r = await API.deleteKiln(k.name);
        if (!r.ok) { wipe.disabled = false; return toast(r.error || '清空失败', 'warn'); }
        toast('已清空 ' + k.name + '：' + r.data.products + ' 个商品，' + r.data.orders + ' 单');
        load();
      });
      head.appendChild(wipe);

      grp.appendChild(head);

      const cols = el('div', 'cols kcols');
      ['商品', '规格', '待生产', '累计'].forEach((t, i) => {
        cols.appendChild(el('span', i >= 2 ? 'num' : null, t));
      });
      grp.appendChild(cols);

      k.products.forEach(p => {
        const r = el('div', 'row krow');
        const item = el('div', 'item');
        item.appendChild(el('div', 'g', p.name));
        r.appendChild(item);
        r.appendChild(el('div', 'spec', p.specs.length ? p.specs.join(' / ') : '—'));
        r.appendChild(el('div', 'qty', p.pending ? p.pending + ' 件' : '—'));
        r.appendChild(el('div', 'qty', p.orders + ' 单'));
        r.style.cursor = 'default';
        grp.appendChild(r);
      });

      list.appendChild(grp);
    });
  }

  function renderProducts(list) {
    const grp = el('div', 'group');
    const cols = el('div', 'cols pcols' + (S.selectMode ? ' with-tick' : ''));
    if (S.selectMode) cols.appendChild(el('span', 'tickcol', ''));
    ['图', '商品', '单数', '操作'].forEach((t, i) =>
      cols.appendChild(el('span', i === 2 ? 'num' : (i === 3 ? 'act' : null), t)));
    grp.appendChild(cols);

    S.rows.forEach(p => {
      const picked = S.selected.has(p.id);
      const r = el('div', 'row prow' + (S.selectMode ? ' pickable' : ''));
      if (picked) r.classList.add('picked');
      r.style.cursor = S.selectMode ? 'pointer' : 'default';

      if (S.selectMode) {
        const tick = el('span', 'tick' + (picked ? ' on' : ''));
        r.appendChild(tick);
        r.addEventListener('click', () => {
          if (S.selected.has(p.id)) S.selected.delete(p.id);
          else S.selected.add(p.id);
          render();
        });
      }

      const cellImg = el('div', 'thumb-cell');
      if (p.thumb) {
        const img = el('img', 'thumb');
        img.src = p.thumb;
        img.alt = '';
        img.addEventListener('error', () => {
          cellImg.textContent = '';
          cellImg.appendChild(el('span', 'thumb ph', '无'));
        });
        cellImg.appendChild(img);
      } else {
        cellImg.appendChild(el('span', 'thumb ph', '无'));
      }
      r.appendChild(cellImg);

      const item = el('div', 'item');
      item.appendChild(el('div', 'g', p.name || '—'));
      item.appendChild(el('div', 'm', (p.kiln || '') + (p.notes ? '　' + p.notes : '')));
      r.appendChild(item);

      r.appendChild(el('div', 'qty', String(p.order_count || 0)));

      const acts = el('div', 'acts');
      if (!S.selectMode) {
        const edit = el('button', 'act', '编辑');
        edit.addEventListener('click', () => openProductEditor(p, p.kiln || ''));
        acts.appendChild(edit);

        const up = el('button', 'act', p.thumb ? '换图' : '上传');
        up.addEventListener('click', async () => {
          up.disabled = true;
          const pick = await API.pickImage();
          up.disabled = false;
          if (!pick.ok) return toast(pick.error || '没选文件', 'warn');
          const r2 = await API.applyLocalImage(p.id, pick.data.path);
          if (!r2.ok) return toast(r2.error || '保存失败', 'warn');
          toast('图已换好');
          load();
        });
        acts.appendChild(up);

        const del = el('button', 'act danger', '删除');
        del.addEventListener('click', async () => {
          const ids = p.ids && p.ids.length ? p.ids : [p.id];
          if (!del.dataset.armed) {
            del.dataset.armed = '1';
            del.classList.add('armed');
            // 只换两个字，不写长句子——按钮一长就撑破列宽，压住左边的「单数」
            del.textContent = '确认';
            del.title = p.order_count ? '会连带删掉这商品下的 ' + p.order_count + ' 单订单' : '删了就没了';
            if (p.order_count) toast('这个商品下面还有 ' + p.order_count + ' 单，删除会一并删掉', 'warn');
            setTimeout(() => {
              delete del.dataset.armed;
              del.classList.remove('armed');
              del.textContent = '删除';
              del.title = '';
            }, 4000);
            return;
          }
          delete del.dataset.armed;
          del.disabled = true;
          const r2 = await API.deleteProducts(ids);
          if (!r2.ok) { del.disabled = false; return toast(r2.error || '删除失败', 'warn'); }
          toast('删了 ' + r2.data.products + ' 个商品' +
                (r2.data.orders ? '，连带 ' + r2.data.orders + ' 单订单' : ''));
          load();
        });
        acts.appendChild(del);
      }
      r.appendChild(acts);

      grp.appendChild(r);
    });
    list.appendChild(grp);
  }

  function renderImports(list) {
    const grp = el('div', 'group');
    S.rows.forEach(it => {
      const r = el('div', 'row');
      r.appendChild(el('div', 'cust', it.created_at ? it.created_at.slice(5, 16) : '—'));
      const item = el('div', 'item');
      item.appendChild(el('div', 'g', it.filename || '导入'));
      item.appendChild(el('div', 'm', it.details || ''));
      r.appendChild(item);
      r.appendChild(el('div', 'qty', ''));
      r.appendChild(el('div', 'acts'));
      grp.appendChild(r);
    });
    list.appendChild(grp);
  }

  function renderSettings(list) {
    const wrap = el('div', 'group');
    const head = el('div', 'group-head');
    head.appendChild(el('h2', null, '外观'));
    wrap.appendChild(head);

    const r = el('div', 'row');
    r.style.cursor = 'default';
    r.appendChild(el('div', 'cust', '主题'));
    const item = el('div', 'item');
    item.appendChild(el('div', 'm', '深色适合长时间盯单；浅色适合打印核对'));
    r.appendChild(item);
    const sw = el('div', 'themeswitch');
    ['light', 'dark', 'system'].forEach(m => {
      const b = el('button', m === S.theme ? 'on' : '', { light: '浅色', dark: '深色', system: '系统' }[m]);
      b.addEventListener('click', () => applyTheme(m));
      sw.appendChild(b);
    });
    r.appendChild(el('div'));
    r.appendChild(sw);
    wrap.appendChild(r);

    // 数据存在哪 —— 本地模式下这句必须让用户看见
    const head2 = el('div', 'group-head');
    head2.appendChild(el('h2', null, '数据'));
    wrap.appendChild(head2);

    const r2 = el('div', 'row');
    r2.style.cursor = 'default';
    r2.appendChild(el('div', 'cust', '本地存储'));
    const it2 = el('div', 'item');
    it2.appendChild(el('div', 'g', S.settings.data_dir || 'data'));
    it2.appendChild(el('div', 'm',
      '每天启动自动备份一份，保留最近 7 天 · ' +
      (S.settings.db_size ? (S.settings.db_size / 1024).toFixed(0) + ' KB' : '还没有数据')));
    r2.appendChild(it2);
    r2.appendChild(el('div', 'qty', ''));
    const acts2 = el('div', 'acts');
    const openBtn = el('button', 'act', '打开文件夹');
    openBtn.addEventListener('click', () => API.openPath(S.settings.data_dir || ''));
    acts2.appendChild(openBtn);
    r2.appendChild(acts2);
    wrap.appendChild(r2);

    list.appendChild(wrap);
  }

  /* ── 交互 ──────────────────────────────────────────────────── */
  async function setStatus(o, status) {
    const prev = o.status;
    o.status = status;           // 乐观更新
    render();
    const r = await API.setStatus(o.id, status);
    if (!r.ok) {
      o.status = prev;
      render();
      toast(r.error || '更新失败', 'warn');
      return;
    }
    toast('已更新为「' + statusLabel(status) + '」');
    load();
  }

  /* ── 批量选择 ─────────────────────────────────────────────── */
  function canSelect() {
    return S.page === 'orders' || S.page === 'products';
  }

  function enterSelect() {
    S.selectMode = true;
    S.selected.clear();
    render();
  }

  function exitSelect() {
    S.selectMode = false;
    S.selected.clear();
    render();
  }

  function renderBulk() {
    const bar = $('#bulkbar');
    if (!bar) return;
    const on = S.selectMode && canSelect() && S.rows.length > 0;
    // 直接控 display：hidden 属性会被 .bulkbar{display:flex} 压掉
    bar.hidden = !on;
    bar.style.display = on ? 'flex' : 'none';
    if (!on) return;
    const n = S.selected.size;
    $('#bulk-count').textContent = n ? '已选 ' + n + ' 项' : '点一行来选';
    $('#bulk-del').disabled = n === 0;
  }

  function pickedRows() {
    if (S.page === 'products') return S.rows.filter(p => S.selected.has(p.id));
    return S.rows.filter(o => S.selected.has(o.id));
  }

  function toggleSelectAll() {
    if (S.selected.size >= S.rows.length) S.selected.clear();
    else S.rows.forEach(r => S.selected.add(r.id));
    render();
  }

  let bulkArmed = false;

  async function bulkDelete() {
    const picked = pickedRows();
    if (!picked.length) return toast('先选几项', 'warn');
    const btn = $('#bulk-del');

    if (S.page === 'orders') {
      const ids = picked.map(o => o.id);
      if (!bulkArmed) {
        bulkArmed = true;
        btn.textContent = '确认删除 ' + ids.length + ' 单';
        setTimeout(() => { bulkArmed = false; btn.textContent = '删除'; }, 3000);
        return;
      }
      bulkArmed = false;
      btn.textContent = '删除';
      const r = await API.deleteOrders(ids);
      if (!r.ok) return toast(r.error || '删除失败', 'warn');
      toast('已删除 ' + r.data.deleted + ' 单');
      exitSelect();
      load();
      return;
    }

    // 商品库：同名商品可能对应多条记录，展开成全部 id
    const ids = picked.flatMap(p => (p.ids && p.ids.length ? p.ids : [p.id]));
    const alsoOrders = picked.reduce((a, p) => a + (p.order_count || 0), 0);
    if (!bulkArmed) {
      bulkArmed = true;
      btn.textContent = alsoOrders
        ? '会连带删 ' + alsoOrders + ' 单，再点确认'
        : '确认删 ' + picked.length + ' 个商品？';
      setTimeout(() => { bulkArmed = false; btn.textContent = '删除'; }, 4000);
      return;
    }
    bulkArmed = false;
    btn.textContent = '删除';
    const r = await API.deleteProducts(ids);
    if (!r.ok) return toast(r.error || '删除失败', 'warn');
    toast('删了 ' + r.data.products + ' 个商品' +
          (r.data.orders ? '，连带 ' + r.data.orders + ' 单订单' : ''));
    exitSelect();
    load();
  }

  async function purgeOrphans() {
    const b = $('#btn-purge');
    if (b && !b.dataset.armed) {
      b.dataset.armed = '1';
      const t = b.textContent;
      b.textContent = '再点一次确认';
      setTimeout(() => { delete b.dataset.armed; if (b) b.textContent = t; }, 3000);
      return;
    }
    if (b) delete b.dataset.armed;
    const r = await API.purgeOrphans();
    if (!r.ok) return toast(r.error || '清理失败', 'warn');
    toast(r.data.removed ? '清掉了 ' + r.data.removed + ' 个空商品' : '没有可清理的商品');
    load();
  }

  function go(page) {
    if (!PAGE_META[page]) page = 'orders';   // 防呆：跳不存在的页面会让 render 崩
    S.page = page;
    S.sel = -1;
    exitSelect();
    location.hash = page;
    load(page);
  }

  function openDrawer(o) {
    $('#drawer-title').textContent = '订单 ' + (o.order_no || '');
    const body = $('#drawer-body');
    body.textContent = '';

    const dl = el('dl', 'kv');
    const add = (k, v) => {
      dl.appendChild(el('dt', null, k));
      const has = v !== null && v !== undefined && String(v).trim() !== '';
      dl.appendChild(el('dd', has ? null : 'empty', has ? String(v) : '未填写'));
    };
    add('客户', o.receiver_name || o.customer);
    add('电话', o.receiver_phone);
    add('地址', o.receiver_addr);
    add('商品', o.goods_name || o.product_name);
    add('规格', o.spec);
    add('数量', '×' + (o.quantity || 1));
    add('金额', o.amount ? fmtMoney(o.amount) : '—');
    add('类型', ({ presale: '预售', stored: '预存', normal: '现货' })[o.order_type] || '现货');
    add('状态', statusLabel(o.status));
    add('备注', o.notes);
    add('下单时间', o.created_at);
    body.appendChild(dl);

    const foot = $('#drawer-foot');
    foot.textContent = '';

    // 危险操作靠左、独立、默认安静（hover 才红），离关闭按钮和主操作都远
    const del = el('button', 'btn btn-quiet danger', '删除');
    let armed = false;
    del.addEventListener('click', async () => {
      if (!armed) {
        armed = true;
        del.textContent = '确认删除？';
        setTimeout(() => { armed = false; del.textContent = '删除'; }, 2600);
        return;
      }
      const r = await API.deleteOrder(o.id);
      if (!r.ok) return toast(r.error || '删除失败', 'warn');
      closeDrawer();
      toast('已删除');
      load();
    });
    foot.appendChild(del);

    // 右侧：次要操作在左，主操作在最右（表单底栏的惯例）
    foot.appendChild(el('div', 'sp'));
    const edit = el('button', 'btn btn-ghost', '编辑');
    edit.addEventListener('click', () => openOrderEditor(o));
    foot.appendChild(edit);
    const primary = primaryAction(o);
    if (primary) {
      const b = el('button', 'btn btn-primary', primary.text);
      b.addEventListener('click', () => { closeDrawer(); primary.fn(o); });
      foot.appendChild(b);
    }

    openDrawerShell();
  }

  function openDrawerShell() {
    $('#scrim').classList.add('on');
    $('#drawer').classList.add('on');
    $('#drawer').setAttribute('aria-hidden', 'false');
  }

  /* ── 订单表单（新建 / 编辑共用） ─────────────────────────── */
  async function openOrderEditor(order, draft) {
    const isNew = !order;
    const o = Object.assign({ status: 'ready', order_type: 'normal', quantity: 1 },
                            draft || {}, order || {});
    $('#drawer-title').textContent = isNew ? '新建订单' : '编辑订单';

    // ① 窑口 → ② 商品 → ③ 订单信息：先把窑口和商品读出来，后面的下拉才有内容
    let brands = [];
    let allProducts = [];
    try {
      const br = await API.brands();
      if (br.ok) brands = br.data || [];
      const pr = await API.products();
      if (pr.ok) allProducts = pr.data || [];
    } catch (_) {}

    const body = $('#drawer-body');
    body.textContent = '';
    const form = el('div', 'form');

    const field = (label, key, opts) => {
      opts = opts || {};
      const wrap = el('label', opts.full ? 'full' : null);
      const cap = el('span', null, label);
      if (opts.required) {
        const star = el('i', 'req', ' *');
        cap.appendChild(star);
      }
      wrap.appendChild(cap);
      let input;
      if (opts.type === 'select') {
        input = el('select');
        opts.options.forEach(([v, t]) => {
          const op = el('option', null, t);
          op.value = v;
          input.appendChild(op);
        });
        input.value = o[key] != null ? o[key] : opts.options[0][0];
      } else if (opts.type === 'textarea') {
        input = el('textarea');
        input.rows = opts.rows || 3;
        input.value = o[key] || '';
      } else {
        input = el('input');
        input.type = opts.type || 'text';
        input.value = o[key] != null ? o[key] : (opts.default || '');
        if (opts.placeholder) input.placeholder = opts.placeholder;
        if (opts.list) input.setAttribute('list', opts.list);
        if (opts.money) {
          const box = el('div', 'money');
          box.appendChild(el('span', null, '¥'));
          box.appendChild(input);
          input.dataset.key = key;
          wrap.appendChild(box);
          form.appendChild(wrap);
          return input;
        }
      }
      input.dataset.key = key;
      wrap.appendChild(input);
      form.appendChild(wrap);
      return input;
    };

    /* ── 第 1 步：窑口 ───────────────────────────────────── */
    const kiloWrap = el('label', 'full');
    kiloWrap.appendChild(el('span', null, '① 窑口'));
    const kiloRow = el('div', 'pick-row');
    const kiloSel = el('select');
    kiloRow.appendChild(kiloSel);
    const kilAdd = el('button', 'btn btn-quiet mini', '＋ 新建窑口');
    kiloRow.appendChild(kilAdd);
    kiloWrap.appendChild(kiloRow);
    form.appendChild(kiloWrap);

    /* ── 第 2 步：商品（带图片预览）──────────────────────── */
    const goodsWrap = el('label', 'full');
    goodsWrap.appendChild(el('span', null, '② 商品'));
    const goodsRow = el('div', 'pick-row');
    const goodsSel = el('select');
    goodsRow.appendChild(goodsSel);
    const goodsAdd = el('button', 'btn btn-quiet mini', '＋ 新建商品');
    goodsRow.appendChild(goodsAdd);
    goodsWrap.appendChild(goodsRow);
    const goodsPrev = el('div', 'pick-preview');
    goodsWrap.appendChild(goodsPrev);
    form.appendChild(goodsWrap);

    let curBrand = o.brand || '';
    let curProductId = '';

    function fillBrands() {
      kiloSel.textContent = '';
      brands.forEach(b => {
        const op = el('option', null, b.name + (b.products ? '（' + b.products + ' 款）' : ''));
        op.value = b.name;
        kiloSel.appendChild(op);
      });
      if (!brands.length) {
        const op = el('option', null, '还没有窑口，点右边新建');
        op.value = '';
        kiloSel.appendChild(op);
      }
      kiloSel.value = brands.some(b => b.name === curBrand) ? curBrand : (brands[0] || {}).name || '';
      curBrand = kiloSel.value;
    }

    function productsOf(name) {
      return allProducts.filter(p => (p.kiln || '') === name);
    }

    function fillGoods(preferId) {
      const list = productsOf(curBrand);
      goodsSel.textContent = '';
      list.forEach(p => {
        const op = el('option', null, p.name + (p.order_count ? '　已有 ' + p.order_count + ' 单' : ''));
        op.value = String(p.id);
        goodsSel.appendChild(op);
      });
      if (!list.length) {
        const op = el('option', null, '这个窑口还没有商品，点右边新建');
        op.value = '';
        goodsSel.appendChild(op);
      }
      const want = preferId || curProductId;
      goodsSel.value = list.some(p => String(p.id) === String(want))
        ? String(want) : (list[0] ? String(list[0].id) : '');
      curProductId = goodsSel.value;
      showPreview();
    }

    function showPreview() {
      goodsPrev.textContent = '';
      const p = allProducts.find(x => String(x.id) === String(curProductId));
      if (!p) return;
      if (p.thumb) {
        const img = el('img');
        img.src = p.thumb;
        img.alt = '';
        goodsPrev.appendChild(img);
      }
      const meta = el('span', 'pick-meta',
        (p.notes ? p.notes : '') + (p.image_path ? '' : '　（还没有图片，去商品库上传）'));
      goodsPrev.appendChild(meta);
    }

    fillBrands();
    fillGoods(o.product_id);

    kiloSel.addEventListener('change', () => {
      curBrand = kiloSel.value;
      fillGoods(null);
    });
    goodsSel.addEventListener('change', () => {
      curProductId = goodsSel.value;
      showPreview();
    });
    kilAdd.addEventListener('click', async () => {
      // 用抽屉建窑口，不用 window.prompt（WebView2 里 prompt 不可用）
      const draft = {};
      form.querySelectorAll('[data-key]').forEach(inp => { draft[inp.dataset.key] = inp.value; });
      draft.product_id = curProductId;
      openKilnEditor(null, (id, name) => {
        brands.push({ id, name, products: 0 });
        curBrand = name;
        draft.brand = name;
        openOrderEditor(order, draft);
      });
    });
    goodsAdd.addEventListener('click', async () => {
      if (!curBrand) return toast('先在左边选或新建一个窑口', 'warn');
      // 先把已填的订单内容存下来，建完商品再原样填回去
      const draft = {};
      form.querySelectorAll('[data-key]').forEach(inp => { draft[inp.dataset.key] = inp.value; });
      draft.product_id = curProductId;
      await openProductEditor(null, curBrand, async newId => {
        const pr = await API.products();
        allProducts = pr.ok ? pr.data || [] : allProducts;
        closeDrawer();
        draft.product_id = newId;
        openOrderEditor(order, draft);
      });
    });

    field('客户', 'receiver_name', { placeholder: '收货人', required: true });
    field('电话', 'receiver_phone', { placeholder: '手机号' });
    field('规格', 'spec', { placeholder: '如 110ml / 32cm' });
    field('数量', 'quantity', { type: 'number', default: 1 });
    field('订单号', 'order_no', { placeholder: '可留空，批量导入时才有' });
    field('金额', 'amount', { type: 'number', placeholder: '0', money: true });
    field('类型', 'order_type', {
      type: 'select',
      options: [['normal', '现货'], ['presale', '预售'], ['stored', '预存']],
    });
    field('状态', 'status', {
      type: 'select',
      options: [['ready', '待发货'], ['confirm', '待确认延发'], ['producing', '待生产'],
                ['stored', '已挂账'], ['shipped', '已发货'], ['done', '已完成']],
    });
    field('地址', 'receiver_addr', { full: true, type: 'textarea', rows: 2, placeholder: '收货地址' });
    const noteInput = field('备注', 'notes', {
      full: true, type: 'textarea',
      placeholder: '写「预售」会自动转生产，写「预存」会挂账',
    });

    // 备注里的关键词自动带出类型与状态，省得她自己判断
    const typeSel = form.querySelector('[data-key="order_type"]');
    const statusSel = form.querySelector('[data-key="status"]');
    noteInput.addEventListener('input', () => {
      const v = noteInput.value;
      if (v.includes('预存')) {
        typeSel.value = 'stored';
        statusSel.value = 'stored';
      } else if (v.includes('预售')) {
        typeSel.value = 'presale';
        if (statusSel.value === 'ready') statusSel.value = 'confirm';
      }
    });

    body.appendChild(form);

    const foot = $('#drawer-foot');
    foot.textContent = '';

    const save = el('button', 'btn btn-primary', isNew ? '保存订单' : '保存修改');
    save.addEventListener('click', async () => {
      const data = isNew ? {} : { id: o.id };
      form.querySelectorAll('[data-key]').forEach(inp => {
        data[inp.dataset.key] = inp.value;
      });
      if (!data.receiver_name || !String(data.receiver_name).trim()) {
        return toast('客户名字还没填', 'warn');
      }
      if (!curProductId) {
        return toast('先选一个商品，没有就点「＋ 新建商品」', 'warn');
      }
      const prod = allProducts.find(x => String(x.id) === String(curProductId));
      data.product_id = Number(curProductId);
      data.goods_name = prod ? prod.name : '';
      save.disabled = true;
      save.textContent = '保存中…';
      const r = await API.saveOrder(data);
      save.disabled = false;
      save.textContent = isNew ? '保存订单' : '保存修改';
      if (!r.ok) return toast(r.error || '保存失败', 'warn');
      closeDrawer();
      toast(isNew ? '已新建订单' : '已保存');
      load();
    });
    foot.appendChild(save);

    const cancel = el('button', 'btn btn-quiet', '取消');
    cancel.addEventListener('click', () => (order ? openDrawer(order) : closeDrawer()));
    foot.appendChild(cancel);

    openDrawerShell();
  }

  /* ── 新建 / 编辑窑口 ─────────────────────────────────────── */
  function openKilnEditor(kiln, onSaved) {
    const k = kiln || { name: '' };
    $('#drawer-title').textContent = kiln ? '编辑窑口' : '新建窑口';
    const body = $('#drawer-body');
    body.textContent = '';
    const form = el('div', 'form');

    const wrap = el('label', 'full');
    wrap.appendChild(el('span', null, '窑口名称'));
    const input = el('input');
    input.value = k.name || '';
    input.placeholder = '如 玉柏 / 云山片玉 / 三方器合';
    wrap.appendChild(input);
    form.appendChild(wrap);

    const tip = el('label', 'full');
    tip.appendChild(el('span', 'pick-meta',
      '窑口建好后，商品和订单都挂在它下面，生产单也按窑口出。'));
    form.appendChild(tip);
    body.appendChild(form);

    const foot = $('#drawer-foot');
    foot.textContent = '';
    const save = el('button', 'btn btn-primary', kiln ? '保存' : '建好这个窑口');
    save.addEventListener('click', async () => {
      const name = input.value.trim();
      if (!name) return toast('窑口名还没填', 'warn');
      save.disabled = true;
      const r = await API.saveBrand({ id: kiln ? (kiln.brand_id || kiln.id) : undefined, name });
      save.disabled = false;
      if (!r.ok) return toast(r.error || '保存失败', 'warn');
      closeDrawer();
      toast(kiln ? '已保存' : '窑口已建好');
      if (onSaved) onSaved(r.data.id, name); else load();
    });
    foot.appendChild(save);

    const cancel = el('button', 'btn btn-quiet', '取消');
    cancel.addEventListener('click', closeDrawer);
    foot.appendChild(cancel);
    openDrawerShell();
  }

  /* ── 新建 / 编辑商品（① 选窑口 ② 填名称/价格 ③ 传图片）──── */
  async function openProductEditor(product, presetBrand, onSaved) {
    const isNew = !product;
    $('#drawer-title').textContent = isNew ? '新建商品' : '编辑商品';
    let brands = [];
    try { const br = await API.brands(); if (br.ok) brands = br.data || []; } catch (_) {}
    let imagePath = product ? (product.image_path || '') : '';

    const body = $('#drawer-body');
    body.textContent = '';
    const form = el('div', 'form');

    // ① 窑口
    const bWrap = el('label', 'full');
    bWrap.appendChild(el('span', null, '① 窑口'));
    const bRow = el('div', 'pick-row');
    const bSel = el('select');
    brands.forEach(b => {
      const op = el('option', null, b.name);
      op.value = b.name;
      bSel.appendChild(op);
    });
    if (!brands.length) {
      const op = el('option', null, '还没有窑口，先新建一个');
      op.value = '';
      bSel.appendChild(op);
    }
    const bAdd = el('button', 'btn btn-quiet mini', '＋ 新建窑口');
    bRow.appendChild(bSel);
    bRow.appendChild(bAdd);
    bWrap.appendChild(bRow);
    form.appendChild(bWrap);
    if (presetBrand) bSel.value = presetBrand;
    else if (product && product.kiln) bSel.value = product.kiln;

    // ② 商品信息
    const nWrap = el('label', 'full');
    nWrap.appendChild(el('span', null, '② 商品名称'));
    const nInput = el('input');
    nInput.value = product ? (product.name || '') : '';
    nInput.placeholder = '如 青花缠枝莲盖碗';
    nWrap.appendChild(nInput);
    form.appendChild(nWrap);

    const pWrap = el('label');
    pWrap.appendChild(el('span', null, '单价'));
    const pBox = el('div', 'money');
    pBox.appendChild(el('span', null, '¥'));
    const pInput = el('input');
    pInput.type = 'number';
    pInput.placeholder = '0';
    pBox.appendChild(pInput);
    pWrap.appendChild(pBox);
    form.appendChild(pWrap);

    const sWrap = el('label');
    sWrap.appendChild(el('span', null, '规格 / 备注'));
    const sInput = el('input');
    sInput.placeholder = '如 110ml / 32cm';
    if (product && product.notes) sInput.value = product.notes;
    sWrap.appendChild(sInput);
    form.appendChild(sWrap);

    // ③ 图片
    const iWrap = el('label', 'full');
    iWrap.appendChild(el('span', null, '③ 商品图片'));
    const iRow = el('div', 'pick-row');
    const iBtn = el('button', 'btn btn-quiet mini', imagePath ? '换一张图片' : '选择图片');
    const iState = el('span', 'pick-meta', imagePath ? '已选好图片' : '还没选图片');
    iRow.appendChild(iBtn);
    iRow.appendChild(iState);
    iWrap.appendChild(iRow);
    form.appendChild(iWrap);
    iBtn.addEventListener('click', async () => {
      iBtn.disabled = true;
      const pick = await API.pickImage();
      iBtn.disabled = false;
      if (!pick.ok) return toast(pick.error || '没选文件', 'warn');
      imagePath = pick.data.path;
      iState.textContent = '已选好图片';
      iBtn.textContent = '换一张图片';
    });

    bAdd.addEventListener('click', () => {
      openKilnEditor(null, (id, name) => {
        bSel.appendChild(Object.assign(el('option', null, name), { value: name }));
        bSel.value = name;
        openProductEditor(product, name, onSaved);   // 回到商品表单
      });
    });

    body.appendChild(form);

    const foot = $('#drawer-foot');
    foot.textContent = '';
    const save = el('button', 'btn btn-primary', isNew ? '保存商品' : '保存修改');
    save.addEventListener('click', async () => {
      const name = nInput.value.trim();
      if (!name) return toast('商品名还没填', 'warn');
      if (!bSel.value) return toast('先选一个窑口', 'warn');
      save.disabled = true;
      const payload = {
        id: product ? product.id : undefined,
        brand_name: bSel.value,
        name,
        price: pInput.value || 0,
        notes: sInput.value.trim(),
        image_path: imagePath,
      };
      const r = await API.saveProduct(payload);
      save.disabled = false;
      if (!r.ok) return toast(r.error || '保存失败', 'warn');
      toast(isNew ? '商品已建好' : '已保存');
      if (onSaved) { await onSaved(r.data.id); return; }
      closeDrawer();
      load();
    });
    foot.appendChild(save);

    const cancel = el('button', 'btn btn-quiet', '取消');
    cancel.addEventListener('click', closeDrawer);
    foot.appendChild(cancel);
    openDrawerShell();
  }

  function closeDrawer() {
    $$('#drawer-head .tmp').forEach(n => n.remove());
    $('#scrim').classList.remove('on');
    $('#drawer').classList.remove('on');
    $('#drawer').setAttribute('aria-hidden', 'true');
  }

  async function exportKiln(k) {
    toast('正在生成生产单…');
    const r = await API.exportProduction({ kiln: k.name });
    if (!r.ok) return toast(r.error || '导出失败', 'warn');
    toast('已导出 ' + (r.data.count || 0) + ' 款，正在打开…');
    if (r.data.path) API.openPath(r.data.path);
  }

  /* ── 命令面板 ──────────────────────────────────────────────── */
  let cmdIndex = -1;
  function openCmd() {
    $('#cmd').classList.add('on');
    const inp = $('#cmd-input');
    inp.value = S.keyword || '';
    inp.focus();
    cmdSearch('');
  }
  function closeCmd() {
    $('#cmd').classList.remove('on');
    cmdIndex = -1;
  }
  async function cmdSearch(kw) {
    const box = $('#cmd-list');
    box.textContent = '';
    if (!kw) {
      const hint = el('div', 'cmd-item', '输入关键词搜索订单、客户、商品');
      hint.style.color = 'var(--ink-4)';
      box.appendChild(hint);
      return;
    }
    const r = await API.orders('all', kw);
    if (!r.ok) return;
    const rows = (r.data.rows || []).slice(0, 8);
    if (!rows.length) {
      box.appendChild(el('div', 'cmd-item', '没有匹配结果'));
      return;
    }
    rows.forEach(o => {
      const it = el('div', 'cmd-item');
      it.appendChild(el('span', null, (o.receiver_name || '') + '　' + (o.goods_name || '')));
      it.appendChild(el('span', 'k', o.order_no || ''));
      it.addEventListener('click', () => { closeCmd(); openDrawer(o); });
      box.appendChild(it);
    });
  }

  /* ── 键盘 ──────────────────────────────────────────────────── */
  function bindKeys() {
    document.addEventListener('keydown', e => {
      const inField = /^(INPUT|TEXTAREA)$/.test(document.activeElement.tagName);

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault(); openCmd(); return;
      }
      if (e.key === 'Escape') {
        if ($('#cmd').classList.contains('on')) return closeCmd();
        if ($('#drawer').classList.contains('on')) return closeDrawer();
        return;
      }
      if (inField) return;

      const rows = $$('#list .row');
      if (!rows.length) return;

      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        S.sel = Math.max(0, Math.min(rows.length - 1,
          S.sel + (e.key === 'ArrowDown' ? 1 : -1)));
        rows.forEach((r, i) => r.setAttribute('aria-selected', i === S.sel));
        rows[S.sel].scrollIntoView({ block: 'nearest' });
      } else if (e.key === 'Enter' && S.sel >= 0) {
        e.preventDefault();
        rows[S.sel].click();
      }
    });
  }

  /* ── 启动 ──────────────────────────────────────────────────── */
  function bindChrome() {
    $$('.nav').forEach(b =>
      b.addEventListener('click', () => go(b.dataset.page)));

    $$('#theme-switch button').forEach(b =>
      b.addEventListener('click', () => applyTheme(b.dataset.setTheme)));

    $('#filters').addEventListener('click', e => {
      const b = e.target.closest('button');
      if (!b) return;
      S.filter = b.dataset.filter;
      $$('#filters button').forEach(x => x.classList.toggle('on', x === b));
      load();
    });

    $('#bulk-all').addEventListener('click', toggleSelectAll);
    $('#bulk-del').addEventListener('click', bulkDelete);
    $('#bulk-cancel').addEventListener('click', exitSelect);

    $('#btn-search').addEventListener('click', openCmd);
    $('#btn-new').addEventListener('click', () => {
      if (S.page === 'kilns') return openKilnEditor(null);
      if (S.page === 'products') return openProductEditor(null, '');
      openOrderEditor(null);
    });
    $('#scrim').addEventListener('click', closeDrawer);
    $('#drawer-close').addEventListener('click', closeDrawer);
    $('#btn-import').addEventListener('click', async () => {
      toast('请选择要导入的 CSV 文件…');
      const r = await API.importCsv();
      if (!r.ok) return toast(r.error || '导入取消', 'warn');
      const d = r.data || {};
      let msg = '导入完成：新增 ' + (d.added || 0) + ' 单';
      if (d.dup) msg += '，跳过重复 ' + d.dup;
      if (d.ai_used && d.ai_fields && d.ai_fields.length) {
        msg += '　AI 认出了 ' + d.ai_fields.length + ' 个列名';
      }
      toast(msg);
      load();
    });

    $('#cmd-input').addEventListener('input', e => cmdSearch(e.target.value.trim()));
    $('#cmd-input').addEventListener('keydown', e => {
      if (e.key === 'Enter') {
        const first = $('#cmd-list .cmd-item');
        if (first) first.click();
      }
    });
    document.addEventListener('click', e => {
      if (!e.target.closest('#cmd') && !e.target.closest('#btn-search')) closeCmd();
    });

    $$('#theme-switch button').forEach(b => b.addEventListener('click', closeCmd));
  }

  function start() {
    if (globalThis.BRAND_LOGO) {
      const m = document.getElementById('brand-mark');
      if (m) m.src = globalThis.BRAND_LOGO;
    }
    document.getElementById('list').style.paddingBottom = '28px';
    initTheme();
    bindChrome();
    bindKeys();
    const hash = (location.hash || '').replace('#', '');
    S.page = PAGE_META[hash] ? hash : 'orders';
    load(S.page);
    waitBridge(40);   // pywebviewready 不保证触发，自己轮询更可靠
  }

  /* 桥接就绪后必须重载一次：否则首屏可能停在 mock 假数据上。
     pywebview 注入窗口对象和注入 api 方法之间有时间差，所以用 summary()
     探一次真，确认后端真的答得上话再加载。 */
  async function waitBridge(tries) {
    const t = document.getElementById('sync-state');
    if (API.ready()) {
      const probe = await API.summary();
      if (probe.ok) {
        if (t) t.textContent = '已同步';
        load(S.page);
        return;
      }
    }
    if (tries <= 0) {
      if (t) t.textContent = '未连接后端（预览模式）';
      return;
    }
    setTimeout(() => waitBridge(tries - 1), 150);
  }

  if (document.readyState === 'loading')
    document.addEventListener('DOMContentLoaded', start);
  else start();

  // pywebview 注入较晚：桥接可用后重载一次数据
  document.addEventListener('pywebviewready', () => load(S.page));

  // 调试出口：本地桌面应用不会被外部脚本注入，暴露给 DevTools 用于排查和自动化测试
  window.__app = { S, API, go, load, render };
})();
