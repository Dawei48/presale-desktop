"""
商品名拆解 - 把陶瓷商品名拆成 工艺/画片/器型/窑口

词表驱动（data/category_words.json，可随时补词），最长词优先匹配。

这是「放心预」的命脉：导出生产单时，同款货在固定链接里叫
「玉柏窑 青花釉里红 缠枝金刚莲 盖碗 景德镇纯手工手绘茶具瓷器」，
在闪购链接里叫「玉柏窑 青花釉里红缠枝金刚莲盖碗」。只有按
「窑口+工艺+画片+器型」拆解合并，两单才会合成一行，窑口师傅
才不会拿到 20 行重复的生产单。
"""
import json
import os

_WORDS_CACHE = None


def load_words():
    """加载词表（带缓存）。词表路径：项目根/data/category_words.json。"""
    global _WORDS_CACHE
    if _WORDS_CACHE is not None:
        return _WORDS_CACHE
    words = {"工艺": [], "画片": [], "器型": [], "后缀": []}
    # 词表查找顺序：用户可编辑的（exe 旁 data/）优先 → 内置打包版 → 开发环境。
    # 这样打包后找不到内置词表还能兜底，用户也能自己往 data/ 放一份补词。
    candidates = []
    try:
        from config import DATA_DIR, _find_resource
        candidates.append(os.path.join(DATA_DIR, "category_words.json"))
        candidates.append(_find_resource("data/category_words.json"))
    except Exception:
        pass
    candidates.append(os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "category_words.json"))
    for path in candidates:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for k in words:
                words[k] = data.get(k, [])
            break
        except Exception:
            continue
    _WORDS_CACHE = words
    return words


def parse_goods_name(name, words=None):
    """拆解商品名 → {工艺, 画片, 器型, 窑口, 原始}

    例: "XX窑 青花釉里红 缠枝金刚莲 盖碗 景德镇纯手工手绘茶具瓷器"
      → 工艺=青花釉里红, 画片=缠枝金刚莲, 器型=盖碗, 窑口=XX窑
    """
    if words is None:
        words = load_words()
    name = (name or "").strip()
    result = {"工艺": "", "画片": "", "器型": "", "窑口": "", "原始": name}
    if not name:
        return result

    s = name
    # 1. 剥营销后缀（"景德镇纯手工手绘茶具瓷器"这类窑口根本不看的尾巴）
    for suf in sorted(words.get("后缀", []), key=len, reverse=True):
        s = s.replace(suf, "")
    s = s.strip(" ·、，,。_- ")

    # 2. 最长词优先，依次提取 工艺 → 器型 → 画片
    #    顺序有讲究：先提工艺（"青花釉里红"不能被"釉里红"截胡），
    #    再提器型（"马蹄盖碗"不能被"盖碗"截胡），最后画片。
    for field in ("工艺", "器型", "画片"):
        for w in sorted(words.get(field, []), key=len, reverse=True):
            if w in s:
                result[field] = w
                s = s.replace(w, "", 1)
                break

    # 3. 剩下的当作窑口（清理空白与标点）
    result["窑口"] = s.strip(" ·、，,。_- ")
    return result


def is_recognizable(parsed):
    """能否算「识别成功」——画片和器型都拆出来了才算。

    画片 + 器型是窑口师傅做货看的核心，两者词表封闭，能匹配上说明
    名字是规范的；缺任一个（比如乱打的「杯子杯子杯子」）就归「待确认」，
    让用户扫一眼补词表。
    """
    return bool(parsed.get("画片") and parsed.get("器型"))


def merge_key(parsed):
    """生成合并键：工艺|画片|器型|窑口（四样相同才合并成一行）。"""
    return "|".join([
        parsed.get("工艺", ""),
        parsed.get("画片", ""),
        parsed.get("器型", ""),
        parsed.get("窑口", ""),
    ])


def display_name(parsed):
    """规范显示名：窑口 · 工艺 · 画片 · 器型（空段跳过）。

    固定链接和闪购简写合并后，显示成同一个规范名，师傅一眼看懂。
    """
    parts = [parsed.get("窑口"), parsed.get("工艺"),
             parsed.get("画片"), parsed.get("器型")]
    return " · ".join(p for p in parts if p)
