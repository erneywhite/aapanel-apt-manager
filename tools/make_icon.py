"""Рисует apt_manager/icon.png (64x64) без Pillow: зелёный квадрат, стрелка вниз в лоток."""
import os
import struct
import zlib

SIZE = 64
GREEN = (32, 165, 58)
WHITE = (255, 255, 255)


def inside_rounded(x, y, r=12):
    cx = min(max(x, r), SIZE - 1 - r)
    cy = min(max(y, r), SIZE - 1 - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def is_white(x, y):
    # стержень стрелки
    if 29 <= x <= 34 and 13 <= y <= 33:
        return True
    # наконечник: треугольник вершиной вниз
    if 22 <= y <= 40 and abs(x - 31.5) <= (40 - y) * 0.75 and y >= 28:
        return True
    # лоток: дно и бортики
    if 44 <= y <= 48 and 14 <= x <= 49:
        return True
    if 36 <= y <= 48 and (14 <= x <= 18 or 45 <= x <= 49):
        return True
    return False


def pixel(x, y):
    if not inside_rounded(x, y):
        return (0, 0, 0, 0)
    return WHITE + (255,) if is_white(x, y) else GREEN + (255,)


def png(path):
    raw = b''.join(b'\x00' + b''.join(struct.pack('4B', *pixel(x, y)) for x in range(SIZE)) for y in range(SIZE))

    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff)

    data = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', SIZE, SIZE, 8, 6, 0, 0, 0)) \
        + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b'')
    with open(path, 'wb') as f:
        f.write(data)


if __name__ == '__main__':
    png(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'apt_manager', 'icon.png'))
