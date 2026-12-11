"""Рисует apt_manager/icon.png (128x128): тёмное окно терминала с «>apt».

Нужен Pillow. Рисуем в 1024 и уменьшаем, чтобы края были ровными.
Шрифт — моноширинный жирный: Consolas на Windows, DejaVu Sans Mono на Linux.
"""
import os

from PIL import Image, ImageDraw, ImageFont

S = 1024
OUT_SIZE = 128
GREEN = (32, 165, 58)
BODY = (37, 41, 51)
TITLEBAR = (52, 58, 72)
DOTS = [(255, 95, 86), (255, 189, 46), (39, 201, 63)]
FONTS = ['consolab.ttf', 'consola.ttf', 'DejaVuSansMono-Bold.ttf',
         '/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf']


def font(size):
    for name in FONTS:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    raise SystemExit('Не нашёл моноширинный шрифт: ' + ', '.join(FONTS))


def draw():
    img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # окно: скруглённый прямоугольник цвета заголовка, тело окна поверх, без ступеньки на стыке
    d.rounded_rectangle([40, 40, S - 40, S - 40], 200, fill=TITLEBAR)
    d.rounded_rectangle([40, 190, S - 40, S - 40], 200, fill=BODY)
    d.rectangle([40, 190, S - 40, 400], fill=BODY)
    for i, c in enumerate(DOTS):
        d.ellipse([150 + i * 90, 95, 210 + i * 90, 155], fill=c)
    f = font(300)
    d.text((150, 330), '>', font=f, fill=GREEN)
    d.text((330, 330), 'apt', font=f, fill=(255, 255, 255))
    d.rectangle([330, 740, 560, 785], fill=GREEN)  # курсор
    return img.resize((OUT_SIZE, OUT_SIZE), Image.LANCZOS)


if __name__ == '__main__':
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'apt_manager', 'icon.png')
    draw().save(out, optimize=True)
    print(os.path.abspath(out))
