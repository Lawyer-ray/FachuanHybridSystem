# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy==2.4.6", "pillow==13.0.0", "resvg-py==0.5.0"]
# ///
"""从法穿 SVG 母版生成 Apple / Web 图标：uv run scripts/generate_brand_icons.py。"""

import json
import xml.etree.ElementTree as ET
from io import BytesIO
from pathlib import Path
from shutil import copyfile

import numpy as np
import resvg_py
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "frontend/public"
DJANGO = ROOT / "backend/apps/core/static/core/images"
APPICON = ROOT / "apple/Apps/Shared/Assets.xcassets/AppIcon.appiconset"
BRAND_ASSETS = ROOT / "apple/FachuanKit/Sources/FachuanKitUI/Resources/Brand.xcassets"
MASTER = WEB / "fachuan.svg"


def render(size: int) -> Image.Image:
    png = resvg_py.svg_to_bytes(svg_path=str(MASTER), width=size, skip_system_fonts=True)
    return Image.open(BytesIO(png)).convert("RGBA")


def login_layers() -> None:
    """从同一个 256 单位画布导出松鼠的三层，眼睛由 SwiftUI 在原位绘制。"""
    ns = "{http://www.w3.org/2000/svg}"
    source = ET.parse(MASTER).getroot()
    paths = source.findall(f"{ns}path")
    head = source.find(f"{ns}g")
    if head is None or len(paths) != 4 or paths[-1].get("fill") != "url(#fc0-tail)":
        raise ValueError("松鼠母版结构已变化，请同步调整登录动效分层")
    eyes = head.find(f"{ns}path[@stroke]")
    if eyes is None:
        raise ValueError("未找到松鼠笑眼路径")
    head.remove(eyes)
    layers = {
        "SquirrelPlume": paths[:-1],
        "SquirrelHead": [head],
        "SquirrelWrap": paths[-1:],
    }
    for name, nodes in layers.items():
        svg = ET.Element(source.tag, source.attrib)
        svg.extend(source.findall(f"{ns}defs") + nodes)
        png = resvg_py.svg_to_bytes(
            svg_string=ET.tostring(svg, encoding="unicode"), width=512, skip_system_fonts=True
        )
        folder = BRAND_ASSETS / f"{name}.imageset"
        folder.mkdir(exist_ok=True)
        (folder / f"{name}.png").write_bytes(png)
        catalog = {
            "images": [{"filename": f"{name}.png", "idiom": "universal"}],
            "info": {"author": "xcode", "version": 1},
            "properties": {"template-rendering-intent": "original"},
        }
        (folder / "Contents.json").write_text(
            json.dumps(catalog, indent=2) + "\n", encoding="utf-8"
        )


def app_tile() -> Image.Image:
    """A 版的深紫底。iOS / iPadOS 由系统裁角，源图不带 alpha。"""
    y, x = np.ogrid[0:1024, 0:1024]
    weight = np.clip((0.83 * (y + 0.5) + 0.24 * (x + 0.5)) / 1024, 0, 1)[:, :, None]
    colors = (1 - weight) * [85, 52, 111] + weight * [23, 9, 47]
    tile = Image.fromarray((colors + 0.5).astype(np.uint8)).convert("RGBA")
    mark = render(1600).resize((826, 826), Image.Resampling.LANCZOS)
    alpha = Image.new("L", tile.size)
    alpha.paste(mark.getchannel("A"), (99, 122))
    shadow = Image.new("RGBA", tile.size, (45, 9, 13))
    shadow.putalpha(alpha.filter(ImageFilter.GaussianBlur(22)).point(lambda a: a * 0.4))
    tile.alpha_composite(shadow)
    tile.alpha_composite(mark, (97, 93))
    return tile.convert("RGB")


def mac_icon(tile: Image.Image) -> Image.Image:
    """传统 macOS 图标画布：1024 中央的 824 像素圆角图块，保留透明边距。"""
    y, x = np.ogrid[-412:412, -412:412]
    radius = (np.abs((x + 0.5) / 412) ** 4.4 + np.abs((y + 0.5) / 412) ** 4.4) ** (1 / 4.4)
    mask = Image.fromarray((255 * np.clip((1 - radius) * 412 + 0.5, 0, 1)).astype(np.uint8))
    icon = Image.new("RGBA", tile.size)
    alpha = Image.new("L", tile.size)
    alpha.paste(mask, (100, 110))
    icon.putalpha(alpha.filter(ImageFilter.GaussianBlur(12)).point(lambda a: a * 0.24))
    icon.paste(tile.resize(mask.size, Image.Resampling.LANCZOS), (100, 100), mask)
    return icon


def main() -> None:
    APPICON.mkdir(parents=True, exist_ok=True)
    login_layers()
    render(256).save(BRAND_ASSETS / "FachuanMark.imageset/FachuanMark.png")
    tile = app_tile()
    tile.save(APPICON / "ios-1024.png")
    images = [{"idiom": "universal", "platform": "ios", "size": "1024x1024", "filename": "ios-1024.png"}]
    mac = mac_icon(tile)
    for points in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            pixels = points * scale
            filename = f"mac-{points}-{scale}x.png"
            mac.resize((pixels, pixels), Image.Resampling.LANCZOS).save(APPICON / filename)
            images.append({"idiom": "mac", "size": f"{points}x{points}", "scale": f"{scale}x", "filename": filename})
    catalog = {"images": images, "info": {"author": "xcode", "version": 1}}
    (APPICON / "Contents.json").write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")

    tile.resize((180, 180), Image.Resampling.LANCZOS).save(WEB / "apple-touch-icon.png")
    render(256).save(WEB / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    for name in (MASTER.name, "apple-touch-icon.png", "favicon.ico"):
        copyfile(WEB / name, DJANGO / name)


if __name__ == "__main__":
    main()
