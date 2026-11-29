"""
web_api.py — pywebview JS 桥接层

约定：所有方法返回 {"ok": True, "data": ...} 或 {"ok": False, "error": str}
前端 api.js 只认这两种形状。异常绝不外泄到 JS（否则 UI 卡死无提示）。
"""
import json
import os
from datetime import datetime

import webview

from config import BASE_DIR, DATA_DIR

# 旧状态 → 新状态机（老库里的数据要能继续用）
STATUS_MAP = {
    "pending": "ready",      # 老"未发货" = 新"待发货"
    "completed": "done",
    "cancelled": "cancelled",
}


def _norm_status(s):
    return STATUS_MAP.get(s, s or "ready")


def _err(e):
    return {"ok": False, "error": f"{type(e).__name__}: {e}"}


class WebApi:
    def __init__(self, db, window=None):
        self.db = db
        self.window = window
        self.settings_path = os.path.join(DATA_DIR, "settings.json")
        self.settings = self._load_settings()

    # ── 设置 ────────────────────────────────────────────
    def _load_settings(self):
        try:
            with open(self.settings_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_settings(self):
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(self.settings_path, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=2)
            return True
        except Exception:
            return False

    def get_settings(self):
        try:
            from config import DATA_DIR, DB_PATH
            data = dict(self.settings)
            data["data_dir"] = DATA_DIR
            data["db_path"] = DB_PATH
            data["db_size"] = os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0
            return {"ok": True, "data": data}
        except Exception as e:
            return _err(e)

    def save_settings(self, s):
        try:
            if isinstance(s, dict):
                self.settings.update(s)
                self._save_settings()
            return {"ok": True}
        except Exception as e:
            return _err(e)

    def set_theme(self, name):
        """前端主题变了，同步 Windows 标题栏颜色，避免浅色界面配深色标题栏。"""
        try:
            self.settings["theme"] = name
            self._save_settings()
            self._apply_titlebar(name)
            return {"ok": True}
        except Exception as e:
            return _err(e)

    def _apply_titlebar(self, name):
        try:
            import ctypes
            user32 = ctypes.windll.user32
            dwm = ctypes.windll.dwmapi
            # 用窗口标题找句柄最稳（pywebview 的 gui 对象在不同后端字段不一样）
            hwnd = user32.FindWindowW(None, "放心预")
            if not hwnd:
                return
            if name == "light":
                v = ctypes.c_int(0)
                caption, border = 0x00F7F7F6, 0x00E6E3DE
            else:
                v = ctypes.c_int(1)
                caption, border = 0x00110F0E, 0x00201F1E
            dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(v), 4)
            c = ctypes.c_int(caption)
            dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(c), 4)
            b = ctypes.c_int(border)
            dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(b), 4)
        except Exception:
            pass

    # ── 数据 ────────────────────────────────────────────
    def _all_orders(self, keyword=""):
        rows = self.db.get_orders(keyword=keyword or None) if keyword else self.db.get_orders()
        out = []
        for r in rows:
            r = dict(r)
            r["status"] = _norm_status(r.get("status"))
            out.append(r)
        return out

    def summary(self):
        try:
            rows = self._all_orders()
            counts = {"total": len(rows)}
            for r in rows:
                counts[r["status"]] = counts.get(r["status"], 0) + 1
            todo = sum(counts.get(k, 0) for k in ("confirm", "producing", "ready"))
            return {"ok": True, "data": {"counts": counts, "todo": todo}}
        except Exception as e:
            return _err(e)

    def orders(self, filter="all", keyword=""):
        try:
            rows = self._all_orders(keyword or "")
            if filter and filter != "all":
                if filter in ("presale", "normal", "stored"):
                    rows = [r for r in rows if (r.get("order_type") or "normal") == filter]
                else:
                    rows = [r for r in rows if r["status"] == filter]

            counts = {"total": len(self._all_orders())}
            for r in self._all_orders():
                counts[r["status"]] = counts.get(r["status"], 0) + 1
            todo = sum(counts.get(k, 0) for k in ("confirm", "producing", "ready"))
            return {"ok": True, "data": {"rows": rows, "counts": counts, "todo": todo}}
        except Exception as e:
            return _err(e)

    def order_detail(self, oid):
        try:
            r = self.db.get_order(int(oid))
            if r:
                r["status"] = _norm_status(r.get("status"))
            return {"ok": True, "data": r}
        except Exception as e:
            return _err(e)

    def _manual_product(self, name="手动录入"):
        """手录订单的总要有个商品兜底；没有窑口时挂到「手动录入」下，
        但商品名仍然是用户填的那个，别让商品库里全叫「手动录入」。"""
        brands = self.db.get_brands()
        b = next((x for x in brands if x.get("name") == "手动录入"), None)
        bid = b["id"] if b else self.db.add_brand("手动录入")
        prods = self.db.get_products(brand_id=bid)
        p = next((x for x in prods if x.get("name") == name), None)
        return p["id"] if p else self.db.add_product(bid, name)

    def save_order(self, data):
        """新增或更新订单。data 带 id 就是更新。"""
        try:
            if not isinstance(data, dict):
                return {"ok": False, "error": "参数错误"}
            oid = data.get("id")
            fields = {}
            for k in ("order_no", "customer", "quantity", "notes", "status",
                      "order_type", "goods_name", "spec", "receiver_name",
                      "receiver_phone", "receiver_addr", "amount", "shop_type",
                      "ship_days"):
                if k in data and data[k] is not None and data[k] != "":
                    fields[k] = data[k]

            if "quantity" in fields:
                try:
                    fields["quantity"] = max(1, int(float(fields["quantity"])))
                except (TypeError, ValueError):
                    fields["quantity"] = 1
            if "amount" in fields:
                try:
                    fields["amount"] = float(fields["amount"])
                except (TypeError, ValueError):
                    fields["amount"] = 0

            if oid:
                if data.get("product_id"):
                    try:
                        fields["product_id"] = int(data["product_id"])
                    except (TypeError, ValueError):
                        pass
                self.db.update_order(int(oid), **fields)
                self.db.log("编辑订单", f"订单 {oid}")
                return {"ok": True, "data": {"id": int(oid)}}

            goods = (fields.get("goods_name") or "").strip()
            pid = data.get("product_id")
            products = self.db.get_products()
            bid = data.get("brand_id")
            if pid:
                pid = int(pid)
                hit = next((p for p in products if p["id"] == pid), None)
                if hit and not goods:
                    fields["goods_name"] = hit.get("name") or ""
            elif bid:
                bid = int(bid)
                hit = next((p for p in products
                            if p.get("brand_id") == bid and (p.get("name") or "").strip() == goods), None)
                pid = hit["id"] if hit else None
                if pid is None and goods:
                    try:
                        price = float(fields.get("amount") or 0)
                    except (TypeError, ValueError):
                        price = 0.0
                    pid = self.db.add_product(bid, goods, price=price)
            elif goods:
                hit = next((p for p in products if (p.get("name") or "").strip() == goods), None)
                pid = hit["id"] if hit else None
            if pid is None:
                pid = self._manual_product(goods or "手动录入")
            fields.setdefault("customer", "")
            fields.setdefault("order_no", "")
            new_id = self.db.add_order(product_id=pid, **fields)
            self.db.log("新增订单", f"{fields.get('order_no') or new_id}")
            return {"ok": True, "data": {"id": new_id}}
        except Exception as e:
            return _err(e)

    def delete_order(self, oid):
        try:
            self.db.delete_order(int(oid))
            self.db.log("删除订单", f"订单 {oid}")
            return {"ok": True}
        except Exception as e:
            return _err(e)

    def save_product(self, data):
        """新建 / 编辑商品。商品必须挂在一个窑口下：
        优先 brand_id，没有就按 brand_name 找（找不到就建），都没有才落到「手动录入」。"""
        try:
            if not isinstance(data, dict):
                return {"ok": False, "error": "参数错误"}
            pid = data.get("id")
            name = (data.get("name") or "").strip()
            if not name:
                return {"ok": False, "error": "商品名不能为空"}
            try:
                price = float(data.get("price") or 0)
            except (TypeError, ValueError):
                price = 0.0
            notes = (data.get("notes") or "").strip()
            image_path = data.get("image_path") or ""

            bid = data.get("brand_id")
            brand_name = (data.get("brand_name") or "").strip()
            if not bid and brand_name:
                hit = next((b for b in self.db.get_brands()
                            if (b.get("name") or "").strip() == brand_name), None)
                bid = hit["id"] if hit else self.db.add_brand(brand_name)
            if not bid:
                b = next((x for x in self.db.get_brands() if x.get("name") == "手动录入"), None)
                bid = b["id"] if b else self.db.add_brand("手动录入")

            if pid:
                fields = {"name": name, "price": price, "notes": notes, "brand_id": int(bid)}
                if image_path:
                    fields["image_path"] = image_path
                self.db.update_product(int(pid), **fields)
                self.db.log("编辑商品", name)
                return {"ok": True, "data": {"id": int(pid)}}
            new_id = self.db.add_product(int(bid), name, price=price,
                                         notes=notes, image_path=image_path)
            self.db.log("新增商品", name)
            return {"ok": True, "data": {"id": new_id}}
        except Exception as e:
            return _err(e)

    def apply_local_image(self, product_id, path):
        """手工选的本地图直接挂到商品上（找图的兜底）。"""
        try:
            if not path or not os.path.exists(path):
                return {"ok": False, "error": "文件不存在"}
            if product_id:
                self.db.update_product(int(product_id), image_path=path)
                self.db.log("上传图", f"商品 {product_id}")
            return {"ok": True, "data": {"path": path}}
        except Exception as e:
            return _err(e)

    def delete_product(self, pid):
        try:
            self.db.delete_product(int(pid))
            return {"ok": True}
        except Exception as e:
            return _err(e)

    def delete_products(self, ids):
        """批量删商品。products 上的外键是 ON DELETE CASCADE，
        删商品会把它下面的订单一起删掉，所以先告诉前端会带走多少单。"""
        try:
            ids = [int(x) for x in (ids or [])]
            if not ids:
                return {"ok": False, "error": "没有选中商品"}
            counts = self.db.order_counts_by_product()
            affected = sum(counts.get(i, 0) for i in ids)
            for i in ids:
                self.db.delete_product(i)
            self.db.log("删商品", f"{len(ids)} 个商品，连带 {affected} 单订单")
            return {"ok": True, "data": {"products": len(ids), "orders": affected}}
        except Exception as e:
            return _err(e)

    def product_order_counts(self, ids):
        """删除前先问一句：这些商品下面还有多少单。"""
        try:
            counts = self.db.order_counts_by_product()
            ids = [int(x) for x in (ids or [])]
            return {"ok": True, "data": {"orders": sum(counts.get(i, 0) for i in ids)}}
        except Exception as e:
            return _err(e)

    def purge_orphan_products(self):
        """一键清掉没有订单的商品。"""
        try:
            n = self.db.purge_orphan_products()
            if n:
                self.db.log("清理商品", f"删掉 {n} 个没有订单的商品")
            return {"ok": True, "data": {"removed": n}}
        except Exception as e:
            return _err(e)

    def delete_orders(self, ids):
        """批量删订单。"""
        try:
            ids = [int(x) for x in (ids or [])]
            if not ids:
                return {"ok": False, "error": "没有选中订单"}
            n = self.db.delete_orders(ids)
            self.db.log("删订单", f"批量删 {n} 单")
            return {"ok": True, "data": {"deleted": n}}
        except Exception as e:
            return _err(e)

    def delete_kiln(self, kiln):
        """清空一个窑口：删掉该窑口名下所有商品（连带其订单）。"""
        try:
            kiln = (kiln or "").strip()
            if not kiln:
                return {"ok": False, "error": "没指定窑口"}
            rows = self.db.get_products()
            counts = self.db.order_counts_by_product()
            ids, orders = [], 0
            brand = next((b for b in self.db.get_brands()
                          if (b.get("name") or "").strip() == kiln), None)
            bid = brand["id"] if brand else None
            for p in rows:
                name = p.get("name") or ""
                if bid and p.get("brand_id") == bid:
                    hit = True
                else:
                    k = name.split("·")[0].strip() if "·" in name else "—"
                    hit = (k == kiln)
                if hit:
                    ids.append(p["id"])
                    orders += counts.get(p["id"], 0)
            for i in ids:
                self.db.delete_product(i)
            self.db.log("清空窑口", f"{kiln}：{len(ids)} 个商品，{orders} 单")
            return {"ok": True, "data": {"products": len(ids), "orders": orders}}
        except Exception as e:
            return _err(e)

    def pick_image(self):
        """选一张产品图，复制到 data/images，返回可写进库的相对路径。"""
        try:
            import shutil
            import uuid
            res = self.window.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=False,
                file_types=("图片 (*.png;*.jpg;*.jpeg;*.webp)", "所有文件 (*.*)"))
            if not res:
                return {"ok": False, "error": "已取消"}
            src = res[0] if isinstance(res, (list, tuple)) else res
            ext = os.path.splitext(src)[1].lower()
            from config import IMAGES_DIR
            os.makedirs(IMAGES_DIR, exist_ok=True)
            dest = os.path.join(IMAGES_DIR, f"{uuid.uuid4().hex[:12]}{ext}")
            shutil.copy2(src, dest)
            return {"ok": True, "data": {"path": dest}}
        except Exception as e:
            return _err(e)

    def set_status(self, oid, status):
        try:
            allowed = {"confirm", "producing", "ready", "stored", "shipped", "done", "cancelled"}
            if status not in allowed:
                return {"ok": False, "error": f"非法状态: {status}"}
            self.db.update_order(int(oid), status=status)
            self.db.log("改状态", f"订单 {oid} → {status}")
            return {"ok": True}
        except Exception as e:
            return _err(e)

    def set_order_type(self, oid, otype):
        try:
            if otype not in ("normal", "presale", "stored"):
                return {"ok": False, "error": f"非法类型: {otype}"}
            self.db.update_order(int(oid), order_type=otype)
            return {"ok": True}
        except Exception as e:
            return _err(e)

    def brands(self):
        """窑口列表（含商品数），给「新建商品 / 新建订单」的下拉用。"""
        try:
            counts = {}
            for p in self.db.get_products():
                counts[p["brand_id"]] = counts.get(p["brand_id"], 0) + 1
            out = [{"id": b["id"], "name": b["name"],
                    "products": counts.get(b["id"], 0)} for b in self.db.get_brands()]
            out.sort(key=lambda x: x["name"])
            return {"ok": True, "data": out}
        except Exception as e:
            return _err(e)

    def save_brand(self, data):
        """新建 / 改名窑口。"""
        try:
            if not isinstance(data, dict):
                return {"ok": False, "error": "参数错误"}
            name = (data.get("name") or "").strip()
            if not name:
                return {"ok": False, "error": "窑口名不能为空"}
            bid = data.get("id")
            if bid:
                self.db.update_brand(int(bid), name)
                self.db.log("编辑窑口", name)
                return {"ok": True, "data": {"id": int(bid)}}
            for b in self.db.get_brands():
                if (b.get("name") or "").strip() == name:
                    return {"ok": False, "error": "这个窑口已经有了"}
            new_id = self.db.add_brand(name)
            self.db.log("新增窑口", name)
            return {"ok": True, "data": {"id": new_id}}
        except Exception as e:
            return _err(e)

    def products(self):
        """同名商品合并显示，但把同名的所有 id 都带上——删的时候要删全，
        只删第一个会留下看不见的壳。order_count 是订单数，不是商品记录数。
        窑口优先取商品的 brand（新建商品时选的），老数据没有 brand 才退回按名字拆。"""
        try:
            rows = self.db.get_products()
            counts = self.db.order_counts_by_product()
            brand_name = {b["id"]: b["name"] for b in self.db.get_brands()}
            seen = {}
            for p in rows:
                name = p.get("name") or ""
                kiln = brand_name.get(p.get("brand_id")) or (
                    name.split("·")[0].strip() if "·" in name else "—")
                key = (kiln, name)
                if key not in seen:
                    seen[key] = {
                        "id": p["id"], "ids": [], "kiln": kiln, "name": name,
                        "notes": p.get("notes") or "",
                        "image_path": p.get("image_path") or "",
                        "thumb": self._thumb(p.get("image_path") or ""),
                        "order_count": 0,
                    }
                seen[key]["ids"].append(p["id"])
                seen[key]["order_count"] += counts.get(p["id"], 0)
            return {"ok": True, "data": list(seen.values())}
        except Exception as e:
            return _err(e)

    @staticmethod
    def _thumb(path, size=96):
        """WebView2 不允许 file:// 页面读本地文件（实测三个路径全 FAILED），
        所以缩略图一律转成 base64 data URL 传给前端。"""
        if not path or not os.path.exists(path):
            return ""
        try:
            import base64
            import io
            from PIL import Image
            img = Image.open(path)
            if img.mode != "RGB":
                img = img.convert("RGB")
            img.thumbnail((size * 2, size * 2), Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=82, optimize=True)
            return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
        except Exception:
            return ""

    def kilns(self):
        """按窑口聚合：这个窑口有哪些商品、各多少单、待生产多少件。
        窑口取商品名的第一段（「玉柏 · 青花 · 盖碗」→ 玉柏）。"""
        try:
            orders = self._all_orders()
            buckets = {}
            # 窑口以「商品所属的窑口」为准；老数据没有 brand 才退回按商品名首段拆
            brand_name = {b["id"]: b["name"] for b in self.db.get_brands()}
            prods = self.db.get_products()

            def bucket(kiln):
                if kiln not in buckets:
                    buckets[kiln] = {"name": kiln, "products": {}, "orders": 0, "pending": 0}
                return buckets[kiln]

            prod_kiln = {p["id"]: brand_name.get(p.get("brand_id")) for p in prods}
            prod_title = {p["id"]: (p.get("name") or "") for p in prods}
            for o in orders:
                pid = o.get("product_id")
                raw = (o.get("goods_name") or prod_title.get(pid)
                       or o.get("product_name") or "未命名商品").strip()
                parts = [x.strip() for x in raw.split("·") if x.strip()]
                bn = prod_kiln.get(pid)
                if bn:
                    kiln = bn
                    product = raw[len(bn):].lstrip(" ·") if raw.startswith(bn) else raw
                else:
                    kiln = parts[0] if len(parts) > 1 else "未标注窑口"
                    product = " · ".join(parts[1:]) if len(parts) > 1 else raw

                b = bucket(kiln)
                b["orders"] += 1
                item = b["products"].setdefault(product, {
                    "name": product, "orders": 0, "pending": 0, "specs": set(),
                })
                item["orders"] += 1
                if o["status"] in ("confirm", "producing"):
                    item["pending"] += int(o.get("quantity") or 1)
                    b["pending"] += int(o.get("quantity") or 1)
                if o.get("spec"):
                    item["specs"].add(o["spec"])

            out = []
            for b in buckets.values():
                prods = []
                for it in b["products"].values():
                    prods.append({
                        "name": it["name"],
                        "orders": it["orders"],
                        "pending": it["pending"],
                        "specs": sorted(it["specs"]),
                    })
                prods.sort(key=lambda x: (-x["pending"], -x["orders"]))
                out.append({
                    "name": b["name"],
                    "orders": b["orders"],
                    "pending": b["pending"],
                    "products": prods,
                })
            out.sort(key=lambda x: (-x["pending"], -x["orders"]))
            return {"ok": True, "data": out}
        except Exception as e:
            return _err(e)

    def imports(self):
        try:
            rows = self.db.get_logs(limit=100)
            out = [r for r in rows if "导入" in (r.get("action") or "")]
            return {"ok": True, "data": out}
        except Exception as e:
            return _err(e)

    # ── 文件 ────────────────────────────────────────────
    def open_path(self, path):
        try:
            if path and os.path.exists(path):
                os.startfile(path)  # noqa: S606
                return {"ok": True}
            return {"ok": False, "error": "文件不存在"}
        except Exception as e:
            return _err(e)

    def export_production(self, opts=None):
        try:
            opts = opts or {}
            kiln = opts.get("kiln") or ""
            ids = opts.get("ids") or []

            rows = self._all_orders()
            if ids:
                idset = {int(i) for i in ids}
                rows = [r for r in rows if r["id"] in idset]
            if kiln:
                rows = [r for r in rows
                        if (r.get("goods_name") or "").split("·")[0].strip() == kiln
                        and r["status"] == "producing"]
            if not rows:
                return {"ok": False, "error": "这个窑口还没有「客户已同意延发」的单，先确认延发再导出"}

            default = f"{kiln or '全部'}_生产单_{datetime.now():%Y%m%d}.docx"
            path = self._ask_save(default)
            if not path:
                return {"ok": False, "error": "已取消"}

            from utils.docx_export_slip import export_production_docx
            count = export_production_docx(kiln or "生产单", rows, path)
            return {"ok": True, "data": {"path": path, "count": count}}
        except Exception as e:
            return _err(e)

    def _ask_save(self, filename):
        try:
            res = self.window.create_file_dialog(
                webview.SAVE_DIALOG, directory=str(BASE_DIR),
                save_filename=filename, file_types=("Word 文档 (*.docx)",))
            if isinstance(res, (list, tuple)):
                return res[0] if res else None
            return res
        except Exception:
            return os.path.join(BASE_DIR, filename)

    def import_csv(self):
        try:
            res = self.window.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=False,
                file_types=("CSV 文件 (*.csv)", "所有文件 (*.*)"))
            if not res:
                return {"ok": False, "error": "已取消"}
            path = res[0] if isinstance(res, (list, tuple)) else res
            from utils.csv_importer import import_csv_file
            stats = import_csv_file(self.db, path)
            self.db.log("导入订单", f"{os.path.basename(path)}：新增 {stats['added']}，跳过 {stats['dup']}")
            return {"ok": True, "data": stats}
        except Exception as e:
            return _err(e)

    def save_file(self, name, b64):
        try:
            import base64
            path = os.path.join(DATA_DIR, os.path.basename(name))
            with open(path, "wb") as f:
                f.write(base64.b64decode(b64))
            return {"ok": True, "data": {"path": path}}
        except Exception as e:
            return _err(e)
