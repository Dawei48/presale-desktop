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
    page: 'home',   // 一打开先看今天要干什么，不是先看列表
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
    team: [],
    logs: [],
    me: {},
  };

  // 权限：界面隐藏按钮只是礼貌，真正的拦截在后端 _admin_only
  const isAdmin = () => !!(S.me && S.me.is_admin);

  const PAGE_META = {
    home:       { title: '今天',     showFilters: false },
    search:     { title: '搜索',     showFilters: false },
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
  /* 删除后统一用这个提示：带「撤销」，6 秒内点就恢复（后端是软删除） */
  function undoToast(msg, res, kind) {
    const ids = (res && res.data && res.data.ids) || [];
    if (!ids.length) return toast(msg);
    toast(msg, null, {
      text: '撤销',
      fn: async () => {
        const u = await API.restore(kind || (res.data.kind || 'orders'), ids);
        toast(u.ok ? '已恢复' : (u.error || '恢复失败'), u.ok ? null : 'warn');
        load();
      },
    });
  }

  /* 把 Python / SQLite 的技术错误翻成人话，技术细节只进控制台 */
  const ERROR_HINTS = [
    [/nonetype|'NoneType'/i, '有个字段是空的，数据不完整'],
    [/no such column|no column named/i, '数据库还是旧结构，重启软件会自动升级'],
    [/keyerror: '([^']+)'/i, '缺字段「$1」，导入的表格可能少了一列'],
    [/invalid literal for int|unsupported operand/i, '数字格子里填了文字'],
    [/file is not a zip|not a valid|BadZipFile/i, '文件损坏，或者不是 .docx / .csv'],
    [/permission denied|access is denied|WinError 32|正在使用此文件|being used by another/i,
     '文件正被占用（Word/WPS 开着？），关掉再试'],
    [/database is locked/i, '数据库被另一个窗口占着，关掉多余的软件窗口'],
    [/no such table/i, '数据库文件不完整，请用 dataackup 里的备份恢复'],
    [/sqlite3\.|OperationalError/i, '数据库操作失败'],
  ];
  function humanError(raw) {
    const text = String(raw == null ? '' : raw);
    for (const [re, tip] of ERROR_HINTS) {
      const m = text.match(re);
      if (m) return tip.replace('$1', m[1] || '');
    }
    const cleaned = text.replace(/^[A-Za-z]*Error:\s*/, '').trim();
    return cleaned || '操作失败，请重试';
  }

  function toast(msg, kind, action) {
    if (kind === 'warn') {
      const raw = String(msg || '');
      // 看着像技术堆栈的才翻译，业务文案（"先选几项"）原样显示
      if (/Error|Exception|Traceback|sqlite|\(.*\)$/.test(raw)) {
        console.error('[放心预] 原始错误：', raw);
        msg = humanError(raw);
      }
    }
    const box = $('#toasts');
    box.textContent = '';
    const t = el('div', 'toast' + (kind === 'warn' ? ' warn' : ''));
    t.appendChild(el('span', 'dot'));
    t.appendChild(el('span', null, msg));
    if (action && action.text) {
      const b = el('button', 'toast-act', action.text);
      b.addEventListener('click', () => {
        b.disabled = true;
        action.fn();
        box.textContent = '';
      });
      t.appendChild(b);
    }
    box.appendChild(t);
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { box.textContent = ''; }, action ? 6000 : 2600);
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

    if (page === 'home') {
      const [rs, ro] = await Promise.all([API.summary(), API.orders('all', '')]);
      if (seq !== S.loadSeq) return;
      S.loading = false;
      if (!rs.ok) { S.error = rs.error; S.rows = []; }
      else {
        S.counts = (rs.data && rs.data.counts) || {};
        S.toKiln = (rs.data && rs.data.to_kiln) || 0;
        S.rows = (ro.ok && ro.data.rows) || [];
        if (!ro.ok) S.error = ro.error;
      }
      render();
    } else if (page === 'orders') {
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
    } else if (page === 'search') {
      const [ro, rp] = await Promise.all([API.orders('all', S.keyword || ''),
                                          API.products()]);
      if (seq !== S.loadSeq) return;
      S.loading = false;
      if (!ro.ok) { S.error = ro.error; S.rows = []; }
      else S.rows = ro.data.rows || [];
      const kw = (S.keyword || '').toLowerCase();
      S.searchProds = ((rp.ok && rp.data) || [])
        .filter(p => !kw || (p.name || '').toLowerCase().includes(kw));
      render();
    } else if (page === 'settings') {
      const [r, rt, rl] = await Promise.all([API.getSettings(), API.teamList(), API.logs(50)]);
      if (seq !== S.loadSeq) return;
      S.loading = false;
      if (r.ok) S.settings = r.data || {};
      S.team = (rt.ok && rt.data) || [];
      S.teamDenied = !rt.ok;
      S.logs = (rl.ok && rl.data) || [];
      render();
    }
    refreshNav();
    updateSub();
  }

  function refreshNav() {
    const c = S.counts || {};
    const o = $('#nav-orders');
    if (o) o.textContent = c.total != null ? c.total : '–';
    const k = $('#nav-kilns');
    if (k) k.textContent = (S.kilns && S.kilns.length) ? S.kilns.length : '–';
  }

  function updateSub() {
    const c = S.counts || {};
    if (S.page === 'orders') {
      const parts = [];
      ['confirm_delay', 'producing', 'ready'].forEach(k => {
        if (c[k]) parts.push(STATUS_LABEL[k] + ' ' + c[k]);
      });
      if (c.shipped) parts.push('已发货 ' + c.shipped);
      $('#page-sub').textContent = '共 ' + (c.total || S.rows.length) + ' 单'
        + (parts.length ? '　·　' + parts.join('　·　') : '');
    } else if (S.page === 'home') {
      const c = S.counts || {};
      const todo = (c.confirm_delay || 0) + (c.producing || 0) + (c.ready || 0);
      $('#page-sub').textContent = todo ? ('还有 ' + todo + ' 单没发出去') : '今天的单都发完了';
    } else if (S.page === 'kilns') {
      const n = (S.kilns || []).length;
      $('#page-sub').textContent = n
        ? `${n} 个窑口，共 ${(S.kilns || []).reduce((a, k) => a + k.orders, 0)} 单`
        : '点右上角「新建窑口」开始';
    } else {
      $('#page-sub').textContent = '';
    }
  }

  /* ── 渲染 ──────────────────────────────────────────────────── */
  /* 顶部那三个按钮不是全局的：
     设置页不需要新建订单，商品库也不需要导入订单。
     主题切换是全局设置，永远留着。 */
  const HEAD_BTNS = {
    home:     ['btn-import'],
    search:   ['btn-search'],
    orders:   ['btn-new', 'btn-search', 'btn-import'],
    kilns:    ['btn-search', 'btn-import'],
    products: ['btn-search'],
    imports:  ['btn-import'],
    settings: [],
  };

  function renderHeadActions() {
    const allow = HEAD_BTNS[S.page] || [];
    ['btn-new', 'btn-search', 'btn-import'].forEach(id => {
      const b = document.getElementById(id);
      if (b) b.style.display = allow.includes(id) ? '' : 'none';
    });
  }

  function renderTools() {
    const box = $('#tools-right');
    if (!box) return;
    box.textContent = '';

    // 订单页导出：预售表是给窑口看的，所以必须按窑口出。
    // 点一下先选窑口（或「全部窑口」= 一份文件里一窑一节、节间分页）。
    if (S.page === 'orders' && S.rows.length && !S.selectMode) {
      const exp = el('button', 'btn btn-ghost', '导出预售表 · 按窑口');
      exp.title = '选一个窑口导出，或全部窑口各成一节';
      exp.addEventListener('click', ev => { ev.stopPropagation(); openKilnExport(exp); });
      box.appendChild(exp);
    }

    // 先有窑口，才好在它下面建产品 —— 这是录入的第一步
    if (S.page === 'kilns' && !S.selectMode) {
      const add = el('button', 'btn btn-primary', '新建窑口');
      add.addEventListener('click', openBrandEditor);
      box.appendChild(add);
    }

    if (S.page === 'products') {
      const addp = el('button', 'btn btn-primary', '新建商品');
      addp.addEventListener('click', () => openProductEditor(null));
      box.appendChild(addp);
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
    // 工具条常驻：右侧的「新建窑口 / 新建商品 / 导出」就挂在这里，
    // 以前整条跟着筛选一起隐藏，导致那些按钮根本不出现。
    $('#tools').style.display = '';
    const fl = $('#filters');
    if (fl) fl.style.display = meta.showFilters ? '' : 'none';
    renderHeadActions();
    renderTools();
    renderBulk();
    $$('.nav').forEach(b => b.classList.toggle('on', b.dataset.page === S.page));

    const list = $('#list');
    list.textContent = '';

    if (S.loading) return renderSkeleton(list);
    if (S.error) return renderError(list, S.error);

    if (S.page === 'home') {
      return renderHome(list);
    }
    if (S.page === 'search') {
      return renderSearch(list);
    }
    if (S.page === 'orders') {
      const FILTER_CN = { confirm_delay: '待确认延发', producing: '待生产', ready: '待发货',
                          shipped: '已发货', presale: '预售', normal: '现货', stored: '预存' };
      const inFilter = S.filter && S.filter !== 'all';
      if (!S.rows.length) return renderEmpty(list, S.keyword
        ? '没有找到「' + S.keyword + '」相关订单'
        : (inFilter ? '「' + (FILTER_CN[S.filter] || S.filter) + '」这一栏还没有单' : '还没有订单'),
        S.keyword ? '换个关键词，或者清空搜索看全部'
          : (inFilter ? '换个筛选看看，或者新建一单' : '导入平台导出的 CSV，一分钟就能开始'),
        S.keyword
          ? [{ text: '清空搜索', fn: () => { S.keyword = ''; load('orders'); } }]
          : [{ text: '导入订单', primary: true, fn: () => importCsv() },
             { text: '新建订单', fn: () => openOrderEditor(null) }]);
      renderFlat(list, S.rows);
    } else if (S.page === 'kilns') {
      if (!S.kilns || !S.kilns.length) {
        return renderEmpty(list, '还没有窑口', '导入订单后，会按商品名的第一段自动分出窑口');
      }
      renderKilns(list);
    } else if (S.page === 'products') {
      if (!S.rows.length) return renderEmpty(list, '商品库还是空的', '导入订单时会自动建立商品，也可以手工新建',
        [{ text: '导入订单', primary: true, fn: () => importCsv() },
         { text: '新建商品', fn: () => openProductEditor && openProductEditor(null) }]);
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

  function renderEmpty(list, title, desc, actions) {
    const box = el('div', 'blank');
    box.appendChild(el('div', 't', title));
    if (desc) box.appendChild(el('div', 'd', desc));
    if (actions && actions.length) {
      const bar = el('div', 'blank-acts');
      actions.forEach(a => {
        const b = el('button', a.primary ? 'btn btn-primary' : 'btn btn-ghost', a.text);
        b.addEventListener('click', a.fn);
        bar.appendChild(b);
      });
      box.appendChild(bar);
    }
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

    // 状态胶囊：点一下就能推进，这是 v1.5.4 最顺手的地方
    const st = el('button', 'state chip st-' + statusClass(o.status));
    st.appendChild(el('span', 'dot'));
    st.append(statusLabel(o.status));
    if ((o.next || []).length) {
      st.title = '点一下改状态';
      st.appendChild(el('span', 'caret', '▾'));   // 有箭头才看得出来能点
      st.addEventListener('click', ev => { ev.stopPropagation(); openStatusMenu(o, st); });
    } else {
      st.classList.add('static');
      st.title = '没有下一步了';
      st.addEventListener('click', ev => {
        ev.stopPropagation();
        toast('已经是「' + statusLabel(o.status) + '」，这单没有下一步', 'warn');
      });
    }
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

  /* 四步状态机：预售单走全程，现货只走后两步，预存单挂账不推进。
     状态是「货走到哪一步」，类型（预售/现货/预存）是另一回事。 */
  const STATUS_LABEL = {
    confirm_delay: '待确认延发', producing: '待生产',
    ready: '待发货', shipped: '已发货',
  };
  const STATUS_CLASS = {
    confirm_delay: 'wait', producing: 'prod', ready: 'ship', shipped: 'done',
  };
  // 行内主按钮：一次只推进一步，文案写人话
  const NEXT_TEXT = {
    confirm_delay: '催确认', producing: '报窑口', ready: '发货', shipped: '标记发出',
  };

  function statusClass(s) { return STATUS_CLASS[s] || 'ship'; }
  function statusLabel(s) { return STATUS_LABEL[s] || s || ''; }

  function primaryAction(o) {
    const nxt = o.next || [];
    if (!nxt.length) return null;
    const first = nxt[0];
    return { text: NEXT_TEXT[first] || STATUS_LABEL[first], fn: x => setStatus(x, first) };
  }

  /* 状态胶囊点一下弹出「还能去哪」，不用开抽屉 */
  function closeStatusMenu() {
    const m = document.getElementById('statusmenu');
    if (m) m.remove();
  }
  function openStatusMenu(o, anchor) {
    closeStatusMenu();
    const nxt = o.next || [];
    if (!nxt.length) {
      toast('这单没有下一步了（预存挂账 / 已发货不回退）', 'warn');
      return;
    }
    const m = el('div', 'statusmenu');
    m.id = 'statusmenu';
    m.appendChild(el('div', 'sm-head', '「' + (o.goods_name || o.product_name || '') + '」'));
    nxt.forEach(st => {
      const b = el('button', 'sm-item st-' + STATUS_CLASS[st]);
      b.appendChild(el('span', 'sm-dot'));
      b.append(STATUS_LABEL[st]);
      b.addEventListener('click', async ev => {
        ev.stopPropagation();
        closeStatusMenu();
        await setStatus(o, st);
      });
      m.appendChild(b);
    });
    document.body.appendChild(m);
    const rect = anchor.getBoundingClientRect();
    m.style.left = Math.max(8, Math.min(rect.left, innerWidth - 200)) + 'px';
    m.style.top = (rect.bottom + 6) + 'px';
    setTimeout(() => document.addEventListener('click', closeStatusMenu, { once: true }), 0);
  }


  /* ── 首页：今天要干什么（对应 v1.5.4 的仪表盘）───────────────── */
  function renderHome(list) {
    const c = S.counts || {};
    const wrap = el('div', 'home');

    const cards = [
      { k: 'confirm_delay', label: '待确认延发', hint: '客户还没点同意' },
      { k: 'producing', label: '待生产', hint: '已报窑口，等做' },
      { k: 'ready', label: '待发货', hint: '货到了就该发' },
      { k: 'shipped', label: '已发货', hint: '这单走完了' },
    ];
    const grid = el('div', 'cards');
    cards.forEach(cd => {
      const n = c[cd.k] || 0;
      const card = el('button', 'card' + (n ? '' : ' zero'));
      card.appendChild(el('div', 'c-label', cd.label));
      card.appendChild(el('div', 'c-num', String(n)));
      card.appendChild(el('div', 'c-hint', cd.hint));
      card.addEventListener('click', () => {
        S.filter = cd.k;
        $$('#filters button').forEach(x => x.classList.toggle('on', x.dataset.filter === cd.k));
        go('orders');
      });
      grid.appendChild(card);
    });
    wrap.appendChild(grid);

    // 要报窑口：这是预售业务的第一个动作，单独拎出来
    const kilnN = S.toKiln || 0;
    const cta = el('div', 'home-cta' + (kilnN ? ' hot' : ''));
    const left = el('div');
    left.appendChild(el('div', 'cta-t', kilnN ? kilnN + ' 单预售还没报窑口' : '预售单都报过窑口了'));
    left.appendChild(el('div', 'cta-s',
      kilnN ? '报窑口前先确认客户答应了延发，别提前做货' : '有新预售单进来，这里会提醒你'));
    cta.appendChild(left);
    if (kilnN) {
      const b = el('button', 'btn btn-primary', '去看预售单');
      b.addEventListener('click', () => {
        S.filter = 'presale';
        $$('#filters button').forEach(x => x.classList.toggle('on', x.dataset.filter === 'presale'));
        go('orders');
      });
      cta.appendChild(b);
    }
    wrap.appendChild(cta);

    // 最近订单
    const recent = (S.rows || []).slice(0, 8);
    const box = el('div', 'recent');
    box.appendChild(el('div', 'r-head', '最近的单'));
    const hd = el('div', 'r-row head');
    hd.appendChild(el('div', 'r-g', '商品'));
    hd.appendChild(el('div', 'r-c', '客户'));
    hd.appendChild(el('div', '', '状态'));
    hd.appendChild(el('div', 'r-d', '日期'));
    box.appendChild(hd);
    if (!recent.length) {
      box.appendChild(el('div', 'r-empty', '还没有订单，右上角「导入订单」开始'));
    }
    recent.forEach(o => {
      const r = el('div', 'r-row');
      r.appendChild(el('div', 'r-g', o.goods_name || o.product_name || '未命名商品'));
      r.appendChild(el('div', 'r-c', o.receiver_name || o.customer || '—'));
      const st = el('div', 'state st-' + statusClass(o.status));
      st.appendChild(el('span', 'dot'));
      st.append(statusLabel(o.status));
      r.appendChild(st);
      r.appendChild(el('div', 'r-d', (o.created_at || '').slice(5, 10)));
      r.addEventListener('click', () => openDrawer(o));
      box.appendChild(r);
    });
    wrap.appendChild(box);

    list.appendChild(wrap);
  }


  /* ── 搜索页（v1.5.4 的全局搜索）────────────────────────────── */
  function renderSearch(list) {
    const wrap = el('div', 'group');

    const bar = el('div', 'sbar');
    const inp = el('input');
    inp.type = 'search';
    inp.placeholder = '搜商品名、客户、电话、订单号、备注…';
    inp.value = S.keyword || '';
    const goBtn = el('button', 'btn btn-primary', '搜索');
    const run = () => {
      S.keyword = inp.value.trim();
      load('search');
    };
    goBtn.addEventListener('click', run);
    inp.addEventListener('keydown', e => { if (e.key === 'Enter') run(); });
    bar.appendChild(inp);
    bar.appendChild(goBtn);
    wrap.appendChild(bar);

    const kw = S.keyword || '';
    if (!kw) {
      wrap.appendChild(el('div', 's-empty', '输入关键词开始搜。⌘K 打开命令面板，回车也能进来。'));
      list.appendChild(wrap);
      return;
    }

    // 商品
    const prods = S.searchProds || [];
    const ph = el('div', 'group-head');
    ph.appendChild(el('h2', null, '商品'));
    ph.appendChild(el('span', 'hint', prods.length + ' 款'));
    wrap.appendChild(ph);
    if (!prods.length) {
      wrap.appendChild(el('div', 's-empty', '没有匹配的商品'));
    }
    prods.slice(0, 20).forEach(p => {
      const r = el('div', 'srow');
      const thumb = el('div', 's-thumb');
      if (p.image_path) {
        API.thumb(p.image_path, 72).then(t => {
          if (t.ok) thumb.style.backgroundImage = 'url("' + t.data + '")';
        });
      }
      r.appendChild(thumb);
      const main = el('div', 's-main');
      main.appendChild(el('div', 's-title', p.name || '未命名'));
      main.appendChild(el('div', 's-sub',
        (p.price ? '¥' + p.price + '　' : '') + (p.order_count || 0) + ' 单'));
      r.appendChild(main);
      const btn = el('button', 'act', '看订单');
      btn.addEventListener('click', ev2 => {
        ev2.stopPropagation();
        S.keyword = p.name || '';
        S.filter = 'all';
        go('orders');
      });
      r.appendChild(btn);
      wrap.appendChild(r);
    });

    // 订单
    const oh = el('div', 'group-head');
    oh.appendChild(el('h2', null, '订单'));
    oh.appendChild(el('span', 'hint', (S.rows || []).length + ' 单'));
    wrap.appendChild(oh);
    if (!(S.rows || []).length) {
      wrap.appendChild(el('div', 's-empty', '没有匹配的订单'));
    }
    (S.rows || []).slice(0, 30).forEach(o => {
      const r = el('div', 'srow order');
      const main = el('div', 's-main');
      main.appendChild(el('div', 's-title',
        (o.receiver_name || o.customer || '—') + '　' + (o.goods_name || o.product_name || '')));
      main.appendChild(el('div', 's-sub',
        [o.order_no, o.receiver_phone, (o.created_at || '').slice(0, 10),
         o.notes].filter(Boolean).join('　')));
      r.appendChild(main);
      const st = el('div', 'state st-' + statusClass(o.status));
      st.appendChild(el('span', 'dot'));
      st.append(statusLabel(o.status));
      r.appendChild(st);
      r.addEventListener('click', () => openDrawer(o));
      wrap.appendChild(r);
    });

    list.appendChild(wrap);
  }

  function goSearch(kw) {
    S.keyword = kw || '';
    closeCmd();
    go('search');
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
        k.products.length + ' 款 · 要报 ' + k.pending + ' 件'));
      head.appendChild(el('span', 'hint', '累计 ' + k.orders + ' 单'));
      const btn = el('button', 'more', '导出预售表');
      btn.addEventListener('click', () => exportKiln(k));
      head.appendChild(btn);

      const wipe = isAdmin() ? el('button', 'more danger', '清空') : null;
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
        undoToast('已清空 ' + k.name + '：' + r.data.products + ' 个商品，' + r.data.orders + ' 单',
                  r, 'products');
        load();
      });
      if (wipe) head.appendChild(wipe);

      grp.appendChild(head);

      const cols = el('div', 'cols kcols');
      ['商品', '规格', '要报窑口', '累计'].forEach((t, i) => {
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
          undoToast('删了 ' + r2.data.products + ' 个商品' +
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

  /* ── 设置里的「团队」和「操作记录」（v1.5.4 的团队页）──────── */
  function teamRow(u) {
    const r = el('div', 'trow');
    const who = el('div', 't-who');
    who.appendChild(el('b', null, u.display_name || u.username));
    who.appendChild(el('span', 't-sub',
      u.username + '　' + (u.status === 'disabled' ? '已停用'
        : (u.last_login_at ? '最近登录 ' + u.last_login_at.slice(5, 16) : '还没登录过'))));
    r.appendChild(who);

    const roleSel = el('select', 't-role');
    [['admin', '管理员'], ['member', '成员']].forEach(([v, t]) => {
      const o = el('option', null, t);
      o.value = v;
      if ((u.role || 'member') === v) o.selected = true;
      roleSel.appendChild(o);
    });
    roleSel.disabled = u.is_me;          // 不能给自己降级
    roleSel.addEventListener('change', async () => {
      const resp = await API.teamSave({ id: u.id, username: u.username,
        display_name: u.display_name, role: roleSel.value,
        status: u.status || 'active' });
      if (!resp.ok) return toast(resp.error || '改不了', 'warn');
      toast('已改角色');
      load('settings');
    });
    r.appendChild(roleSel);

    const acts = el('div', 't-acts');
    if (!u.is_me) {
      const dis = el('button', 'act', u.status === 'disabled' ? '启用' : '停用');
      dis.addEventListener('click', async () => {
        const resp = await API.teamSave({ id: u.id, username: u.username,
          display_name: u.display_name, role: u.role || 'member',
          status: u.status === 'disabled' ? 'active' : 'disabled' });
        if (!resp.ok) return toast(resp.error || '改不了', 'warn');
        toast(u.status === 'disabled' ? '已启用' : '已停用（历史订单还留着）');
        load('settings');
      });
      acts.appendChild(dis);

      const pwd = el('button', 'act', '重置密码');
      pwd.addEventListener('click', () => {
        const box = el('div', 't-pwd');
        const inp = el('input');
        inp.type = 'password';
        inp.placeholder = '新密码（至少 4 位）';
        const ok = el('button', 'act', '确定');
        const no = el('button', 'act', '取消');
        ok.addEventListener('click', async () => {
          if (inp.value.length < 4) return toast('至少 4 位', 'warn');
          const resp = await API.teamSave({ id: u.id, username: u.username,
            display_name: u.display_name, role: u.role || 'member',
            status: u.status || 'active', password: inp.value });
          if (!resp.ok) return toast(resp.error || '改不了', 'warn');
          toast('密码已重置');
          box.remove();
        });
        no.addEventListener('click', () => box.remove());
        box.appendChild(inp); box.appendChild(ok); box.appendChild(no);
        r.appendChild(box);
        inp.focus();
      });
      acts.appendChild(pwd);
    } else {
      acts.appendChild(el('span', 't-me', '当前账号'));
    }
    r.appendChild(acts);
    return r;
  }

  function renderTeamSection(wrap) {
    const head = el('div', 'group-head');
    head.appendChild(el('h2', null, '团队'));
    head.appendChild(el('span', 'hint', (S.team || []).length + ' 人'));
    wrap.appendChild(head);

    if (S.teamDenied) {
      wrap.appendChild(el('div', 't-none', '只有管理员能看团队名单'));
      return;
    }
    const th = el('div', 'trow head');
    th.appendChild(el('div', 't-who', '成员'));
    th.appendChild(el('div', '', '角色'));
    th.appendChild(el('div', 't-acts', '操作'));
    wrap.appendChild(th);
    (S.team || []).forEach(u => wrap.appendChild(teamRow(u)));

    // 新增成员：一行表单，不弹窗
    const add = el('div', 't-add');
    const mk = (ph, type) => {
      const i = el('input');
      i.type = type || 'text';
      i.placeholder = ph;
      return i;
    };
    const iu = mk('用户名（英文/拼音）');
    const iname = mk('显示名');
    const ipass = mk('密码（至少 4 位）', 'password');
    const irole = el('select', 't-role');
    [['member', '成员'], ['admin', '管理员']].forEach(([v, t]) => {
      const o = el('option', null, t); o.value = v; irole.appendChild(o);
    });
    const addBtn = el('button', 'btn btn-primary', '加成员');
    addBtn.addEventListener('click', async () => {
      const resp = await API.teamSave({ username: iu.value.trim(), display_name: iname.value.trim(),
        password: ipass.value, role: irole.value, status: 'active' });
      if (!resp.ok) return toast(resp.error || '加不了', 'warn');
      iu.value = iname.value = ipass.value = '';
      toast('成员已添加');
      load('settings');
    });
    add.appendChild(iu); add.appendChild(iname); add.appendChild(ipass);
    add.appendChild(irole); add.appendChild(addBtn);
    wrap.appendChild(add);
  }

  function renderLogsSection(wrap) {
    const head = el('div', 'group-head');
    head.appendChild(el('h2', null, '操作记录'));
    head.appendChild(el('span', 'hint', '最近 50 条'));
    wrap.appendChild(head);
    if (!(S.logs || []).length) {
      wrap.appendChild(el('div', 't-none', '还没有操作记录'));
      return;
    }
    const lh = el('div', 'trow head log');
    lh.appendChild(el('div', '', '谁'));
    lh.appendChild(el('div', '', '做了什么'));
    lh.appendChild(el('div', 't-time', '时间'));
    wrap.appendChild(lh);
    (S.logs || []).forEach(l => {
      const r = el('div', 'trow log');
      r.appendChild(el('div', 't-who', (l.username || '系统') + '　' + (l.action || '')));
      r.appendChild(el('div', 't-detail', l.details || ''));
      r.appendChild(el('div', 't-time', (l.created_at || '').slice(5, 16)));
      wrap.appendChild(r);
    });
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

    // 团队（v1.5.4 的团队页）和操作记录
    renderTeamSection(wrap);
    renderLogsSection(wrap);

    list.appendChild(wrap);
  }

  /* ── 交互 ──────────────────────────────────────────────────── */
  async function setStatus(o, status) {
    const prev = o.status;
    const prevNext = o.next;
    o.status = status;           // 乐观更新
    o.next = [];
    render();
    const r = await API.setStatus(o.id, status);
    if (!r.ok) {
      o.status = prev;
      o.next = prevNext;
      render();
      toast(r.error || '更新失败', 'warn');
      return;
    }
    o.next = (r.data && r.data.next) || [];
    toast('已改为「' + statusLabel(status) + '」');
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
    $('#bulk-del').disabled = n === 0 || !isAdmin();
    $('#bulk-del').textContent = isAdmin() ? (n ? '删除' : '删除') : '仅管理员可删';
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
      toast('已删除 ' + r.data.deleted + ' 单', null,
        { text: '撤销', fn: async () => {
            const u2 = await API.restore('orders', (r.data && r.data.ids) || []);
            toast(u2.ok ? '已恢复 ' + u2.data.restored + ' 单' : (u2.error || '恢复失败'),
                  u2.ok ? null : 'warn');
            load();
          } });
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
    undoToast('删了 ' + r.data.products + ' 个商品' +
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
    if (!PAGE_META[page]) page = 'kilns';    // 防呆：跳不存在的页面会让 render 崩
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
      undoToast('已删除这单', r, 'orders');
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
  async function openOrderEditor(order) {
    const isNew = !order;
    const o = order || { status: 'ready', order_type: 'normal', quantity: 1 };
    $('#drawer-title').textContent = isNew ? '新建订单' : '编辑订单';

    // 录单要按「先选窑口，再选这个窑口的产品」来，跟实际业务流程一致
    let kilns = [];
    let prods = [];
    try {
      const [br, pr] = await Promise.all([API.brands(), API.products()]);
      if (br.ok && Array.isArray(br.data)) kilns = br.data;
      if (pr.ok && Array.isArray(pr.data)) prods = pr.data;
    } catch (_) {}
    const names = prods.map(p => p.name).filter(Boolean).slice(0, 200);

    const body = $('#drawer-body');
    body.textContent = '';
    const form = el('div', 'form');
    const dl = el('datalist');
    dl.id = 'goods-names';
    names.forEach(n => {
      const op = el('option');
      op.value = n;
      dl.appendChild(op);
    });
    body.appendChild(dl);

    const field = (label, key, opts) => {
      opts = opts || {};
      const wrap = el('label', (opts.full ? 'full' : null) || null);
      if (opts.key) wrap.classList.add('key');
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

    // 分成两块：上面这 5 项是导出预售表必须用到的，一眼能看见、不会漏填
    const sec = (title, hint) => {
      const h = el('div', 'form-sec');
      h.appendChild(el('b', null, title));
      if (hint) h.appendChild(el('span', 'form-sec-hint', hint));
      form.appendChild(h);
    };

    sec('关键信息', '导出预售表要用到这几项，别漏');
    field('姓名', 'receiver_name', { placeholder: '收货人姓名', required: true, key: true });
    field('商品名称', 'goods_name', {
      full: true, required: true, list: 'goods-names', key: true,
      placeholder: '下拉选已有商品，或直接打新名字',
    });
    field('订单号', 'order_no', { placeholder: '平台订单号，方便对账', key: true });
    field('金额', 'amount', { type: 'number', placeholder: '0', money: true, key: true });
    // 预售日期：原生 date 控件，也是导出表「预售日期」那一列的唯一来源
    const dayInput = field('预售日期', 'created_at', { type: 'date', key: true });
    dayInput.value = (o.created_at || '').slice(0, 10)
      || new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);

    sec('其他信息', '补全了查单方便，可以先不填');
    field('电话', 'receiver_phone', { placeholder: '手机号' });
    field('规格', 'spec', { placeholder: '如 110ml / 32cm' });
    field('数量', 'quantity', { type: 'number', default: 1 });
    field('类型', 'order_type', {
      type: 'select',
      options: [['normal', '现货'], ['presale', '预售'], ['stored', '预存']],
    });
    field('状态', 'status', {
      type: 'select',
      options: [['ready', '待发货'], ['shipped', '已发货']],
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

    /* ── 窑口 → 产品 ──
       这两个下拉放在「商品名」上面，因为这才是真实的录入顺序：
       先说这是哪个窑口的东西，再从这窑口的产品里挑一个。 */
    const pickWrap = el('div', 'picker2');
    const mkSel = (label, opts) => {
      const w = el('label');
      w.appendChild(el('span', null, label));
      const s = el('select');
      opts.forEach(([v, t]) => {
        const op = el('option', null, t);
        op.value = v;
        s.appendChild(op);
      });
      w.appendChild(s);
      pickWrap.appendChild(w);
      return s;
    };

    const kilnSel = mkSel('窑口', kilns.length
      ? kilns.map(k => [k.id, k.name])
      : [['', '还没有窑口']]);
    const prodSel = mkSel('商品名', [['', '—']]);

    if (!isNew && o.product_id) {
      const cur = prods.find(p => p.id === o.product_id);
      if (cur && cur.brand_id) kilnSel.value = cur.brand_id;
    }

    function fillProds() {
      const bid = Number(kilnSel.value);
      prodSel.textContent = '';
      const list = prods.filter(p => Number(p.brand_id) === bid);
      if (!list.length) {
        const op = el('option', null, '还没有产品');
        op.value = '';
        prodSel.appendChild(op);
        return;
      }
      list.forEach(p => {
        const op = el('option', null, p.name + (p.price ? '　¥' + p.price : ''));
        op.value = p.id;
        op.dataset.name = p.name;
        prodSel.appendChild(op);
      });
      if (!isNew && o.product_id) prodSel.value = o.product_id;
      syncName();
    }

    function syncName() {
      const op = prodSel.selectedOptions[0];
      const nameInput = form.querySelector('[data-key="goods_name"]');
      if (!nameInput) return;
      const wrap = nameInput.closest('label');
      if (op && op.dataset.name) {
        // 选中已有商品时自动填名，但输入框保留可见——
        // 「商品名」是关键信息块里的一项，藏起来用户会以为没填
        nameInput.value = op.dataset.name;
        if (wrap) wrap.style.display = '';
      } else {
        // 这个窑口还没建产品，允许直接打名字（后端会按名字找或新建）
        if (wrap) wrap.style.display = '';
      }
    }

    kilnSel.addEventListener('change', fillProds);
    prodSel.addEventListener('change', syncName);
    fillProds();
    body.appendChild(form);
    // 必须先把 form 挂进 DOM，否则 insertBefore 的参照节点不是子节点会抛 NotFoundError
    body.insertBefore(pickWrap, form);

    const foot = $('#drawer-foot');
    foot.textContent = '';

    const save = el('button', 'btn btn-primary', isNew ? '保存订单' : '保存修改');
    save.addEventListener('click', async () => {
      const data = isNew ? {} : { id: o.id };
      form.querySelectorAll('[data-key]').forEach(inp => {
        data[inp.dataset.key] = inp.value;
      });
      if (prodSel.value) data.product_id = Number(prodSel.value);
      if (!data.receiver_name || !String(data.receiver_name).trim()) {
        return toast('客户名字还没填', 'warn');
      }
      if (!data.goods_name || !String(data.goods_name).trim()) {
        return toast('商品名称还没填', 'warn');
      }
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

  async function openProductEditor(prod) {
    const isNew = !prod;
    $('#drawer-title').textContent = isNew ? '新建商品' : '编辑商品';

    let kilns = [];
    try {
      const br = await API.brands();
      if (br.ok && Array.isArray(br.data)) kilns = br.data;
    } catch (_) {}

    const body = $('#drawer-body');
    body.textContent = '';
    const form = el('div', 'form');

    const mk = (label, node, full) => {
      const w = el('label', full ? 'full' : null);
      w.appendChild(el('span', null, label));
      w.appendChild(node);
      form.appendChild(w);
      return node;
    };

    // 窑口：已有就选，没有就手打一个新的（后端会自动建）
    const kilnSel = el('select');
    kilns.forEach(k => {
      const op = el('option', null, k.name);
      op.value = k.id;
      kilnSel.appendChild(op);
    });
    const opNew = el('option', null, '＋ 新建一个窑口…');
    opNew.value = '__new';
    kilnSel.appendChild(opNew);
    if (!kilns.length) kilnSel.value = '__new';
    if (prod && prod.brand_id) kilnSel.value = prod.brand_id;
    mk('窑口', kilnSel);

    const kilnNew = el('input');
    kilnNew.placeholder = '新窑口名字，比如 玉柏';
    kilnNew.style.display = 'none';
    mk('新窑口名', kilnNew);

    const syncKiln = () => {
      kilnNew.style.display = kilnSel.value === '__new' ? '' : 'none';
    };
    kilnSel.addEventListener('change', syncKiln);

    const nameInp = el('input');
    nameInp.value = (prod && prod.name) || '';
    nameInp.placeholder = '窑口 · 工艺画片 · 器型，比如「玉柏 · 青花缠枝莲 · 盖碗」';
    mk('商品名称', nameInp, true);

    const priceInp = el('input');
    priceInp.type = 'number';
    priceInp.min = '0';
    priceInp.step = '0.01';
    priceInp.value = (prod && prod.price) || '';
    priceInp.placeholder = '0';
    mk('单价（元）', priceInp);

    const noteInp = el('textarea');
    noteInp.rows = 2;
    noteInp.value = (prod && prod.notes) || '';
    noteInp.placeholder = '规格、容量、备注，随便写';
    mk('备注', noteInp, true);

    const tip = el('div', 'quiet');
    tip.style.marginTop = '10px';
    tip.textContent = '商品建好后，在商品库那一行点「上传」可以放产品图。';
    form.appendChild(tip);
    body.appendChild(form);

    const foot = $('#drawer-foot');
    foot.textContent = '';
    foot.appendChild(el('div', 'sp'));
    const cancel = el('button', 'btn btn-quiet', '取消');
    cancel.addEventListener('click', closeDrawer);
    foot.appendChild(cancel);

    const save = el('button', 'btn btn-primary', isNew ? '创建商品' : '保存');
    save.addEventListener('click', async () => {
      const name = nameInp.value.trim();
      if (!name) return toast('商品名称还没填', 'warn');
      if (kilnSel.value === '__new' && !kilnNew.value.trim()) {
        return toast('新窑口名字还没填', 'warn');
      }
      const data = {
        name,
        price: priceInp.value || 0,
        notes: noteInp.value.trim(),
      };
      if (isNew) {
        if (kilnSel.value === '__new') data.kiln = kilnNew.value.trim();
        else data.brand_id = Number(kilnSel.value);
      } else {
        data.id = prod.id;
        if (kilnSel.value !== '__new') data.brand_id = Number(kilnSel.value);
      }
      save.disabled = true;
      save.textContent = '保存中…';
      const r = await API.saveProduct(data);
      save.disabled = false;
      save.textContent = isNew ? '创建商品' : '保存';
      if (!r.ok) return toast(r.error || '保存失败', 'warn');
      closeDrawer();
      toast(isNew ? '已创建商品' : '已保存');
      load();
    });
    foot.appendChild(save);

    openDrawerShell();
    syncKiln();
    setTimeout(() => nameInp.focus(), 120);
  }

  function openBrandEditor() {
    $('#drawer-title').textContent = '新建窑口';
    const body = $('#drawer-body');
    body.textContent = '';
    const form = el('div', 'form');
    const w = el('label', 'full');
    w.appendChild(el('span', null, '窑口名字'));
    const inp = el('input');
    inp.placeholder = '比如：春风祥玉 / 玉柏 / 九段烧';
    w.appendChild(inp);
    form.appendChild(w);
    const tip = el('div', 'quiet');
    tip.style.marginTop = '12px';
    tip.textContent = '建完这个窑口，就能在「商品库」里给它添产品了。';
    form.appendChild(tip);
    body.appendChild(form);

    const foot = $('#drawer-foot');
    foot.textContent = '';
    const sp = el('div', 'sp'); foot.appendChild(sp);
    const cancel = el('button', 'btn btn-quiet', '取消');
    cancel.addEventListener('click', closeDrawer);
    foot.appendChild(cancel);
    const save = el('button', 'btn btn-primary', '创建');
    save.addEventListener('click', async () => {
      const name = inp.value.trim();
      if (!name) return toast('窑口名字还没填', 'warn');
      save.disabled = true;
      const r = await API.saveBrand(name);
      save.disabled = false;
      if (!r.ok) return toast(r.error || '创建失败', 'warn');
      closeDrawer();
      toast('已建窑口「' + name + '」');
      load();
    });
    foot.appendChild(save);
    inp.addEventListener('keydown', e => { if (e.key === 'Enter') save.click(); });
    openDrawerShell();
    setTimeout(() => inp.focus(), 120);
  }

  function closeDrawer() {
    $$('#drawer-head .tmp').forEach(n => n.remove());
    $('#scrim').classList.remove('on');
    $('#drawer').classList.remove('on');
    $('#drawer').setAttribute('aria-hidden', 'true');
  }


  /* ── 按窑口导出：先选窑口 ──────────────────────────────────── */
  function closeKilnExport() {
    const m = document.getElementById('kilnexport');
    if (m) m.remove();
  }

  async function openKilnExport(anchor) {
    closeKilnExport();
    const r = await API.kilns();
    if (!r.ok) return toast(r.error || '读不到窑口', 'warn');
    const ks = r.data || [];
    if (!ks.length) return toast('还没有窑口，先去「窑口」新建', 'warn');

    const m = el('div', 'statusmenu kilnexport');
    m.id = 'kilnexport';
    m.appendChild(el('div', 'sm-head', '选窑口导出预售表'));

    const all = el('button', 'sm-item');
    all.appendChild(el('span', 'sm-dot'));
    all.append('全部窑口（一窑一节）');
    all.addEventListener('click', async ev => {
      ev.stopPropagation();
      closeKilnExport();
      await runExport({ group_by_kiln: true }, '全部窑口');
    });
    m.appendChild(all);

    ks.forEach(k => {
      const pending = k.pending || 0;
      const b = el('button', 'sm-item' + (pending ? '' : ' dim'));
      b.appendChild(el('span', 'sm-dot'));
      b.append(k.name + (pending ? '　' + pending + ' 件待报' : '　没有待报'));
      b.addEventListener('click', async ev => {
        ev.stopPropagation();
        closeKilnExport();
        await runExport({ kiln: k.name }, k.name);
      });
      m.appendChild(b);
    });

    document.body.appendChild(m);
    const rect = anchor.getBoundingClientRect();
    m.style.left = Math.max(8, Math.min(rect.left - 60, innerWidth - 250)) + 'px';
    m.style.top = (rect.bottom + 6) + 'px';
    setTimeout(() => document.addEventListener('click', closeKilnExport, { once: true }), 0);
  }

  async function runExport(opts, label) {
    const r = await API.exportProduction(opts);
    if (!r.ok) return toast(r.error || '导出失败', 'warn');
    const d = r.data || {};
    toast('「' + label + '」' + (d.kilns > 1 ? d.kilns + ' 个窑口 · ' : '')
      + d.orders + ' 单 → ' + d.count + ' 款 ' + (d.qty || '') + ' 件'
      + (d.excluded ? '（跳过 ' + d.excluded + ' 单非预售/已发货）' : ''));
    if (d.path) API.openPath(d.path);
  }

  async function exportKiln(k) {
    toast('正在生成预售表…');
    await runExport({ kiln: k.name }, k.name);
  }

  async function importCsv() {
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
  }

  /* ── 快捷键帮助（按 ? 呼出）────────────────────────────────── */
  function toggleHelp(force) {
    const box = document.getElementById('help');
    if (!box) return;
    const on = force != null ? force : box.hidden;
    box.hidden = !on;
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
    const more = el('div', 'cmd-item', '在搜索页看全部结果 →');
    more.style.color = 'var(--signal)';
    more.addEventListener('click', () => goSearch(kw));
    box.appendChild(more);
  }

  /* ── 键盘 ──────────────────────────────────────────────────── */
  function bindKeys() {
    document.addEventListener('keydown', e => {
      const inField = /^(INPUT|TEXTAREA)$/.test(document.activeElement.tagName);

      if (document.activeElement && document.activeElement.id === 'cmd-input'
          && e.key === 'Enter') {
        e.preventDefault();
        return goSearch(document.activeElement.value.trim());
      }
      if (e.key === '?' && !inField) { e.preventDefault(); return toggleHelp(); }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault(); openCmd(); return;
      }
      if (e.key === 'Escape') {
        if ($('#cmd').classList.contains('on')) return closeCmd();
        if ($('#drawer').classList.contains('on')) return closeDrawer();
        return;
      }
      if (inField) return;

      if (e.key === 'n') { e.preventDefault(); return openOrderEditor(null); }
      if (e.key === '/') { e.preventDefault(); return openCmd(); }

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

    const lo = $('#btn-logout');
    if (lo) lo.addEventListener('click', doLogout);

    $('#bulk-all').addEventListener('click', toggleSelectAll);
    $('#bulk-del').addEventListener('click', bulkDelete);
    $('#bulk-cancel').addEventListener('click', exitSelect);

    $('#btn-search').addEventListener('click', openCmd);
    $('#btn-new').addEventListener('click', () => openOrderEditor(null));
    $('#scrim').addEventListener('click', closeDrawer);
    $('#drawer-close').addEventListener('click', closeDrawer);
    $('#btn-import').addEventListener('click', importCsv);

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

  /* ── 打开软件第一件事：确认是谁在用 ──
     照旧版：账号 = 用户名（英文，登录用）+ 显示名称（中文，界面显示）+ 密码。
     登录成功后把凭据记在 data/.last_login.json，下次打开自动进；
     只有主动点「退出登录」才清除。 */
  async function showAuth(state) {
    const box = $('#welcome');
    if (!box) return;
    const seal = $('#welcome-seal');
    if (seal && globalThis.BRAND_LOGO) seal.src = globalThis.BRAND_LOGO;

    const userInp = $('#welcome-user');
    const nameInp = $('#welcome-name');
    const passInp = $('#welcome-pass');
    const pass2Inp = $('#welcome-pass2');
    const sub = $('#welcome-sub');
    const go = $('#welcome-go');
    const tip = $('#welcome-tip');

    const has = !!(state && state.has);
    const showLogin = has;              // 有账号 → 登录；没账号 → 建账号

    if (showLogin) {
      userInp.value = state.username || '';
      userInp.readOnly = false;
      nameInp.style.display = 'none';
      pass2Inp.style.display = 'none';
      passInp.placeholder = '密码';
      sub.textContent = '登录放心预';
      go.textContent = '登录';
      tip.textContent = '';
    } else {
      nameInp.style.display = '';
      pass2Inp.style.display = '';
      userInp.placeholder = '用户名（英文或拼音，登录用）';
      sub.textContent = '第一次用，先建个账号';
      go.textContent = '创建账号';
      tip.textContent = '';
    }

    box.hidden = false;

    const submit = async () => {
      try {
        const u = userInp.value.trim();
        const n = nameInp.value.trim();
        const p1 = passInp.value;
        if (!u) return toast('用户名还没填', 'warn');
        if (!p1) return toast('密码还没填', 'warn');

        go.disabled = true;
        let r;
        if (showLogin) {
          r = await API.login(u, p1);
        } else {
          if (!n) { go.disabled = false; return toast('显示名称还没填', 'warn'); }
          if (p1.length < 4) { go.disabled = false; return toast('密码至少 4 位', 'warn'); }
          if (p1 !== pass2Inp.value) { go.disabled = false; return toast('两次密码不一样', 'warn'); }
          r = await API.register(u, n, p1);
        }
        go.disabled = false;
        if (!r.ok) return toast(r.error || '没成功', 'warn');
        const name = r.data && r.data.name;
        if (!name) return toast('登录成功但没拿到用户信息，请重试', 'warn');

        S.user = name;
        applyOwner(name);
        API.whoami().then(x => { if (x.ok) { S.me = x.data; render(); } });
        box.hidden = true;
        load(S.page);
        toast(showLogin ? '欢迎回来，' + name : '账号建好了，' + name);
      } catch (e) {
        go.disabled = false;
        toast('出错了：' + ((e && e.message) || e), 'warn');
      }
    };

    go.onclick = submit;
    [userInp, nameInp, passInp, pass2Inp].forEach(i =>
      i.addEventListener('keydown', e => { if (e.key === 'Enter') submit(); }));
    setTimeout(() => (showLogin ? passInp : userInp).focus(), 160);
  }

  function applyOwner(name) {
    name = name || (S.settings && S.settings.owner) || '';
    if (!name) return;
    const n = $('#user-name');
    if (n) n.textContent = name;
    const av = $('#user-initial');
    if (av) av.textContent = name.slice(0, 1);
  }

  let bootSeq = 0;
  async function boot() {
    const mySeq = ++bootSeq;
    const r = await API.getSettings();
    if (r.ok && r.data) S.settings = r.data;

    // 先看有没有记住的登录
    const b = await API.bootState();
    if (mySeq !== bootSeq) return;   // start() 和 waitBridge 都会调 boot，只认最后一次，防界面状态被旧结果覆盖

    if (b.ok && b.data && b.data.auto) {
      S.user = b.data.name;
      applyOwner(b.data.name);
      API.whoami().then(x => { if (x.ok) { S.me = x.data; render(); } });
      const w = $('#welcome');
      if (w) w.hidden = true;
      load(S.page);
      return;
    }
    showAuth(b.ok ? b.data : { has: false });
  }

  async function doLogout() {
    await API.logout();
    const w = $('#welcome');
    if (w) w.hidden = false;
    const b = await API.bootState();
    showAuth(b.ok ? b.data : {});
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
    // 每次打开都落在「今天」，不看上次停在哪页——
    // WebView2 会记住 URL 片段，跟着还原会让老板一开软件就掉进上次的列表里。
    S.page = 'home';
    boot();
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
        boot();          // 走 boot，才能先确认有没有账号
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
  window.__app = { S, API, go, load, render, refreshNav, updateSub };
})();
