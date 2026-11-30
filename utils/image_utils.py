"""
图片工具 —— 产品图统一处理（v1.5.4 的印章红边框 + 压缩）

产品图会同时出现在三个地方：商品库缩略图、订单抽屉、导出的 Word 预售表。
所以只在「上传」时处理一次，之后所有地方都用同一张文件，不各处理一遍。
"""
import os
import uuid

from PIL import Image, ImageOps

SEAL_RED = "#C0392B"      # 朱砂红，和 logo / 落款呼应
MAX_SIDE = 900            # 长边 900px：导出的 Word 里 1.9cm 宽 ≈ 1200dpi，够印
QUALITY = 86


def add_seal_border(pil_img, border_width=2, border_color=SEAL_RED):
    """给图片加一圈朱砂红边框，返回新图。"""
    w, h = pil_img.size
    bw = max(1, int(border_width))
    canvas = Image.new("RGB", (w + bw * 2, h + bw * 2), "white")
    canvas.paste(pil_img, (bw, bw))
    draw_grid = canvas.load()
    # 用逐像素画框而不是 rectangle(outline=width)：PIL 的 width 参数在部分版本上会掉角
    for x in range(canvas.width):
        for y in (0, canvas.height - 1):
            draw_grid[x, y] = _rgb(border_color)
    for y in range(canvas.height):
        for x in (0, canvas.width - 1):
            draw_grid[x, y] = _rgb(border_color)
    if bw > 1:
        for i in range(1, bw):
            for x in range(canvas.width):
                for y in (i, canvas.height - 1 - i):
                    draw_grid[x, y] = _rgb(border_color)
            for y in range(canvas.height):
                for x in (i, canvas.width - 1 - i):
                    draw_grid[x, y] = _rgb(border_color)
    return canvas


def _rgb(hex_color):
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def prepare_product_image(src, dest_dir, seal_border=True, max_side=MAX_SIDE):
    """把用户选的图收拾成「上架可用」的一张：摆正方向 → 缩到 900px → 铺白底 → 印章边框 → JPEG。

    返回保存后的路径；失败抛异常（调用方负责兜底）。
    """
    os.makedirs(dest_dir, exist_ok=True)
    with Image.open(src) as im:
        im = ImageOps.exif_transpose(im)          # 手机拍的图会带旋转信息，不摆正会横着
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, "white")
            bg.paste(im, mask=im.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
        im.thumbnail((max_side, max_side), Image.LANCZOS)
        if seal_border:
            # 边框按短边比例走，大图 4px、小图 2px，缩略图里也看得见
            bw = max(2, round(min(im.size) / 220))
            im = add_seal_border(im, border_width=bw)
        dest = os.path.join(dest_dir, f"{uuid.uuid4().hex[:12]}.jpg")
        im.save(dest, "JPEG", quality=QUALITY, optimize=True, progressive=True)
    return dest


def resolve_image_path(path):
    """把库里记的图片路径解析成真的存在的那一个。

    库里的 image_path 是绝对路径，一旦 data 目录被移动/改名（升级换目录、
    整个文件夹搬家）全部失效，导出的表就变成一列「—」。所以按三级兜底：
      1) 原路径还在 → 直接用
      2) 原路径不在 → 到当前 data/images 下按同名文件找（文件通常还在）
      3) 都没有 → 返回空，让调用方画「—」
    """
    if not path:
        return ""
    if str(path).startswith("http"):
        return path
    if os.path.exists(path):
        return path
    try:
        from config import IMAGES_DIR
        cand = os.path.join(IMAGES_DIR, os.path.basename(path))
        if os.path.exists(cand):
            return cand
    except Exception:
        pass
    return ""
