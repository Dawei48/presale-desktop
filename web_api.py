"""
web_api.py — pywebview JS 桥接层

约定：所有方法返回 {"ok": True, "data": ...} 或 {"ok": False, "error": str}
前端 api.js 只认这两种形状。异常绝不外泄到 JS（否则 UI 卡死无提示）。
"""
import functools
import json
import os
from datetime import datetime

import webview

from config import BASE_DIR, DATA_DIR

# 四步状态机：预售单走全程，现货只走后两步，预存单挂账不推进
STATUS_FLOW = ["confirm_delay", "producing", "ready", "shipped"]
STATUS_LABEL = {
    "confirm_delay": "待确认延发",
    "producing": "待生产",
    "ready": "待发货",
    "shipped": "已发货",
}

# 老库里的历史状态 → 四步
STATUS_MAP = {
    "pending": "ready", "confirm": "ready", "stored": "ready",
    "cancelled": "ready", "done": "shipped", "completed": "shipped",
}


def _norm_status(s):
    return STATUS_MAP.get(s, s or "ready")


def _allowed_next(order):
    """这一单现在还能往哪走。界面上的状态胶囊就按这个出选项。

    · 预存单是挂账：不生产、不发货，没有下一步
    · 现货：待发货 → 已发货
    · 预售：待确认延发 → 待生产 → 待发货 → 已发货（允许跳步，客户直接同意就别逼人点两次）
    · 已发货不回退：退货就删单或改动订单，避免状态来回打架
    """
    cur = _norm_status(order.get("status"))
    otype = order.get("order_type") or "normal"
    if otype == "stored" or cur == "shipped":
        return []
    if otype != "presale":
        return [s for s in ("ready", "shipped") if s != cur]
    i = STATUS_FLOW.index(cur) if cur in STATUS_FLOW else 2
    return STATUS_FLOW[i + 1:]


def _err(e):
    return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def _admin_only(fn):
    """只有管理员能做的事：删单、删商品、清空窑口、改设置、管团队。

    前端会隐藏按钮，但权限必须在后端兜一层——隐藏按钮不是权限。
    """
    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        if not self._is_admin():
            return {"ok": False, "error": "只有管理员能做这个操作"}
        return fn(self, *args, **kwargs)
    return wrapper


