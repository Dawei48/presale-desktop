"""
预售管理系统 - 数据库层
三级结构: 品牌 → 产品 → 订单
"""
import sqlite3
import hashlib
from datetime import datetime
from contextlib import contextmanager
from config import DB_PATH


class Database:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self._init_db()

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ── 初始化 ────────────────────────────────
    def _init_db(self):
        with self._conn() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    username    TEXT UNIQUE NOT NULL,
                    password    TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    role        TEXT DEFAULT 'member',
                    created_at  TEXT DEFAULT (datetime('now','localtime'))
                );

                CREATE TABLE IF NOT EXISTS brands (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    name        TEXT NOT NULL,
                    created_at  TEXT DEFAULT (datetime('now','localtime'))
                );

                CREATE TABLE IF NOT EXISTS products (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    brand_id    INTEGER NOT NULL,
                    name        TEXT NOT NULL,
                    price       REAL DEFAULT 0,
                    notes       TEXT DEFAULT '',
                    image_path  TEXT DEFAULT '',
                    created_at  TEXT DEFAULT (datetime('now','localtime')),
                    updated_at  TEXT DEFAULT (datetime('now','localtime')),
                    FOREIGN KEY (brand_id) REFERENCES brands(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS orders (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    product_id  INTEGER NOT NULL,
                    order_no    TEXT DEFAULT '',
                    customer    TEXT DEFAULT '',
                    quantity    INTEGER DEFAULT 1,
                    notes       TEXT DEFAULT '',
                    status      TEXT DEFAULT 'pending',
                    ship_days   REAL DEFAULT 30,
                    order_type  TEXT DEFAULT 'normal',
                    goods_name  TEXT DEFAULT '',
                    spec        TEXT DEFAULT '',
                    receiver_name  TEXT DEFAULT '',
                    receiver_phone TEXT DEFAULT '',
                    receiver_addr  TEXT DEFAULT '',
                    amount      REAL DEFAULT 0,
                    shop_type   TEXT DEFAULT '',
                    created_at  TEXT DEFAULT (datetime('now','localtime')),
                    updated_at  TEXT DEFAULT (datetime('now','localtime')),
                    FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS activity_log (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id    INTEGER,
                    username   TEXT DEFAULT '',
                    action     TEXT NOT NULL,
                    details    TEXT DEFAULT '',
                    created_at TEXT DEFAULT (datetime('now','localtime'))
                );
            """)

        # 迁移: 给已有数据库加 image_path 列
        with self._conn() as conn:
            cols = [r[1] for r in conn.execute("PRAGMA table_info(products)").fetchall()]
            if "image_path" not in cols:
                conn.execute("ALTER TABLE products ADD COLUMN image_path TEXT DEFAULT ''")
            # 迁移: orders 加 ship_days（发货期限天数）
            ocols = [r[1] for r in conn.execute("PRAGMA table_info(orders)").fetchall()]
            if "ship_days" not in ocols:
                conn.execute("ALTER TABLE orders ADD COLUMN ship_days REAL DEFAULT 30")
            # 迁移: orders 加新字段（订单类型/发货状态/收货信息/金额等）
            for col, ddl in [
                ("order_type", "TEXT DEFAULT 'normal'"),
                ("goods_name", "TEXT DEFAULT ''"),
                ("spec", "TEXT DEFAULT ''"),
                ("receiver_name", "TEXT DEFAULT ''"),
                ("receiver_phone", "TEXT DEFAULT ''"),
                ("receiver_addr", "TEXT DEFAULT ''"),
                ("amount", "REAL DEFAULT 0"),
                ("shop_type", "TEXT DEFAULT ''"),
            ]:
                if col not in ocols:
                    conn.execute(f"ALTER TABLE orders ADD COLUMN {col} {ddl}")

            # 多租户预埋：品牌/商品/订单都带 owner_id。
            # 现在只有一个账号，一律写 1；以后变团队/公司只改查询范围，不用改表。
            for table in ("brands", "products", "orders"):
                tcols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
                if "owner_id" not in tcols:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN owner_id INTEGER DEFAULT 1")

            # 软删除：删单/删商品先打 deleted_at，5 秒内能撤销，之后由启动清理兜底
            for table in ("orders", "products"):
                dcols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
                if "deleted_at" not in dcols:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN deleted_at TEXT DEFAULT ''")

            # 团队：成员可停用（保留历史订单归属），并记录最近登录
            ucols = [r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
            if "status" not in ucols:
                conn.execute("ALTER TABLE users ADD COLUMN status TEXT DEFAULT 'active'")
            if "last_login_at" not in ucols:
                conn.execute("ALTER TABLE users ADD COLUMN last_login_at TEXT DEFAULT ''")

            # 迁移版本号：以后每加一版结构就在 migrations/ 里加一条，启动时按版本升
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_version ("
                " version INTEGER PRIMARY KEY,"
                " applied_at TEXT DEFAULT (datetime('now','localtime')))")
            conn.execute("INSERT OR IGNORE INTO schema_version(version) VALUES (3)")

# 首次安装不再创建默认账号，由用户自己注册管理员

    @staticmethod
    def _hash(password: str) -> str:
        return hashlib.sha256(password.encode("utf-8")).hexdigest()

    @staticmethod
    def verify(password: str, hashed: str) -> bool:
        return hashlib.sha256(password.encode("utf-8")).hexdigest() == hashed

    # ════════════════════════════════════════════
    #  用户
    # ════════════════════════════════════════════
    def has_users(self):
        with self._conn() as conn:
            return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None

    def login(self, username: str, password: str):
        """登录成功顺手记 last_login_at；停用的账号一律登不进来。"""
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
            if not row or not self.verify(password, row["password"]):
                return None
            user = dict(row)
            if (user.get("status") or "active") != "active":
                return None
            conn.execute("UPDATE users SET last_login_at=datetime('now','localtime') WHERE id=?",
                         (user["id"],))
            return user

    def get_users(self):
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT id, username, display_name, role, COALESCE(status,'active') status,"
                " created_at, COALESCE(last_login_at,'') last_login_at"
                " FROM users ORDER BY id").fetchall()]

    def add_user(self, username, password, display_name, role="member"):
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO users (username, password, display_name, role) VALUES (?,?,?,?)",
                (username, self._hash(password), display_name, role))
            return cur.lastrowid

    def update_user(self, user_id, display_name=None, role=None, password=None):
        with self._conn() as conn:
            sets, vals = [], []
            if display_name is not None:
                sets.append("display_name=?")
                vals.append(display_name)
            if role is not None:
                sets.append("role=?")
                vals.append(role)
            if password is not None:
                sets.append("password=?")
                vals.append(self._hash(password))
            if sets:
                vals.append(user_id)
                conn.execute(f"UPDATE users SET {','.join(sets)} WHERE id=?", vals)

    def delete_user(self, user_id):
        with self._conn() as conn:
            admin_count = conn.execute("SELECT COUNT(*) as c FROM users WHERE role='admin'").fetchone()["c"]
            user = conn.execute("SELECT role FROM users WHERE id=?", (user_id,)).fetchone()
            if user and user["role"] == "admin" and admin_count <= 1:
                raise ValueError("不能删除最后一个管理员")
            conn.execute("DELETE FROM users WHERE id=?", (user_id,))

    def list_users(self):
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT id, username, display_name, role, status, created_at, last_login_at"
                " FROM users ORDER BY id").fetchall()]

    def get_user(self, user_id):
        with self._conn() as conn:
            r = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            return dict(r) if r else None

    def get_user_by_name(self, username):
        with self._conn() as conn:
            r = conn.execute("SELECT * FROM users WHERE username=?", (username or "",)).fetchone()
            return dict(r) if r else None

    def touch_login(self, username):
        with self._conn() as conn:
            conn.execute("UPDATE users SET last_login_at=datetime('now','localtime') "
                         "WHERE username=?", (username or "",))

    def set_user_role(self, user_id, role):
        with self._conn() as conn:
            conn.execute("UPDATE users SET role=? WHERE id=?", (role, user_id))

    def set_user_status(self, user_id, status):
        with self._conn() as conn:
            conn.execute("UPDATE users SET status=? WHERE id=?", (status, user_id))

    def count_admins(self, only_active=True):
        q = "SELECT COUNT(*) c FROM users WHERE role='admin'"
        if only_active:
            q += " AND COALESCE(status,'active')='active'"
        with self._conn() as conn:
            return conn.execute(q).fetchone()["c"]

    def get_logs(self, limit=50, username="", action=""):
        q = "SELECT * FROM activity_log WHERE 1=1"
        params = []
        if username:
            q += " AND username=?"
            params.append(username)
        if action:
            q += " AND action=?"
            params.append(action)
        q += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(q, params).fetchall()]

    def user_exists(self, username):
        with self._conn() as conn:
            return conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone() is not None

    # ════════════════════════════════════════════
    #  品牌
    # ════════════════════════════════════════════
    def get_brands(self):
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM brands ORDER BY created_at DESC").fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["product_count"] = conn.execute(
                    "SELECT COUNT(*) as c FROM products WHERE brand_id=?", (r["id"],)
                ).fetchone()["c"]
                result.append(d)
            return result

    def get_brand(self, brand_id):
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM brands WHERE id=?", (brand_id,)).fetchone()
            return dict(row) if row else None

    def add_brand(self, name):
        with self._conn() as conn:
            cur = conn.execute("INSERT INTO brands (name) VALUES (?)", (name,))
            return cur.lastrowid

    def update_brand(self, brand_id, name):
        with self._conn() as conn:
            conn.execute("UPDATE brands SET name=? WHERE id=?", (name, brand_id))

    def delete_brand(self, brand_id):
        with self._conn() as conn:
            conn.execute("DELETE FROM brands WHERE id=?", (brand_id,))

    # ════════════════════════════════════════════
    #  产品（属于品牌）
    # ════════════════════════════════════════════
    def get_products(self, brand_id=None):
        with self._conn() as conn:
            if brand_id:
                rows = conn.execute(
                    "SELECT p.*, b.name as brand_name FROM products p LEFT JOIN brands b ON p.brand_id=b.id "
                    "WHERE p.brand_id=? AND COALESCE(p.deleted_at,'')='' ORDER BY p.created_at DESC",
                    (brand_id,)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT p.*, b.name as brand_name FROM products p LEFT JOIN brands b ON p.brand_id=b.id "
                    "WHERE COALESCE(p.deleted_at,'')='' ORDER BY p.created_at DESC"
                ).fetchall()
            return [dict(r) for r in rows]

    def search_products(self, keyword):
        with self._conn() as conn:
            like = f"%{keyword}%"
            rows = conn.execute(
                """SELECT p.*, b.name as brand_name FROM products p
                   LEFT JOIN brands b ON p.brand_id=b.id
                   WHERE p.name LIKE ? OR b.name LIKE ? OR p.notes LIKE ?
                   ORDER BY p.created_at DESC""",
                (like, like, like)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_product(self, product_id):
        with self._conn() as conn:
            row = conn.execute(
                "SELECT p.*, b.name as brand_name FROM products p LEFT JOIN brands b ON p.brand_id=b.id WHERE p.id=?",
                (product_id,)
            ).fetchone()
            return dict(row) if row else None

    def add_product(self, brand_id, name, price=0, notes="", image_path=""):
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO products (brand_id, name, price, notes, image_path) VALUES (?,?,?,?,?)",
                (brand_id, name, price, notes, image_path)
            )
            return cur.lastrowid

    def update_product(self, product_id, **kwargs):
        allowed = {"brand_id", "name", "price", "notes", "image_path"}
        fields = {k: v for k, v in kwargs.items() if k in allowed and v is not None}
        if not fields:
            return
        fields["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._conn() as conn:
            sets = ",".join(f"{k}=?" for k in fields)
            conn.execute(f"UPDATE products SET {sets} WHERE id=?", (*fields.values(), product_id))

    def delete_product(self, product_id):
        """软删除商品，并把它名下的订单一起标删（原来靠外键级联，软删得手动做）。"""
        now = "datetime('now','localtime')"
        with self._conn() as conn:
            conn.execute(f"UPDATE products SET deleted_at={now} WHERE id=?", (product_id,))
            conn.execute(f"UPDATE orders SET deleted_at={now} "
                         f"WHERE product_id=? AND COALESCE(deleted_at,'')=''", (product_id,))

    def delete_products(self, product_ids):
        ids = [int(i) for i in (product_ids or [])]
        if not ids:
            return 0
        now = "datetime('now','localtime')"
        marks = ",".join("?" * len(ids))
        with self._conn() as conn:
            cur = conn.execute(f"UPDATE products SET deleted_at={now} "
                               f"WHERE id IN ({marks}) AND COALESCE(deleted_at,'')=''", ids)
            conn.execute(f"UPDATE orders SET deleted_at={now} "
                         f"WHERE product_id IN ({marks}) AND COALESCE(deleted_at,'')=''", ids)
            return cur.rowcount

    # ── 撤销删除（toast 里的「撤销」就调这两个）──
    def restore_orders(self, order_ids):
        ids = [int(i) for i in (order_ids or [])]
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        with self._conn() as conn:
            cur = conn.execute(f"UPDATE orders SET deleted_at='' WHERE id IN ({marks})", ids)
            return cur.rowcount

    def restore_products(self, product_ids):
        ids = [int(i) for i in (product_ids or [])]
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        with self._conn() as conn:
            cur = conn.execute(f"UPDATE products SET deleted_at='' WHERE id IN ({marks})", ids)
            conn.execute(f"UPDATE orders SET deleted_at='' WHERE product_id IN ({marks})", ids)
            return cur.rowcount

    def purge_expired_deletions(self, days=7):
        """真删：软删超过 N 天的彻底清掉，别让库无限长。"""
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM orders WHERE COALESCE(deleted_at,'')<>'' "
                "AND deleted_at < datetime('now','localtime',?)", (f"-{int(days)} days",))
            n = cur.rowcount
            cur2 = conn.execute(
                "DELETE FROM products WHERE COALESCE(deleted_at,'')<>'' "
                "AND deleted_at < datetime('now','localtime',?)", (f"-{int(days)} days",))
            return n + cur2.rowcount

    # ════════════════════════════════════════════
    #  订单（属于产品）
    # ════════════════════════════════════════════
    def get_orders(self, product_id=None, brand_id=None, status=None, keyword=None):
        with self._conn() as conn:
            query = """SELECT o.*, p.name as product_name, p.price as product_price,
                              p.image_path as product_image_path, b.name as brand_name
                       FROM orders o
                       LEFT JOIN products p ON o.product_id=p.id
                       LEFT JOIN brands b ON p.brand_id=b.id
                       WHERE COALESCE(o.deleted_at,'')=''"""
            params = []
            if product_id:
                query += " AND o.product_id=?"
                params.append(product_id)
            if brand_id:
                query += " AND p.brand_id=?"
                params.append(brand_id)
            if status:
                query += " AND o.status=?"
                params.append(status)
            if keyword:
                like = f"%{keyword}%"
                # 收货人 / 电话 / 商品名 / 订单号 / 备注 都要能搜到——
                # 导进来的单大多只填了收货人，只搜 customer 会「明明有这单却搜不到」
                query += (" AND (o.order_no LIKE ? OR o.customer LIKE ? OR o.notes LIKE ?"
                          " OR p.name LIKE ? OR o.goods_name LIKE ?"
                          " OR o.receiver_name LIKE ? OR o.receiver_phone LIKE ?)")
                params.extend([like, like, like, like, like, like, like])
            query += " ORDER BY o.created_at DESC"
            return [dict(r) for r in conn.execute(query, params).fetchall()]

    def get_order(self, order_id):
        with self._conn() as conn:
            row = conn.execute(
                """SELECT o.*, p.name as product_name, b.name as brand_name
                   FROM orders o LEFT JOIN products p ON o.product_id=p.id
                   LEFT JOIN brands b ON p.brand_id=b.id WHERE o.id=?""",
                (order_id,)
            ).fetchone()
            return dict(row) if row else None

    def get_order_by_no(self, order_no):
        """按订单号查重，返回是否存在"""
        if not order_no:
            return False
        with self._conn() as conn:
            row = conn.execute(
                "SELECT id FROM orders WHERE order_no=? LIMIT 1", (order_no,)
            ).fetchone()
            return bool(row)

    def add_order(self, product_id, quantity=1, order_no="", customer="", notes="", created_at=None, ship_days=30,
                  order_type="normal", goods_name="", spec="",
                  receiver_name="", receiver_phone="", receiver_addr="", amount=0, shop_type="",
                  status=None):
        """status 可选：导入时按订单类型直接给初始状态，避免插入后再 UPDATE 一次
        （那一步失败会被静默吞掉，预售单就悄悄留在「待发货」了）。"""
        with self._conn() as conn:
            fields = ["product_id", "order_no", "customer", "quantity", "notes",
                      "ship_days", "order_type", "goods_name", "spec",
                      "receiver_name", "receiver_phone", "receiver_addr", "amount", "shop_type"]
            values = [product_id, order_no, customer, quantity, notes,
                      ship_days, order_type, goods_name, spec,
                      receiver_name, receiver_phone, receiver_addr, amount, shop_type]
            # 新建单的初始状态按类型定，别让所有单都从「待发货」开始：
            # 预售要先跟客户确认延发，预存是挂账、现货直接等着发
            if not status:
                status = "confirm_delay" if order_type == "presale" else "ready"
            fields.append("status")
            values.append(status)
            if created_at:
                fields.append("created_at")
                values.append(created_at)
            placeholders = ",".join(["?"] * len(fields))
            cur = conn.execute(f"INSERT INTO orders ({','.join(fields)}) VALUES ({placeholders})", values)
            return cur.lastrowid

    def update_order(self, order_id, **kwargs):
        allowed = {"product_id", "order_no", "customer", "quantity", "notes", "status", "created_at", "ship_days",
                   "order_type", "goods_name", "spec", "receiver_name", "receiver_phone",
                   "receiver_addr", "amount", "shop_type"}
        fields = {k: v for k, v in kwargs.items() if k in allowed and v is not None}
        if not fields:
            return
        fields["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._conn() as conn:
            sets = ",".join(f"{k}=?" for k in fields)
            conn.execute(f"UPDATE orders SET {sets} WHERE id=?", (*fields.values(), order_id))

    def unify_order_status(self):
        """旧状态 → 四步状态机：待确认延发 / 待生产 / 待发货 / 已发货。

        预售单要走完全程（客户先同意延发，再报窑口做，做好拿货，最后发），
        现货只走后两步，预存单挂账不推进。

        · pending / confirm / stored / cancelled → ready（都还没发货）
        · done / completed → shipped
        · producing 保留：它现在正式是「待生产」这一步，不能再被抹成 ready
        · 其它认不出的 → ready
        """
        with self._conn() as conn:
            conn.execute(
                "UPDATE orders SET status='ready' "
                "WHERE status IN ('pending','confirm','stored','cancelled')")
            conn.execute(
                "UPDATE orders SET status='shipped' "
                "WHERE status IN ('done','completed')")
            conn.execute(
                "UPDATE orders SET status='ready' "
                "WHERE status NOT IN ('confirm_delay','producing','ready','shipped')")

    def delete_order(self, order_id):
        """软删除：留 deleted_at，撤回就是清空它。"""
        with self._conn() as conn:
            conn.execute("UPDATE orders SET deleted_at=datetime('now','localtime') WHERE id=?",
                         (order_id,))

    def delete_orders(self, order_ids):
        """批量删订单，一个事务里做完，中途失败全回滚。返回实际删掉的行数。"""
        ids = [int(i) for i in (order_ids or [])]
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        with self._conn() as conn:
            cur = conn.execute(
                f"UPDATE orders SET deleted_at=datetime('now','localtime') WHERE id IN ({marks})", ids)
            return cur.rowcount

    def order_counts_by_product(self):
        """{product_id: 订单数}。商品库那一列要的是订单数，不是商品记录数。"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT product_id, COUNT(*) AS c FROM orders "
                "WHERE product_id IS NOT NULL AND COALESCE(deleted_at,'')='' "
                "GROUP BY product_id").fetchall()
        return {r["product_id"]: r["c"] for r in rows}

    def purge_orphan_products(self):
        """删掉一笔订单都没有的商品（老数据清完订单后剩的壳）。"""
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM products WHERE id NOT IN "
                "(SELECT product_id FROM orders WHERE product_id IS NOT NULL)")
            return cur.rowcount

    # ════════════════════════════════════════════
    #  统计
    # ════════════════════════════════════════════
    def get_stats(self):
        with self._conn() as conn:
            brands = conn.execute("SELECT COUNT(*) as c FROM brands").fetchone()["c"]
            products = conn.execute("SELECT COUNT(*) as c FROM products").fetchone()["c"]
            orders = conn.execute("SELECT COUNT(*) as c FROM orders").fetchone()["c"]
            pending = conn.execute("SELECT COUNT(*) as c FROM orders WHERE status='pending'").fetchone()["c"]
            shipped = conn.execute("SELECT COUNT(*) as c FROM orders WHERE status='shipped'").fetchone()["c"]
            return {
                "brands": brands, "products": products,
                "orders": orders, "pending": pending, "shipped": shipped,
            }

    # ════════════════════════════════════════════
    #  日志
    # ════════════════════════════════════════════
    def log(self, action, details="", user_id=None, username=""):
        with self._conn() as conn:
            conn.execute("INSERT INTO activity_log (user_id, username, action, details) VALUES (?,?,?,?)",
                         (user_id, username, action, details))


