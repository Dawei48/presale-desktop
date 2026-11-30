"""自审脚本：数据一致性 + API 契约 + 边界情况。不启动 GUI。"""
import os
import sys
import json
import tempfile
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("FX_TEST", "1")

FAILS = []
WARNS = []


def check(name, cond, detail=""):
    if cond:
        print(f"  PASS  {name}")
    else:
        FAILS.append(f"{name} :: {detail}")
        print(f"  FAIL  {name}  {detail}")


def main():
    from database import Database

    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    db = Database(tmp.name)

    from web_api import WebApi
    api = WebApi(db)

    print("\n[1] 空库边界")
    r = api.summary()
    check("空库 summary 不崩", r.get("ok"), str(r))
    check("空库 todo=0", r["data"]["todo"] == 0, str(r["data"]))
    r = api.orders()
    check("空库 orders 返回空数组", r.get("ok") and r["data"]["rows"] == [], str(r)[:200])
    r = api.imports()
    check("空库 imports 不崩", r.get("ok"), str(r))
    r = api.products()
    check("空库 products 不崩", r.get("ok"), str(r))

    print("\n[2] 造数据")
    bid = db.add_brand("玉柏")
    pid = db.add_product(bid, "玉柏 · 青花缠枝四季花 · 茶壶", price=1280)
    specs = [
        dict(order_no="A001", customer="赵敏", order_type="presale",  goods_name="玉柏 · 青花缠枝四季花 · 茶壶"),
        dict(order_no="A002", customer="李雨桐", order_type="presale", goods_name="春风祥玉 · 青花缠枝莲 · 盖碗"),
        dict(order_no="A003", customer="陈默", order_type="stored",  goods_name="艺林堂 · 粉彩四季花 · 赏瓶"),
        dict(order_no="A004", customer="吴岚", order_type="normal",  goods_name="九段烧 · 釉里红 · 主人杯"),
    ]
    ids = [db.add_order(product_id=pid, quantity=1, **s) for s in specs]
    # 造一条老状态数据（验证兼容映射）
    old_id = db.add_order(product_id=pid, quantity=1, order_no="A005", customer="老数据")
    db.update_order(old_id, status="pending")

    r = api.orders()
    check("orders 返回 5 行", len(r["data"]["rows"]) == 5, str(len(r["data"]["rows"])))
    check("老 pending 映射为 ready",
          any(x["status"] == "ready" for x in r["data"]["rows"]), "")

    print("\n[3] 计数一致性")
    rows = r["data"]["rows"]
    counts = r["data"]["counts"]
    real = {}
    for x in rows:
        real[x["status"]] = real.get(x["status"], 0) + 1
    check("counts.total 正确", counts["total"] == len(rows), f'{counts.get("total")} vs {len(rows)}')
    for k, v in real.items():
        check(f"counts[{k}] 正确", counts.get(k) == v, f'{counts.get(k)} vs {v}')
    todo = sum(counts.get(k, 0) for k in ("confirm_delay", "producing", "ready"))
    check("todo = 三个未发货状态之和", r["data"]["todo"] == todo,
          f'{r["data"]["todo"]} vs {todo}')

    print("\n[4] 筛选")
    r2 = api.orders("presale")
    check("presale 只返预售", all(x["order_type"] == "presale" for x in r2["data"]["rows"]),
          str([x["order_type"] for x in r2["data"]["rows"]]))
    r3 = api.orders("all", "赵敏")
    check("关键词命中 1 条", len(r3["data"]["rows"]) == 1, str(len(r3["data"]["rows"])))

    print("\n[5] 四步状态机（待确认延发→待生产→待发货→已发货）")
    r = api.set_status(ids[0], "shipped")
    check("现货可发货", r.get("ok"), str(r))
    check("发货后没有下一步", (r.get("data") or {}).get("next") == [], str(r.get("data")))
    r = api.set_status(ids[0], "ready")
    check("已发货不回退", not r.get("ok"), str(r))

    spid = db.add_product(db.add_brand("状态机测试窑"), "状态机测试杯", 100, "", "")
    soid_pre = db.add_order(spid, 1, "S001", "甲", "", None, order_type="presale")
    check("预售单初始=待确认延发",
          db.get_order(soid_pre)["status"] == "confirm_delay",
          db.get_order(soid_pre)["status"])
    r = api.set_status(soid_pre, "producing")
    check("预售：待确认延发→待生产", r.get("ok"), str(r))
    r = api.set_status(soid_pre, "confirm_delay")
    check("预售：不能往回退", not r.get("ok"), str(r))
    r = api.set_status(soid_pre, "ready")
    check("预售：待生产→待发货", r.get("ok"), str(r))
    r = api.set_status(soid_pre, "bogus")
    check("非法状态被拒", not r.get("ok"), str(r))

    soid = db.add_order(spid, 1, "S002", "乙", "预存", None, order_type="stored")
    r = api.set_status(soid, "shipped")
    check("预存单挂账不发货", not r.get("ok"), str(r))
    r = api.set_status(999999, "ready")
    check("不存在订单不崩", r.get("ok") is not None, str(r))

    print("\n[6] 类型切换")
    r = api.set_order_type(ids[3], "presale")
    check("类型可改", r.get("ok"), str(r))
    check("类型已落库", api.order_detail(ids[3])["data"]["order_type"] == "presale", "")
    r = api.set_order_type(ids[3], "bogus")
    check("非法类型被拒", not r.get("ok"), str(r))

    print("\n[7] 导出预售表")
    out = os.path.join(tempfile.gettempdir(), "fx_selfcheck.docx")
    from utils.docx_export_slip import export_presale_docx
    presale = [x for x in rows if x["order_type"] == "presale"]
    n, nq = export_presale_docx("玉柏", presale, out)
    check("docx 生成", os.path.exists(out) and os.path.getsize(out) > 5000,
          f'{os.path.getsize(out) if os.path.exists(out) else 0} bytes')
    check("合并后品项数合理", 1 <= n <= len(presale), f"{n} / {len(presale)}")
    check("件数 = 预售件数合计", nq == sum(int(x.get("quantity") or 1) for x in presale),
          f'{nq} vs {sum(int(x.get("quantity") or 1) for x in presale)}')

    # 结构校验：三线表必须是 bezier 无竖线 + 表头有 top/bottom 边
    from docx import Document
    doc = Document(out)
    check("表格存在", len(doc.tables) >= 1, "")
    if doc.tables:
        t = doc.tables[0]
        check("表头 6 列", len(t.columns) == 6, str(len(t.columns)))
        from docx.oxml.ns import qn as _qn
        _shd = t.rows[0].cells[0]._tc.tcPr.find(_qn("w:shd"))
        check("表头有底色", _shd is not None and _shd.get(_qn("w:fill")) == "2B2724",
              str(_shd is not None and _shd.get(_qn("w:fill"))))
        _tbl = t._tbl.tblPr.find(_qn("w:tblBorders"))
        check("表格有框线", _tbl is not None and
              _tbl.find(_qn("w:insideV")).get(_qn("w:val")) == "single", "无框线")
        check("带 logo 图", len(doc.inline_shapes) >= 1, "没有嵌入图片")
        check("数据行 = 品项数", len(t.rows) == n + 1, f"{len(t.rows)} vs {n + 1}")

    print("\n[8] CSV 导入（含重复、脏行、GBK）")
    from utils.csv_importer import import_csv_file
    csv_path = os.path.join(tempfile.gettempdir(), "fx_selfcheck.csv")
    content = (
        "订单编号,收货人,商品名称,规格,购买数量,下单时间,买家留言,实付金额\n"
        "B001,王五,玉柏 · 青花 · 盖碗,110ml,1,2026-11-01 10:00:00,预售,980\n"
        "B001,王五,玉柏 · 青花 · 盖碗,110ml,1,2026-11-01 10:00:00,预售,980\n"
        "B002,赵六,春风祥玉 · 青花 · 杯,60ml,2,2026-11-02,预存,300\n"
        "合计,,, ,3,,,,  \n"
        "B003,孙七,九段烧 · 釉里红 · 主人杯,85ml,1,2026-11-03,,\n"
    )
    with open(csv_path, "w", encoding="gbk") as f:
        f.write(content)
    stats = import_csv_file(db, csv_path)
    check("GBK 编码可读", stats["added"] == 3, json.dumps(stats, ensure_ascii=False))
    check("重复订单号被跳过", stats["dup"] == 1, json.dumps(stats, ensure_ascii=False))
    check("汇总行被跳过", stats["added"] == 3, json.dumps(stats, ensure_ascii=False))

    rows2 = api.orders()["data"]["rows"]
    b2 = next((x for x in rows2 if x["order_no"] == "B002"), None)
    check("备注含预存 → stored", b2 and b2["order_type"] == "stored", str(b2 and b2["order_type"]))
    b3 = next((x for x in rows2 if x["order_no"] == "B003"), None)
    check("无备注 → normal", b3 and b3["order_type"] == "normal", str(b3 and b3["order_type"]))
    check("金额解析", b2 and abs((b2.get("amount") or 0) - 300) < 0.01, str(b2 and b2.get("amount")))

    print("\n[9] 商品库聚合")
    prods = api.products()["data"]
    check("商品库非空", len(prods) >= 3, str(len(prods)))
    check("窑口已解析", all(p["kiln"] for p in prods), str(prods[:2]))

    print("\n[10] 词表拆解合并（命脉：固定链接 vs 闪购简写同款要合并）")
    from utils.goods_parser import (parse_goods_name, merge_key,
                                    display_name, is_recognizable)
    fixed = parse_goods_name("玉柏窑 青花釉里红 缠枝金刚莲 盖碗 景德镇纯手工手绘茶具瓷器")
    flash = parse_goods_name("玉柏窑 青花釉里红缠枝金刚莲盖碗")
    check("固定链接拆出四要素",
          all([fixed["窑口"], fixed["工艺"], fixed["画片"], fixed["器型"]]), str(fixed))
    check("固定链接与闪购简写同键", merge_key(fixed) == merge_key(flash),
          f'{merge_key(fixed)} vs {merge_key(flash)}')
    check("规范显示名一致", display_name(fixed) == display_name(flash), "")
    bad = parse_goods_name("杯子杯子杯子")
    check("乱名字归待确认", not is_recognizable(bad), str(bad))

    print("\n[11] 按窑口导出预售表（图片/产品名/价格/数量/预售日期/备注）")
    from docx import Document as _Doc
    kbid = db.add_brand("古官窑")
    kpid = db.add_product(kbid, "古官青玉牡丹大可乐杯", 88, "", "")
    kpid2 = db.add_product(kbid, "古官青玉虞美人壶承", 128, "", "")
    db.add_order(kpid2, 1, "P100", "戊", "", "2026-11-21 09:00:00", order_type="presale",
                 goods_name="古官青玉虞美人壶承", amount=128)
    db.add_order(kpid, 1, "P101", "甲", "", "2026-11-20 10:00:00", order_type="presale",
                 goods_name="古官青玉牡丹大可乐杯", amount=88)
    db.add_order(kpid, 2, "P102", "乙", "送礼", "2026-11-22 10:00:00", order_type="presale",
                 goods_name="古官青玉牡丹大可乐杯", amount=176)
    db.add_order(kpid, 1, "P103", "丙", "", "2026-11-28 10:00:00", order_type="presale",
                 goods_name="古官青玉牡丹大可乐杯", amount=88)
    db.add_order(kpid, 5, "P104", "丁", "", "2026-11-29 10:00:00", order_type="normal",
                 goods_name="古官青玉牡丹大可乐杯", amount=440)   # 现货不进预售表
    kout = os.path.join(tempfile.gettempdir(), "fx_selfcheck_kiln.docx")
    api._ask_save = lambda name: kout
    rk = api.export_production({"kiln": "古官窑"})
    check("按窑口导出成功", rk.get("ok"), str(rk)[:200])
    dk = rk.get("data") or {}
    check("同款三单合并成 1 款（+壶承=2 款）", dk.get("count") == 2, str(dk.get("count")))
    check("件数只算预售 1+2+1+1", dk.get("qty") == 5, str(dk.get("qty")))
    check("现货单被排除", dk.get("excluded") == 1, str(dk.get("excluded")))
    if os.path.exists(kout):
        kd = _Doc(kout)
        kt = kd.tables[0]
        check("预售表 6 列", len(kt.columns) == 6, str(len(kt.columns)))
        check("预售表表头正确",
              [c.text.strip() for c in kt.rows[0].cells] ==
              ["产品图片", "产品名", "产品价格", "预售数量", "预售日期", "备注"], "")
        check("数据行 = 2", len(kt.rows) - 1 == 2, str(len(kt.rows) - 1))
        dcell = kt.rows[1].cells[4].text
        check("三个日期都留下（2026/11/xx 格式）",
              all(d in dcell for d in ("2026/11/20", "2026/11/22", "2026/11/28")), dcell)
        check("图片列有图", len(kd.inline_shapes) >= 1, str(len(kd.inline_shapes)))
        os.remove(kout)

    # 订单页的「导出预售表 · 按窑口」：全部窑口 → 一份文件里一窑一节
    rk2 = api.export_production({"group_by_kiln": True})
    check("全部窑口导出成功", rk2.get("ok"), str(rk2)[:160])
    dk2 = rk2.get("data") or {}
    check("按窑口分节（窑口数 >= 2）", (dk2.get("kilns") or 0) >= 2, str(dk2.get("kilns")))
    if os.path.exists(kout):
        kd2 = _Doc(kout)
        check("一窑一节 = 表格数等于窑口数",
              len(kd2.tables) == dk2.get("kilns"), f'{len(kd2.tables)} vs {dk2.get("kilns")}')
        os.remove(kout)
    rk3 = api.export_production({"kiln": "不存在的窑"})
    check("不存在的窑口给明确错误", not rk3.get("ok"), str(rk3.get("error")))

    print("\n[13] 产品图处理（摆正 / 压到 900px / 朱砂印章边框）")
    from PIL import Image as _Img
    from utils.image_utils import prepare_product_image
    _src = os.path.join(tempfile.gettempdir(), "fx_img.png")
    _im = _Img.new("RGBA", (1600, 1200), (255, 255, 255, 0))
    _im.paste((60, 90, 140, 255), (300, 200, 1300, 1000))
    _im.save(_src)
    _outdir = os.path.join(tempfile.gettempdir(), "fx_img_out")
    _out = prepare_product_image(_src, _outdir)
    _o = _Img.open(_out)
    check("输出 JPEG 且长边 ≤ 912（900 缩略 + 边框）", _out.endswith(".jpg") and max(_o.size) <= 912, str(_o.size))
    _px = _o.getpixel((1, 1))
    check("左上角是朱砂边框", _px[0] > 150 and _px[1] < 110 and _px[2] < 110, str(_px))
    check("透明区铺成白底", _o.getpixel((_o.width - 3, 3))[0] > 140, str(_o.getpixel((_o.width - 3, 3))))
    _pid = db.get_products()[0]["id"]
    r = api.apply_local_image(_pid, _src)
    check("挂到商品上走同一条处理链", r.get("ok") and r["data"]["path"].endswith(".jpg"), str(r)[:120])
    check("库里记的是处理后的文件",
          db.get_product(_pid)["image_path"] == r["data"]["path"], str(db.get_product(_pid)["image_path"]))
    for _f in (_src, _out, r.get("data", {}).get("path", "")):
        try:
            if _f:
                os.remove(_f)
        except OSError:
            pass

    print("\n[12] 迁移与多租户预埋")
    import sqlite3 as _sq
    _con = _sq.connect(tmp.name)
    for _t in ("brands", "products", "orders"):
        _cols = [r[1] for r in _con.execute(f"PRAGMA table_info({_t})")]
        check(f"{_t} 有 owner_id", "owner_id" in _cols, str(_cols))
    check("schema_version 有记录",
          _con.execute("select count(*) from schema_version").fetchone()[0] >= 1, "")
    _con.close()
    o = api.orders()["data"]["rows"][0]
    check("每行带 next 与状态中文名",
          isinstance(o.get("next"), list) and o.get("status_label"), str(o.get("status")))

    print("\n[15] 录单的下单日期（v1.5.4 的 DatePicker）")
    _dp = db.get_products()[0]
    r = api.save_order({"product_id": _dp["id"], "goods_name": _dp["name"],
                        "receiver_name": "日期客户", "quantity": 1,
                        "order_type": "presale", "created_at": "2026-11-25",
                        "notes": "预售"})
    check("带日期建单成功", r.get("ok"), str(r)[:120])
    _o = db.get_order(r["data"]["id"])
    check("日期落库为 2026-11-25 12:00:00", _o["created_at"] == "2026-11-25 12:00:00",
          str(_o["created_at"]))
    check("预售单初始=待确认延发", _o["status"] == "confirm_delay", str(_o["status"]))
    api.save_order({"id": _o["id"], "created_at": "2026-11-19"})
    check("改日期有效", db.get_order(_o["id"])["created_at"].startswith("2026-11-19"),
          db.get_order(_o["id"])["created_at"])
    from utils.docx_export_slip import _fmt_date
    check("导出表日期格式 2026/11/19", _fmt_date("2026-11-19 12:00:00") == "2026/11/19",
          _fmt_date("2026-11-19 12:00:00"))

    print("\n[14] 团队与权限（v1.5.4 的团队页）")
    _login_tmp = os.path.join(tempfile.gettempdir(), "fx_login.json")
    api._login_file = lambda: _login_tmp           # 别动仓库里的真实登录记录
    check("没建账号时按管理员算", api._is_admin() is True, "")

    db.add_user("boss", "1234", "老板", "admin")
    api._save_login("boss", "1234")
    check("boss 是管理员", api.whoami()["data"]["is_admin"] is True,
          str(api.whoami()["data"]))
    r = api.team_save({"username": "kf", "display_name": "客服", "password": "1234",
                       "role": "member"})
    check("加成员成功", r.get("ok"), str(r)[:120])
    kf = db.get_user_by_name("kf")
    check("新成员默认启用", (kf.get("status") or "active") == "active", str(kf.get("status")))

    api._save_login("kf", "1234")
    check("成员不是管理员", api.whoami()["data"]["is_admin"] is False, "")
    check("成员不能删单", not api.delete_orders([1]).get("ok"), "")
    check("成员不能删商品", not api.delete_product(1).get("ok"), "")
    check("成员不能清空窑口", not api.delete_kiln("古官窑").get("ok"), "")
    check("成员看不到团队名单", not api.team_list().get("ok"), "")
    check("成员不能加人", not api.team_save(
        {"username": "x", "display_name": "x", "password": "1234"}).get("ok"), "")
    _mpid = db.add_product(db.add_brand("权限测试窑"), "权限测试杯", 10, "", "")
    _moid = db.add_order(_mpid, 1, "PM01", "甲", "", None, order_type="presale")
    check("成员可以推进状态", api.set_status(_moid, "producing").get("ok"), "")
    check("成员只能看自己的操作记录",
          all(x.get("username") == "kf" for x in (api.logs(20).get("data") or [])), "")

    api._save_login("boss", "1234")
    r = api.team_save({"id": kf["id"], "username": "kf", "display_name": "客服",
                       "role": "member", "status": "disabled"})
    check("管理员能停用成员", r.get("ok"), str(r)[:120])
    check("停用后登不进来", db.login("kf", "1234") is None, "")
    _boss = db.get_user_by_name("boss")
    check("不能给自己降级", not api.team_save(
        {"id": _boss["id"], "username": "boss", "display_name": "老板",
         "role": "member", "status": "active"}).get("ok"), "")
    check("不能删自己", not api.team_delete(_boss["id"]).get("ok"), "")
    _lg = api.logs(30).get("data") or []
    check("操作记录能查到动作", len(_lg) > 0, str(len(_lg)))
    check("操作记录带人名和动作",
          all(x.get("username") is not None and x.get("action") for x in _lg), "")
    try:
        os.remove(_login_tmp)
    except OSError:
        pass

    print("\n[16] 删除可撤销（软删除 + 7 天清理）")
    api._save_login("boss", "1234")          # 删/恢复是管理员操作，先以 boss 身份
    _tp = db.add_product(db.add_brand("撤销测试窑"), "撤销测试杯", 10, "", "")
    _to = db.add_order(_tp, 1, "UN01", "撤销客户", "", None, order_type="normal")
    check("删除前能查到", any(x["id"] == _to for x in api.orders()["data"]["rows"]), "")
    r = api.delete_orders([_to])
    check("删单返回可撤销 id", (r.get("data") or {}).get("ids") == [_to], str(r)[:140])
    check("软删后列表看不到",
          all(x["id"] != _to for x in api.orders()["data"]["rows"]), "")
    r = api.restore("orders", [_to])
    check("撤销后又能看到",
          r.get("ok") and any(x["id"] == _to for x in api.orders()["data"]["rows"]), "")
    r = api.delete_products([_tp])
    check("删商品连带订单", r.get("ok") and r["data"]["orders"] >= 1, str(r)[:140])
    check("商品和订单都隐藏",
          all(p["id"] != _tp for p in db.get_products())
          and all(x["id"] != _to for x in api.orders()["data"]["rows"]), "")
    api.restore("products", [_tp])
    check("撤销商品连带恢复订单",
          any(x["id"] == _to for x in api.orders()["data"]["rows"]), "")
    with db._conn() as _c:
        _c.execute("UPDATE orders SET deleted_at='2020-01-01 00:00:00' WHERE id=?", (_to,))
    _n = db.purge_expired_deletions(7)
    check("超过 7 天的真删掉", _n >= 1 and db.get_order(_to) is None, str(_n))

    print("\n[17] 导出图片不能丢（同款多单、路径搬家）")
    import shutil as _sh
    from PIL import Image as _I2
    from utils.docx_export_slip import collect_presale_items
    from utils.image_utils import prepare_product_image as _prep, resolve_image_path as _resolve
    from config import IMAGES_DIR as _IMG
    _src2 = os.path.join(tempfile.gettempdir(), "fx_img2.png")
    _I2.new("RGB", (400, 400), (60, 90, 140)).save(_src2)
    _real = _prep(_src2, os.path.join(tempfile.gettempdir(), "fx_i2"))
    _fake_rows = [
        {"id": 1, "product_id": 1, "product_name": "古官青玉牡丹大可乐杯",
         "goods_name": "古官青玉牡丹大可乐杯", "product_image_path": "",
         "quantity": 1, "created_at": "2026-11-20 12:00:00", "order_type": "presale"},
        {"id": 2, "product_id": 2, "product_name": "古官青玉牡丹大可乐杯",
         "goods_name": "古官青玉牡丹大可乐杯", "product_image_path": _real,
         "quantity": 1, "created_at": "2026-11-21 12:00:00", "order_type": "presale"},
    ]
    _items = collect_presale_items(_fake_rows)
    check("同款两单合并成一行", len(_items) == 1, str(len(_items)))
    check("合并后图片还在（取有图那单）", bool(_items[0]["image"]), _items[0]["image"])
    _copy = os.path.join(_IMG, "fx_move_test.jpg")
    _sh.copy2(_real, _copy)
    _oldp = os.path.join(tempfile.gettempdir(), "旧目录", "fx_move_test.jpg")
    check("旧路径失效时按 data/images 同名文件兜底",
          _resolve(_oldp) == _copy, _resolve(_oldp))
    for _f in (_src2, _real, _copy):
        try:
            os.remove(_f)
        except OSError:
            pass


    print("\n" + "=" * 60)
    if FAILS:
        print(f"FAILED {len(FAILS)}")
        for f in FAILS:
            print("  -", f)
    else:
        print("ALL PASS")
    print("=" * 60)
    return 0 if not FAILS else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