class WebApi:
    def __init__(self, db, window=None):
        self._db = db
        self._window = window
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

    # ══ 账号：完全照旧版逻辑 ══
    # 旧版是三个字段：username（英文，登录用）+ display_name（中文，界面显示）+ password
    # 并且把凭据存 data/.last_login.json，下次打开自动登录，主动退出才清除。
    _LOGIN_FILE = None

    def _login_file(self):
        from config import DATA_DIR
        return os.path.join(DATA_DIR, ".last_login.json")

    def _save_login(self, username, password):
        try:
            with open(self._login_file(), "w", encoding="utf-8") as f:
                json.dump({"username": username, "password": password}, f)
        except OSError:
            pass

    def _read_saved_login(self):
        try:
            with open(self._login_file(), encoding="utf-8") as f:
                d = json.load(f)
            return d.get("username"), d.get("password")
        except (OSError, ValueError):
            return None

    def _clear_login(self):
        try:
            os.remove(self._login_file())
        except OSError:
            pass

    def _log(self, action, details=""):
        """写操作日志时自动带上是哪个账号干的——操作记录页要按人筛。"""
        try:
            me = self._me() or {}
            self._db.log(action, details, user_id=me.get("id"),
                         username=me.get("username") or "")
        except Exception:
            pass

    def _me(self):
        """当前操作人：认 .last_login.json 里记的账号，查库拿最新角色。"""
        try:
            saved = self._read_saved_login()
            if not saved or not saved[0]:
                return None
            return self._db.get_user_by_name(saved[0])
        except Exception:
            return None

    def _is_admin(self):
        """没建过任何账号时（首次使用）按管理员算，否则只看 role。"""
        try:
            if not self._db.has_users():
                return True
            me = self._me()
            return bool(me and (me.get("role") or "member") == "admin"
                        and (me.get("status") or "active") == "active")
        except Exception:
            return False

    def whoami(self):
        try:
            me = self._me() or {}
            return {"ok": True, "data": {
                "username": me.get("username", ""),
                "name": me.get("display_name", ""),
                "role": me.get("role", ""),
                "is_admin": self._is_admin(),
            }}
        except Exception as e:
            return _err(e)

    def boot_state(self):
        """打开软件时问一句：要不要自动登录，还是要建账号。"""
        try:
            users = self._db.get_users()
            has = bool(users)
            saved = self._read_saved_login()
            if has and saved:
                u = self._db.login(saved[0] or "", saved[1] or "")
                if u:
                    return {"ok": True, "data": {
                        "auto": True,
                        "username": u["username"],
                        "name": u["display_name"],
                    }}
            return {"ok": True, "data": {
                "auto": False,
                "has": has,
                "username": users[0]["username"] if users else "",
                "name": users[0]["display_name"] if users else "",
            }}
        except Exception as e:
            return _err(e)

    def register(self, username, display_name, password):
        """建管理员账号：用户名（英文）+ 显示名（中文）+ 密码。照旧版。"""
        try:
            username = (username or "").strip()
            display_name = (display_name or "").strip()
            password = password or ""
            if not username:
                return {"ok": False, "error": "用户名不能为空"}
            if not display_name:
                return {"ok": False, "error": "显示名称不能为空"}
            if len(password) < 4:
                return {"ok": False, "error": "密码至少 4 位"}
            if self._db.user_exists(username):
                return {"ok": False, "error": "这个用户名已经用过了"}
            self._db.add_user(username, password, display_name, "admin")
            self._log("系统初始化", f"创建管理员: {username}")
            self._save_login(username, password)       # 建完直接记住，下次自动进
            return {"ok": True, "data": {"username": username, "name": display_name}}
        except Exception as e:
            return _err(e)

    def login(self, username, password):
        try:
            u = self._db.login((username or "").strip(), password or "")
            if not u:
                return {"ok": False, "error": "用户名或密码不对"}
            self._save_login(u["username"], password)  # 记住，下次自动登录
            return {"ok": True, "data": {"username": u["username"], "name": u["display_name"]}}
        except Exception as e:
            return _err(e)

    @_admin_only
    def team_list(self):
        try:
            rows = self._db.list_users()
            me = self._me() or {}
            for r in rows:
                r["is_me"] = (r["id"] == me.get("id"))
            return {"ok": True, "data": rows}
        except Exception as e:
            return _err(e)

    @_admin_only
    def team_save(self, payload):
        """新增成员 / 改显示名 / 改角色 / 停用启用 / 重置密码，一个入口。

        payload: {id?, username, display_name, role, password?, status?}
        """
        try:
            d = payload or {}
            uid = d.get("id")
            username = (d.get("username") or "").strip()
            display = (d.get("display_name") or "").strip()
            role = d.get("role") or "member"
            pwd = d.get("password") or ""
            status = d.get("status") or "active"
            if role not in ("admin", "member"):
                return {"ok": False, "error": "角色只有管理员/成员"}
            if status not in ("active", "disabled"):
                return {"ok": False, "error": "状态只有启用/停用"}
            me = self._me() or {}

            if uid:
                uid = int(uid)
                old = self._db.get_user(uid)
                if not old:
                    return {"ok": False, "error": "成员不存在"}
                # 不能把自己降级或停用，避免把最后一把钥匙锁在屋里
                if uid == me.get("id") and (role != "admin" or status != "active"):
                    return {"ok": False, "error": "不能降级或停用自己"}
                if old.get("role") == "admin" and role != "admin" and self._db.count_admins() <= 1:
                    return {"ok": False, "error": "至少要留一个管理员"}
                self._db.update_user(uid, display_name=display or old["display_name"],
                                     role=role, password=pwd or None)
                self._db.set_user_status(uid, status)
                self._log("改成员", f"{old['username']} → {role}/{status}")
                return {"ok": True, "data": {"id": uid}}
            # 新增
            if not username or not display:
                return {"ok": False, "error": "用户名和显示名都要填"}
            if len(pwd) < 4:
                return {"ok": False, "error": "密码至少 4 位"}
            if self._db.user_exists(username):
                return {"ok": False, "error": "这个用户名已经用过了"}
            bid = self._db.add_user(username, pwd, display, role)
            self._log("加成员", f"{username}（{role}）")
            return {"ok": True, "data": {"id": bid}}
        except Exception as e:
            return _err(e)

    @_admin_only
    def team_delete(self, uid):
        try:
            uid = int(uid)
            me = self._me() or {}
            if uid == me.get("id"):
                return {"ok": False, "error": "不能删自己"}
            u = self._db.get_user(uid)
            if not u:
                return {"ok": False, "error": "成员不存在"}
            if u.get("role") == "admin" and self._db.count_admins() <= 1:
                return {"ok": False, "error": "至少要留一个管理员"}
            self._db.delete_user(uid)
            self._log("删成员", u["username"])
            return {"ok": True}
        except Exception as e:
            return _err(e)

    def logs(self, limit=50, username="", action=""):
        """操作记录：谁在什么时候改了什么。普通成员也能看，但只看自己的。"""
        try:
            me = self._me() or {}
            if not self._is_admin():
                username = me.get("username", "")
            return {"ok": True, "data": self._db.get_logs(
                int(limit or 50), username or "", action or "")}
        except Exception as e:
            return _err(e)

    def logout(self):
        """主动退出：清掉记住的凭据，下次就要重新登录。"""
        try:
            self._clear_login()
            return {"ok": True}
        except Exception as e:
            return _err(e)

    @_admin_only
    def set_owner(self, name):
        """设这台电脑是谁在用。只记名字，不要密码——一个人自己用的工具，
        加密码只是给自己添麻烦。"""
        try:
            name = (name or "").strip()
            if not name:
                return {"ok": False, "error": "名字不能为空"}
            self.settings["owner"] = name
            self._save_settings()
            return {"ok": True, "data": {"owner": name}}
        except Exception as e:
            return _err(e)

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

    @_admin_only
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
        rows = self._db.get_orders(keyword=keyword or None) if keyword else self._db.get_orders()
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
            # 待办 = 还没发货的全部（待确认延发 + 待生产 + 待发货）
            todo = sum(counts.get(k, 0) for k in ("confirm_delay", "producing", "ready"))
            # 今天要报窑口：预售且还没发货的单
            to_kiln = len([r for r in rows
                           if (r.get("order_type") or "normal") == "presale"
                           and r["status"] != "shipped"])
            return {"ok": True, "data": {"counts": counts, "todo": todo,
                                         "to_kiln": to_kiln}}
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

            # 每行带上「下一步能去哪」，界面直接出状态胶囊，不用前端复制一套状态机
            for r in rows:
                r["next"] = _allowed_next(r)
                r["status_label"] = STATUS_LABEL.get(r["status"], r["status"])

            counts = {"total": len(self._all_orders())}
            for r in self._all_orders():
                counts[r["status"]] = counts.get(r["status"], 0) + 1
            todo = sum(counts.get(k, 0) for k in ("confirm_delay", "producing", "ready"))
            to_kiln = len([r for r in self._all_orders()
                           if (r.get("order_type") or "normal") == "presale"
                           and r["status"] != "shipped"])
            return {"ok": True, "data": {"rows": rows, "counts": counts,
                                         "todo": todo, "to_kiln": to_kiln,
                                         "labels": STATUS_LABEL}}
        except Exception as e:
            return _err(e)

    def order_detail(self, oid):
        try:
            r = self._db.get_order(int(oid))
            if r:
                r["status"] = _norm_status(r.get("status"))
            return {"ok": True, "data": r}
        except Exception as e:
            return _err(e)

    def _manual_product(self):
        """手录订单总要挂个商品；没有就用「手动录入」兜底。"""
        brands = self._db.get_brands()
        b = next((x for x in brands if x.get("name") == "手动录入"), None)
        bid = b["id"] if b else self._db.add_brand("手动录入")
        prods = self._db.get_products(brand_id=bid)
        p = next((x for x in prods if x.get("name") == "手动录入"), None)
        return p["id"] if p else self._db.add_product(bid, "手动录入")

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
            # 下单日期：表单给的是 YYYY-MM-DD，补个中午 12 点落库，
            # 预售表按日期显示不受影响，也不会出现 00:00 看着像导入的数据
            day = str(data.get("created_at") or "").strip()
            if day:
                fields["created_at"] = day if len(day) > 10 else f"{day} 12:00:00"

            if oid:
                self._db.update_order(int(oid), **fields)
                self._log("编辑订单", f"订单 {oid}")
                return {"ok": True, "data": {"id": int(oid)}}

            # 前端在下拉里选的是「产品」，直接把 product_id 传过来——
            # 以前这里只按商品名字符串匹配，选中的产品被丢掉，订单又落回假窑口。
            pid = data.get("product_id")
            prod = self._db.get_product(int(pid)) if pid else None

            if prod is None:
                goods = (fields.get("goods_name") or "").strip()
                if goods:
                    hit = next((p for p in self._db.get_products()
                                if (p.get("name") or "").strip() == goods), None)
                    if hit:
                        prod = hit
                if prod is None:
                    pid = self._manual_product()
                    fields.setdefault("goods_name", goods or "未命名商品")

            if prod:
                pid = prod["id"]
                # 订单里存商品全名，列表和导出单才不会显示空白
                fields.setdefault("goods_name", prod["name"])

            # 手动录入也要按备注自动分类，跟导入一套规则：
            # 备注含「预售」→ 待报窑口；含「预存」→ 预存挂账；否则现货
            if not fields.get("order_type") or not fields.get("status"):
                from utils.csv_importer import detect_order_type
                ot = fields.get("order_type") or detect_order_type(fields.get("notes", ""))
                fields.setdefault("order_type", ot)
                fields.setdefault("status",
                                  "confirm_delay" if ot == "presale" else "ready")

            fields.setdefault("customer", "")
            fields.setdefault("order_no", "")
            new_id = self._db.add_order(product_id=pid, **fields)
            self._log("新增订单", f"{fields.get('order_no') or new_id}")
            return {"ok": True, "data": {"id": new_id}}
        except Exception as e:
            return _err(e)

    @_admin_only
    def delete_order(self, oid):
        try:
            oid = int(oid)
            self._db.delete_order(oid)
            self._log("删除订单", f"订单 {oid}（可撤销）")
            return {"ok": True, "data": {"ids": [oid], "kind": "orders"}}
        except Exception as e:
            return _err(e)

    def save_product(self, data):
        """新建/编辑商品。

        窑口的归属按这个顺序定：明确给了 brand_id 就用它；给了窑口名就按名找、
        没有就建；都没给才从商品名第一段猜。绝不硬塞进「手动录入」这种假窑口
        ——那样用户就没法「先建窑口、再建这个窑口的产品」了。
        """
        try:
            if not isinstance(data, dict):
                return {"ok": False, "error": "参数错误"}
            pid = data.get("id")
            name = (data.get("name") or "").strip()
            if not name:
                return {"ok": False, "error": "商品名不能为空"}

            price = data.get("price")
            price = float(price) if price not in (None, "") else 0.0

            if pid:
                fields = {"name": name,
                          "notes": data.get("notes") or "",
                          "image_path": data.get("image_path") or "",
                          "price": price}
                if data.get("brand_id"):
                    fields["brand_id"] = int(data["brand_id"])
                self._db.update_product(int(pid), **fields)
                return {"ok": True, "data": {"id": int(pid)}}

            bid = self._resolve_brand(data.get("brand_id"), data.get("kiln"), name)
            new_id = self._db.add_product(bid, name, price=price,
                                         notes=data.get("notes") or "",
                                         image_path=data.get("image_path") or "")
            return {"ok": True, "data": {"id": new_id}}
        except Exception as e:
            return _err(e)

    def _resolve_brand(self, brand_id, kiln, goods_name=""):
        """定窑口：brand_id > 窑口名 > 从商品名第一段猜 > 未分类。"""
        if brand_id:
            return int(brand_id)
        kiln = (kiln or "").strip()
        if not kiln and goods_name and "·" in goods_name:
            kiln = goods_name.split("·")[0].strip()
        if not kiln:
            kiln = "未分类"
        for b in self._db.get_brands():
            if (b.get("name") or "").strip() == kiln:
                return b["id"]
        return self._db.add_brand(kiln)

    @_admin_only
    def save_brand(self, name):
        """新建窑口。先有窑口，才好在它下面建产品。"""
        try:
            name = (name or "").strip()
            if not name:
                return {"ok": False, "error": "窑口名不能为空"}
            for b in self._db.get_brands():
                if (b.get("name") or "").strip() == name:
                    return {"ok": False, "error": f"已经有叫「{name}」的窑口了"}
            bid = self._db.add_brand(name)
            self._log("建窑口", name)
            return {"ok": True, "data": {"id": bid, "name": name}}
        except Exception as e:
            return _err(e)

    def brands(self):
        """窑口列表（含每个窑口的产品数）。"""
        try:
            prods = self._db.get_products()
            cnt = {}
            for p in prods:
                cnt[p["brand_id"]] = cnt.get(p["brand_id"], 0) + 1
            rows = [{"id": b["id"], "name": b["name"],
                     "products": cnt.get(b["id"], 0)} for b in self._db.get_brands()]
            return {"ok": True, "data": rows}
        except Exception as e:
            return _err(e)

    def thumb(self, path, size=72):
        """给界面用的极小缩略图（base64 data URL）。

        为什么不在页面里直接引用文件路径：页面是从本地 HTTP 服务加载的，
        file:// 会被拦。返回 64~72px 的小 JPEG，一次几 KB，列表几十行也不卡。
        结果按「路径+尺寸」缓存在 data/cache/thumbs/，第二次直接读。
        """
        try:
            import base64
            import hashlib
            if not path or not os.path.exists(path):
                return {"ok": False, "error": "图不存在"}
            from config import DATA_DIR
            size = max(32, min(int(size or 72), 256))
            cache = os.path.join(DATA_DIR, "cache", "thumbs")
            os.makedirs(cache, exist_ok=True)
            key = hashlib.md5(f"{path}|{os.path.getmtime(path)}|{size}".encode()).hexdigest()[:16]
            dest = os.path.join(cache, f"{key}_{size}.jpg")
            if not os.path.exists(dest):
                from PIL import Image
                with Image.open(path) as im:
                    im = im.convert("RGB")
                    im.thumbnail((size, size), Image.LANCZOS)
                    im.save(dest, "JPEG", quality=80, optimize=True)
            with open(dest, "rb") as f:
                b64 = base64.b64encode(f.read()).decode()
            return {"ok": True, "data": "data:image/jpeg;base64," + b64}
        except Exception as e:
            return _err(e)

    def apply_local_image(self, product_id, path):
        """手工指定的本地图挂到商品上：同样走压缩+印章边框，再收进 data/images。"""
        try:
            if not path or not os.path.exists(path):
                return {"ok": False, "error": "文件不存在"}
            from config import IMAGES_DIR
            from utils.image_utils import prepare_product_image
            dest = prepare_product_image(
                path, IMAGES_DIR, seal_border=self.settings.get("seal_border", True))
            if product_id:
                self._db.update_product(int(product_id), image_path=dest)
                self._log("上传图", f"商品 {product_id}")
            return {"ok": True, "data": {"path": dest}}
        except Exception as e:
            return _err(e)

    @_admin_only
    def delete_product(self, pid):
        try:
            pid = int(pid)
            self._db.delete_product(pid)
            self._log("删商品", f"商品 {pid}（可撤销）")
            return {"ok": True, "data": {"ids": [pid], "kind": "products"}}
        except Exception as e:
            return _err(e)

    @_admin_only
    def delete_products(self, ids):
        """批量删商品。products 上的外键是 ON DELETE CASCADE，
        删商品会把它下面的订单一起删掉，所以先告诉前端会带走多少单。"""
        try:
            ids = [int(x) for x in (ids or [])]
            if not ids:
                return {"ok": False, "error": "没有选中商品"}
            counts = self._db.order_counts_by_product()
            affected = sum(counts.get(i, 0) for i in ids)
            for i in ids:
                self._db.delete_product(i)
            self._log("删商品", f"{len(ids)} 个商品，连带 {affected} 单订单（可撤销）")
            return {"ok": True, "data": {"products": len(ids), "orders": affected,
                                         "ids": ids, "kind": "products"}}
        except Exception as e:
            return _err(e)

    def product_order_counts(self, ids):
        """删除前先问一句：这些商品下面还有多少单。"""
        try:
            counts = self._db.order_counts_by_product()
            ids = [int(x) for x in (ids or [])]
            return {"ok": True, "data": {"orders": sum(counts.get(i, 0) for i in ids)}}
        except Exception as e:
            return _err(e)

    @_admin_only
    def purge_orphan_products(self):
        """一键清掉没有订单的商品。"""
        try:
            n = self._db.purge_orphan_products()
            if n:
                self._log("清理商品", f"删掉 {n} 个没有订单的商品")
            return {"ok": True, "data": {"removed": n}}
        except Exception as e:
            return _err(e)

    @_admin_only
    def restore(self, kind, ids):
        """撤销删除：toast 上那个「撤销」按的就是这里。"""
        try:
            ids = [int(x) for x in (ids or [])]
            if not ids:
                return {"ok": False, "error": "没有要恢复的内容"}
            if kind == "products":
                n = self._db.restore_products(ids)
            else:
                n = self._db.restore_orders(ids)
            self._log("撤销删除", f"{kind} {len(ids)} 条")
            return {"ok": True, "data": {"restored": n}}
        except Exception as e:
            return _err(e)

    @_admin_only
    def delete_orders(self, ids):
        """批量删订单。"""
        try:
            ids = [int(x) for x in (ids or [])]
            if not ids:
                return {"ok": False, "error": "没有选中订单"}
            n = self._db.delete_orders(ids)
            self._log("删订单", f"批量删 {n} 单（可撤销）")
            return {"ok": True, "data": {"deleted": n, "ids": ids, "kind": "orders"}}
        except Exception as e:
            return _err(e)

    @_admin_only
    def delete_kiln(self, kiln):
        """清空一个窑口：删掉该窑口名下所有商品（连带其订单）。"""
        try:
            kiln = (kiln or "").strip()
            if not kiln:
                return {"ok": False, "error": "没指定窑口"}
            rows = self._db.get_products()
            counts = self._db.order_counts_by_product()
            ids, orders = [], 0
            from utils.goods_parser import parse_goods_name
            for p in rows:
                # 窑口以商品挂的品牌为准，名字拆出来的窑口兜底——
                # 以前按名字里 "·" 前一段比，名字不带 "·" 的商品一个都匹配不上
                brand = (p.get("brand_name") or "").strip()
                k = brand or parse_goods_name(p.get("name") or "").get("窑口") or "—"
                if k == kiln:
                    ids.append(p["id"])
                    orders += counts.get(p["id"], 0)
            for i in ids:
                self._db.delete_product(i)
            self._log("清空窑口", f"{kiln}：{len(ids)} 个商品，{orders} 单")
            return {"ok": True, "data": {"products": len(ids), "orders": orders}}
        except Exception as e:
            return _err(e)

    def pick_image(self):
        """选一张产品图：摆正方向、压到 900px、套朱砂边框，存进 data/images。

        只在上传时处理一次，商品库缩略图 / 订单抽屉 / 导出的 Word 用的是同一张。
        """
        try:
            res = self._window.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=False,
                file_types=("图片 (*.png;*.jpg;*.jpeg;*.webp)", "所有文件 (*.*)"))
            if not res:
                return {"ok": False, "error": "已取消"}
            src = res[0] if isinstance(res, (list, tuple)) else res
            from config import IMAGES_DIR
            from utils.image_utils import prepare_product_image
            dest = prepare_product_image(
                src, IMAGES_DIR, seal_border=self.settings.get("seal_border", True))
            return {"ok": True, "data": {"path": dest}}
        except Exception as e:
            return _err(e)

    def set_status(self, oid, status):
        try:
            if status not in STATUS_FLOW:
                return {"ok": False, "error": f"非法状态: {status}"}
            order = self._db.get_order(int(oid))
            if not order:
                return {"ok": False, "error": "订单不存在"}
            nxt = _allowed_next(order)
            if status not in nxt:
                cur = STATUS_LABEL.get(_norm_status(order.get("status")), "")
                if not nxt:
                    return {"ok": False, "error":
                            f"「{cur}」没有下一步（预存单挂账不发货；已发货不回退）"}
                allow = "、".join(STATUS_LABEL[s] for s in nxt)
                return {"ok": False, "error": f"不能从「{cur}」直接到"
                                              f"「{STATUS_LABEL.get(status, status)}」，可选：{allow}"}
            self._db.update_order(int(oid), status=status)
            self._log("改状态", f"{order.get('order_no') or oid}："
                                   f"{STATUS_LABEL.get(_norm_status(order.get('status')), '')}"
                                   f" → {STATUS_LABEL[status]}")
            return {"ok": True, "data": {"next": _allowed_next({**order, "status": status})}}
        except Exception as e:
            return _err(e)

    def set_order_type(self, oid, otype):
        try:
            if otype not in ("normal", "presale", "stored"):
                return {"ok": False, "error": f"非法类型: {otype}"}
            self._db.update_order(int(oid), order_type=otype)
            return {"ok": True}
        except Exception as e:
            return _err(e)

    def products(self):
        """同名商品合并显示，但把同名的所有 id 都带上——删的时候要删全，
        只删第一个会留下看不见的壳。order_count 是订单数，不是商品记录数。"""
        try:
            rows = self._db.get_products()
            counts = self._db.order_counts_by_product()
            seen = {}
            for p in rows:
                name = p.get("name") or ""
                kiln = name.split("·")[0].strip() if "·" in name else "—"
                key = (kiln, name)
                if key not in seen:
                    seen[key] = {
                        "id": p["id"], "ids": [], "kiln": kiln, "name": name,
                        "brand_id": p.get("brand_id"),
                        "price": p.get("price") or 0,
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
        """窑口页数据：以「窑口」这个实体为主，订单统计是叠加在上面的。

        以前这里完全靠订单反推窑口，没订单的窑口根本不存在 —— 用户就没法
        「先建窑口，再往里面放产品」。现在空窑口也列出来，可以往里加东西。
        """
        try:
            rows = self._db.get_products()
            orders = self._all_orders()

            buckets = {}
            for b in self._db.get_brands():
                buckets[b["id"]] = {
                    "id": b["id"], "name": b["name"], "orders": 0, "pending": 0,
                    "products": {}, "_by_name": {},
                }

            # 商品挂到自己的窑口下
            for p in rows:
                bid = p.get("brand_id")
                b = buckets.get(bid)
                if not b:
                    continue
                full = (p.get("name") or "").strip()
                short = full.split("·", 1)[1].strip() if "·" in full else full
                item = {"name": short or full, "full": full,
                        "price": p.get("price") or 0, "specs": set(),
                        "orders": 0, "pending": 0}
                b["products"][p["id"]] = item
                b["_by_name"][full] = item

            # 订单落到对应商品上
            for o in orders:
                raw = (o.get("goods_name") or o.get("product_name") or "未命名商品").strip()
                item = None
                bid = None
                pid = o.get("product_id")
                for b in buckets.values():
                    if pid and pid in b["products"]:
                        item, bid = b["products"][pid], b["id"]
                        break
                if item is None:
                    for b in buckets.values():
                        if raw in b["_by_name"]:
                            item, bid = b["_by_name"][raw], b["id"]
                            break
                if item is None:
                    # 商品名第一段对得上哪个窑口就归哪个
                    k = raw.split("·")[0].strip() if "·" in raw else ""
                    b = next((x for x in buckets.values() if x["name"] == k), None)
                    if b is None:
                        if "_orphan" not in buckets:
                            buckets["_orphan"] = {"id": None, "name": "未标注窑口",
                                                   "orders": 0, "pending": 0,
                                                   "products": {}, "_by_name": {}}
                        b = buckets["_orphan"]
                    bid = b["id"]
                    item = {"name": raw, "full": raw, "price": 0, "specs": set(),
                            "orders": 0, "pending": 0}
                    b["products"][raw] = item
                    b["_by_name"][raw] = item

                b = buckets[bid if bid is not None else "_orphan"]
                b["orders"] += 1
                item["orders"] += 1
                qty = int(o.get("quantity") or 1)
                # 「待做」= 预售且还没发货的件数，这才是要报给窑口的量
                if (o.get("order_type") or "normal") == "presale" and o["status"] != "shipped":
                    item["pending"] += qty
                    b["pending"] += qty
                if o.get("spec"):
                    item["specs"].add(o["spec"])

            out = []
            for key, b in buckets.items():
                if not b["products"] and key == "_orphan":
                    continue
                prods = [{"name": v["full"] or v["name"], "short": v["name"],
                          "price": v["price"], "specs": sorted(v["specs"]),
                          "orders": v["orders"], "pending": v["pending"]}
                         for v in b["products"].values()]
                prods.sort(key=lambda x: (-x["orders"], x["name"]))
                out.append({"id": b["id"], "name": b["name"],
                            "orders": b["orders"], "pending": b["pending"],
                            "products": prods})
            out.sort(key=lambda x: (-x["orders"], x["name"]))
            return {"ok": True, "data": out}
        except Exception as e:
            return _err(e)

    def imports(self):
        try:
            rows = self._db.get_logs(limit=100)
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
        """导出预售表。三种入口，都最终落到「一窑一张表」这个形状：

        · 窑口页点某个窑口 → opts={"kiln": "古官青玉"} → 只出这一个窑口
        · 订单页点「导出预售表」选「全部窑口」 → opts={"group_by_kiln": True}
          → 一份 Word 里每个窑口一节、节间分页，师傅按页撕给不同窑口
        · 选中若干单再导 → opts={"ids": [...]} → 只出这些单（仍然按窑口分节）

        规则不变：只有「预售且未发货」要报窑口；现货直接发、预存是挂账。
        """
        try:
            opts = opts or {}
            kiln = (opts.get("kiln") or "").strip()
            ids = opts.get("ids") or []
            every_kiln = bool(opts.get("group_by_kiln")) or kiln in ("", "全部", "全部窑口")

            from utils.goods_parser import parse_goods_name

            def kiln_of(r):
                """这单算哪个窑口的：先看商品挂的品牌，再看名字拆出来的窑口。"""
                brand = (r.get("brand_name") or "").strip()
                if brand:
                    return brand
                raw = (r.get("product_name") or r.get("goods_name") or "")
                return parse_goods_name(raw).get("窑口") or "未分组"

            rows = self._all_orders()
            if ids:
                idset = {int(i) for i in ids}
                rows = [r for r in rows if r["id"] in idset]
            if not every_kiln:
                # 先按窑口收窄，「跳过几单」才算这个窑口自己的账
                rows = [r for r in rows if kiln_of(r) == kiln]

            before = len(rows)
            rows = [r for r in rows
                    if (r.get("order_type") or "normal") == "presale"
                    and r.get("status") != "shipped"]
            excluded = before - len(rows)
            if not rows:
                scope = "这个窑口" if not every_kiln else "这批"
                return {"ok": False, "error":
                        f"{scope} {before} 单里没有「预售且未发货」的单。只有预售要报窑口"}

            groups = {}
            for r in rows:
                groups.setdefault(kiln_of(r), []).append(r)

            default = f"{'全部窑口' if every_kiln else kiln}_预售表_"                       f"{datetime.now():%m%d_%H%M%S}.docx"
            path = self._ask_save(default)
            if not path:
                return {"ok": False, "error": "已取消"}

            from utils.docx_export_slip import (export_presale_docx,
                                                export_presale_multi_docx)
            if every_kiln:
                order = sorted(groups.items(), key=lambda kv: kv[0])
                n_kiln, count, qty = export_presale_multi_docx(order, path)
                return {"ok": True, "data": {"path": path, "count": count,
                                             "qty": qty, "kilns": n_kiln,
                                             "orders": len(rows), "excluded": excluded}}
            picked = groups.get(kiln)
            if not picked:
                return {"ok": False, "error": f"「{kiln}」这个窑口没有预售未发货的单"}
            count, qty = export_presale_docx(kiln, picked, path)
            return {"ok": True, "data": {"path": path, "count": count, "qty": qty,
                                         "kilns": 1,
                                         "orders": len(picked), "excluded": excluded}}
        except Exception as e:
            return _err(e)

    def _ask_save(self, filename):
        try:
            res = self._window.create_file_dialog(
                webview.SAVE_DIALOG, directory=str(BASE_DIR),
                save_filename=filename, file_types=("Word 文档 (*.docx)",))
            if isinstance(res, (list, tuple)):
                return res[0] if res else None
            return res
        except Exception:
            return os.path.join(BASE_DIR, filename)

    def import_csv(self):
        try:
            res = self._window.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=False,
                file_types=("CSV 文件 (*.csv)", "所有文件 (*.*)"))
            if not res:
                return {"ok": False, "error": "已取消"}
            path = res[0] if isinstance(res, (list, tuple)) else res
            from utils.csv_importer import import_csv_file
            stats = import_csv_file(self._db, path)
            self._log("导入订单", f"{os.path.basename(path)}：新增 {stats['added']}，跳过 {stats['dup']}")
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
