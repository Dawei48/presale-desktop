"""用 Playwright 在真浏览器里跑前端逻辑：桥接 API 用假后端顶上，
验证「新建商品 / 新建订单」三步下拉和保存入参——不需要 pywebview 窗口。

跑法：D:\\web3\\mc-venv\\Scripts\\python.exe tests/ui_flow_playwright.py
"""
import json
import os
import subprocess
import sys
import time

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8911

srv = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT), "--bind", "127.0.0.1"],
                       cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(1.5)

STUB = r"""
window.__calls = [];
const store = {
  brands: [],
  products: [],
  orders: [],
  nextId: 1,
};
function ok(data) { return { ok: true, data: data }; }
const impl = {
  summary: () => ok({ counts: { total: store.orders.length }, todo: 0 }),
  orders: () => ok({ rows: store.orders, counts: { total: store.orders.length }, todo: 0 }),
  brands: () => ok(store.brands.map(b => ({ id: b.id, name: b.name,
      products: store.products.filter(p => p.brand_name === b.name).length }))),
  products: () => ok(store.products.map(p => ({
      id: p.id, name: p.name, kiln: p.brand_name, notes: p.notes || '',
      image_path: p.image_path || '', thumb: '', order_count: 0 }))),
  kilns: () => ok(store.brands.map(b => ({ name: b.name, orders: 0, pending: 0, products: [] }))),
  imports: () => ok([]),
  get_settings: () => ok({ theme: 'dark' }),
  save_settings: () => ok({}),
  set_theme: () => ok({}),
  save_brand: (data) => {
      if (store.brands.some(b => b.name === data.name)) return { ok: false, error: '这个窑口已经有了' };
      const id = store.nextId++;
      store.brands.push({ id, name: data.name });
      return ok({ id });
  },
  save_product: (data) => {
      const id = store.nextId++;
      store.products.push({ id, name: data.name, brand_name: data.brand_name,
                            notes: data.notes, image_path: data.image_path, price: data.price });
      return ok({ id });
  },
  save_order: (data) => {
      const id = store.nextId++;
      store.orders.push(Object.assign({ id }, data));
      return ok({ id });
  },
  pick_image: () => ok({ path: 'D:/tmp/fake.png' }),
  delete_order: () => ok({}), delete_kiln: () => ok({}),
  delete_product: () => ok({}), delete_products: () => ok({ data: { products: 0, orders: 0 } }),
  delete_orders: () => ok({}), purge_orphan_products: () => ok({ data: {} }),
  apply_local_image: () => ok({}), export_production: () => ok({ data: {} }),
  import_csv: () => ok({ added: 0 }), open_path: () => ok({}), save_file: () => ok({}),
};
window.pywebview = { api: new Proxy({}, { get: (t, name) => (...args) => {
    window.__calls.push({ name: String(name), args });
    const fn = impl[name];
    return Promise.resolve(fn ? fn(...args) : ok({}));
} }) };
"""

FAILS = []


def chk(name, ok, detail=""):
    print(("PASS" if ok else "FAIL") + " · " + name + (("  ← " + str(detail)) if not ok else ""))
    if not ok:
        FAILS.append(name)


try:
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1500, "height": 950})
        pg.add_init_script(STUB)
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(f"http://127.0.0.1:{PORT}/web/index.html", wait_until="load")
        pg.wait_for_timeout(1500)

        # 商品库 → 新建商品
        pg.click('.nav[data-page="products"]')
        pg.wait_for_timeout(400)
        chk("商品库按钮改名", "新建商品" in pg.inner_text("#btn-new"), pg.inner_text("#btn-new"))
        pg.click("#btn-new")
        pg.wait_for_timeout(400)
        chk("打开新建商品", pg.inner_text("#drawer-title") == "新建商品", pg.inner_text("#drawer-title"))

        # 抽屉里新建窑口
        pg.click('#drawer-body button:has-text("＋ 新建窑口")')
        pg.wait_for_timeout(400)
        chk("切到新建窑口", pg.inner_text("#drawer-title") == "新建窑口", pg.inner_text("#drawer-title"))
        pg.fill("#drawer-body input", "玉柏")
        pg.click('#drawer-foot button:has-text("建好这个窑口")')
        pg.wait_for_timeout(600)
        brands = [c["args"][0]["name"] for c in pg.evaluate("window.__calls") if c["name"] == "save_brand"]
        chk("窑口提交到后端", brands == ["玉柏"], brands)
        chk("回到新建商品", pg.inner_text("#drawer-title") == "新建商品", pg.inner_text("#drawer-title"))
        chk("窑口已选中", pg.input_value("#drawer-body select") == "玉柏", pg.input_value("#drawer-body select"))

        pg.fill("#drawer-body input[placeholder='如 青花缠枝莲盖碗']", "青花缠枝莲盖碗")
        pg.fill("#drawer-body input[type=number]", "2680")
        pg.click('#drawer-foot button:has-text("保存商品")')
        pg.wait_for_timeout(600)
        saved = [c["args"][0] for c in pg.evaluate("window.__calls") if c["name"] == "save_product"]
        chk("商品保存入参带窑口", bool(saved) and saved[-1].get("brand_name") == "玉柏", saved[-1:])
        chk("商品保存入参带单价", bool(saved) and float(saved[-1].get("price") or 0) == 2680, saved[-1:])

        # 订单页 → 新建订单 → ①② 下拉
        pg.click('.nav[data-page="orders"]')
        pg.wait_for_timeout(400)
        chk("订单页按钮改名", "新建订单" in pg.inner_text("#btn-new"))
        pg.click("#btn-new")
        pg.wait_for_timeout(700)
        chk("打开新建订单", pg.inner_text("#drawer-title") == "新建订单", pg.inner_text("#drawer-title"))
        labels = pg.eval_on_selector_all("#drawer-body label > span", "els => els.map(e => e.textContent.trim())")
        chk("表单出现 ①窑口 / ②商品", any("① 窑口" in x for x in labels) and any("② 商品" in x for x in labels), labels)
        sels = pg.eval_on_selector_all("#drawer-body select",
                                       "els => els.map(s => ({v: s.value, opts: [...s.options].map(o => o.textContent.trim())}))")
        chk("窑口下拉有玉柏", any(any("玉柏" in o for o in s["opts"]) for s in sels), sels)
        chk("商品下拉有青花缠枝莲盖碗", any(any("青花缠枝莲盖碗" in o for o in s["opts"]) for s in sels), sels)

        pg.fill("#drawer-body input[placeholder='收货人']", "张三")
        pg.click('#drawer-foot button:has-text("保存订单")')
        pg.wait_for_timeout(700)
        od = [c["args"][0] for c in pg.evaluate("window.__calls") if c["name"] == "save_order"]
        chk("订单入参带 product_id", bool(od) and bool(od[-1].get("product_id")), od[-1:])
        chk("订单入参带商品名", bool(od) and od[-1].get("goods_name") == "青花缠枝莲盖碗", od[-1:])
        chk("订单入参带客户名", bool(od) and od[-1].get("receiver_name") == "张三", od[-1:])
        chk("前端无 JS 报错", not errs, errs[:2])

        pg.screenshot(path=os.path.join(ROOT, "artifacts", "ui_flow_manual.png"), full_page=False)
        b.close()
finally:
    srv.terminate()

print()
print("失败项：" + ("无" if not FAILS else "、".join(FAILS)))
sys.exit(1 if FAILS else 0)
