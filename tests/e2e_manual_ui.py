"""e2e_manual_ui.py — 真窗口里走一遍「窑口 → 商品 → 订单」，全程点真实按钮。

临时库，不碰 data/presale.db。跑法：python tests/e2e_manual_ui.py
"""
import os
import sys
import time
import tempfile
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import ctypes  # noqa: E402
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

import webview  # noqa: E402
from config import _find_resource  # noqa: E402
import database  # noqa: E402
from web_api import WebApi  # noqa: E402

TMP = tempfile.mkdtemp(prefix="fxyui_")
DB = os.path.join(TMP, "ui.db")
db = database.Database(DB)
api = WebApi(db)
window = webview.create_window("放心预", _find_resource("web/index.html"),
                               width=1400, height=900, js_api=api)
api.window = window

RESULTS = []


def chk(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(("PASS" if ok else "FAIL") + " · " + name + (("  ← " + str(detail)) if not ok else ""))


def js(expr):
    return window.evaluate_js(expr)


def setv(sel, val):
    js("""(() => {
      const e = document.querySelector("%s");
      if (!e) return false;
      e.value = %s;
      e.dispatchEvent(new Event('input', {bubbles:true}));
      return true;
    })()""" % (sel, repr(val)))


def click(sel):
    return js("""(() => {
      const e = document.querySelector("%s");
      if (!e) return false;
      e.click(); return true;
    })()""" % sel)


def click_text(txt):
    return js("""(() => {
      const b = [...document.querySelectorAll('button')].find(x => x.textContent.trim().includes(%s));
      if (!b) return false;
      b.click(); return true;
    })()""" % repr(txt))


def run():
    time.sleep(2.6)
    chk("桥接同步", js("(document.getElementById('sync-state')||{}).textContent") == "已同步",
        js("(document.getElementById('sync-state')||{}).textContent"))

    # ── 商品库：新建商品（含新建窑口）──────────────────────
    js("document.querySelector('[data-page=\"products\"]').click()")
    time.sleep(0.8)
    chk("商品库按钮是「新建商品」", "新建商品" in js("document.getElementById('btn-new').innerText"),
        js("document.getElementById('btn-new').innerText"))
    click("#btn-new")
    time.sleep(0.7)
    chk("打开新建商品抽屉", js("document.getElementById('drawer-title').textContent") == "新建商品",
        js("document.getElementById('drawer-title').textContent"))

    click_text("＋ 新建窑口")
    time.sleep(0.7)
    chk("抽屉切到新建窑口", js("document.getElementById('drawer-title').textContent") == "新建窑口",
        js("document.getElementById('drawer-title').textContent"))
    js("document.querySelector('#drawer-body input').value = '玉柏'")
    click_text("建好这个窑口")
    time.sleep(1.2)
    chk("窑口已落库", any(b["name"] == "玉柏" for b in db.get_brands()), db.get_brands())
    chk("回到新建商品并带上窑口",
        js("document.getElementById('drawer-title').textContent") == "新建商品"
        and js("document.querySelector('#drawer-body select').value") == "玉柏",
        js("document.querySelector('#drawer-body select') && document.querySelector('#drawer-body select').value"))

    # 填商品名与单价
    setv("#drawer-body input[placeholder='如 青花缠枝莲盖碗']", "青花缠枝莲盖碗")
    setv("#drawer-body input[type=number]", "2680")
    click_text("保存商品")
    time.sleep(1.5)
    prods = db.get_products()
    chk("商品落库", any(p["name"] == "青花缠枝莲盖碗" for p in prods), [p["name"] for p in prods])
    pid = next(p["id"] for p in prods if p["name"] == "青花缠枝莲盖碗")
    brand_row = [b for b in db.get_brands() if b["name"] == "玉柏"][0]
    prod_row = [p for p in prods if p["id"] == pid][0]
    chk("商品挂到玉柏下", prod_row["brand_id"] == brand_row["id"],
        f"{prod_row['brand_id']} vs {brand_row['id']}")
    chk("商品单价落库", abs(prod_row["price"] - 2680) < 0.01, prod_row["price"])
    chk("商品库列表能看见", "青花缠枝莲盖碗" in js("document.getElementById('list').innerText"))

    # ── 订单页：新建订单，走 ① 窑口 ② 商品 ────────────────
    js("document.querySelector('[data-page=\"orders\"]').click()")
    time.sleep(0.8)
    chk("订单页按钮是「新建订单」", "新建订单" in js("document.getElementById('btn-new').innerText"))
    click("#btn-new")
    time.sleep(1.2)
    chk("打开新建订单抽屉", js("document.getElementById('drawer-title').textContent") == "新建订单")
    sel_vals = js("""(() => {
      const sels = [...document.querySelectorAll('#drawer-body select')];
      return sels.map(s => ({v: s.value, opts: [...s.options].map(o => o.textContent.trim())}));
    })()""")
    chk("第①步窑口下拉有玉柏", any("玉柏" in (x.get("opts") or []) for x in (sel_vals or [])), sel_vals)
    chk("第②步商品下拉有该商品",
        any(any("青花缠枝莲盖碗" in o for o in (x.get("opts") or [])) for x in (sel_vals or [])), sel_vals)

    setv("#drawer-body input[placeholder='收货人']", "张三")
    click_text("保存订单")
    time.sleep(1.6)
    orders = db.get_orders()
    chk("订单落库", len(orders) == 1, len(orders))
    if orders:
        chk("订单挂在选中的商品上", orders[0]["product_id"] == pid,
            f"{orders[0]['product_id']} vs {pid}")
        chk("订单客户名落库", orders[0].get("receiver_name") == "张三", orders[0].get("receiver_name"))
    chk("没有生成「手动录入」窑口", "手动录入" not in {b["name"] for b in db.get_brands()},
        [b["name"] for b in db.get_brands()])

    # 窑口页能聚合
    js("document.querySelector('[data-page=\"kilns\"]').click()")
    time.sleep(1.0)
    body = js("document.getElementById('list').innerText")
    chk("窑口页出现玉柏与其订单", "玉柏" in body and "青花缠枝莲盖碗" in body, body[:200])

    print("\n" + "=" * 60)
    fails = [r for r in RESULTS if not r[1]]
    print(f"{len(RESULTS)} 项 · PASS {len(RESULTS)-len(fails)} · FAIL {len(fails)}")
    for n_, _ok, d in fails:
        print("  ✗", n_, d)
    print("=" * 60)


window.events.loaded += run
webview.start()
shutil.rmtree(TMP, ignore_errors=True)
