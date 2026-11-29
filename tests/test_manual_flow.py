"""手动录入主线回归：窑口 → 商品（含图片）→ 订单，全程走 WebApi，落库后回读校验。

用法：python tests/test_manual_flow.py
用一个临时库，不碰 data/presale.db。
"""
import os
import sys
import tempfile
import shutil

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

import database  # noqa: E402
import web_api  # noqa: E402

FAILS = []


def chk(name, ok, detail=""):
    print(("PASS" if ok else "FAIL") + " · " + name + (("  ← " + detail) if not ok else ""))
    if not ok:
        FAILS.append(name)


tmpdir = tempfile.mkdtemp(prefix="fxytest_")
db_path = os.path.join(tmpdir, "t.db")
db = database.Database(db_path)
api = web_api.WebApi(db)

# ① 建窑口
r = api.save_brand({"name": "玉柏"})
chk("新建窑口", r.get("ok") and r["data"]["id"] > 0, str(r))
bid = r["data"]["id"]
chk("重复窑口被拦", not api.save_brand({"name": "玉柏"}).get("ok"))

bl = api.brands()
chk("窑口列表带商品数", bl["ok"] and bl["data"][0]["products"] == 0, str(bl))

# ② 建商品（挂窑口 + 价格 + 图片路径）
img = os.path.join(tmpdir, "x.png")
try:
    from PIL import Image
    Image.new("RGB", (40, 40), (200, 60, 60)).save(img)
except Exception:
    open(img, "wb").write(b"\x89PNG\r\n")

r = api.save_product({"brand_name": "玉柏", "name": "青花缠枝莲盖碗",
                      "price": 2680, "notes": "135ml", "image_path": img})
chk("新建商品", r.get("ok"), str(r))
pid = r["data"]["id"]

dbp = [p for p in db.get_products(brand_id=bid) if p["id"] == pid]
chk("商品挂在正确窑口下", bool(dbp) and dbp[0]["brand_id"] == bid)
chk("商品价格落库", bool(dbp) and abs(dbp[0]["price"] - 2680) < 0.01)
chk("商品图片落库", bool(dbp) and dbp[0]["image_path"] == img)

pr = api.products()
chk("商品列表按窑口显示", any(p["kiln"] == "玉柏" and p["name"] == "青花缠枝莲盖碗" for p in pr["data"]),
    str(pr["data"])[:200])
chk("商品缩略图生成", any(p["thumb"] for p in pr["data"]))

# ③ 建订单：必须挂到选中的商品上，不能再落到「手动录入」
r = api.save_order({"product_id": pid, "goods_name": "青花缠枝莲盖碗", "spec": "135ml",
                    "receiver_name": "张三", "receiver_phone": "13800000000",
                    "quantity": 2, "amount": 5360, "order_type": "presale",
                    "status": "confirm", "notes": "预售 20 天"})
chk("新建订单", r.get("ok"), str(r))
oid = r["data"]["id"]

o = db.get_order(oid)
chk("订单挂到选中商品", o["product_id"] == pid, f"product_id={o['product_id']} want={pid}")
chk("订单数量落库", o["quantity"] == 2)

# 窑口页聚合：玉柏下应有这个商品与 1 单待生产
k = api.kilns()
row = next((x for x in k["data"] if x["name"] == "玉柏"), None)
chk("窑口页能聚合到该单", bool(row) and row["orders"] == 1, str(k["data"])[:300])
chk("待生产数量正确", bool(row) and row["pending"] == 2, str(row))

# 没有 product_id 时按 brand + 商品名兜底，也不能进「手动录入」
r2 = api.save_order({"brand_id": bid, "goods_name": "青花缠枝莲盖碗",
                     "receiver_name": "李四", "quantity": 1, "amount": 2680})
o2 = db.get_order(r2["data"]["id"])
chk("同名商品复用同一商品记录", o2["product_id"] == pid, f"got {o2['product_id']} want {pid}")

# 编辑订单：换商品必须真的换掉（v2.2.0 曾因白名单丢掉 product_id）
r3 = api.save_product({"brand_name": "玉柏", "name": "青花山水盖置", "price": 990})
pid2 = r3["data"]["id"]
api.save_order({"id": oid, "product_id": pid2, "receiver_name": "张三"})
o3 = db.get_order(oid)
chk("编辑订单能换商品", o3["product_id"] == pid2, f"{o3['product_id']} vs {pid2}")

# 清空窑口：按 brand 匹配，新建商品（名字里没有「·」）也要能清掉
r4 = api.delete_kiln("玉柏")
left = [p for p in db.get_products(brand_id=bid)]
chk("清空窑口按窑口匹配", r4.get("ok") and not left, f"{r4} / 剩 {len(left)} 件")

brands = {b["name"] for b in db.get_brands()}
chk("没有生成「手动录入」垃圾窑口", "手动录入" not in brands, str(brands))

print()
print("失败项：" + ("无" if not FAILS else "、".join(FAILS)))
shutil.rmtree(tmpdir, ignore_errors=True)
sys.exit(1 if FAILS else 0)
