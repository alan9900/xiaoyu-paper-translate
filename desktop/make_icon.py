from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

SIZE = 256
SCALE = 4
PIXELS = (SIZE * SCALE, SIZE * SCALE)


def scaled(points):
    return [(round(x * SCALE), round(y * SCALE)) for x, y in points]


def rounded_mask(box, radius):
    mask = Image.new("L", PIXELS)
    ImageDraw.Draw(mask).rounded_rectangle(tuple(value * SCALE for value in box), radius * SCALE, fill=255)
    return mask


def gradient(top, bottom):
    ramp = Image.linear_gradient("L").resize(PIXELS, Image.Resampling.BICUBIC)
    return ImageOps.colorize(ramp, top, bottom).convert("RGBA")


def page_outline():
    points = [(48, 72)]
    segments = (
        (70, 65, 100, 68, 123, 88),
        (123, 183),
        (100, 165, 72, 162, 50, 170),
        (44, 172, 40, 168, 40, 162),
        (40, 83),
        (40, 77, 43, 74, 48, 72),
    )
    for segment in segments:
        if len(segment) == 2:
            points.append(segment)
            continue
        x0, y0 = points[-1]
        x1, y1, x2, y2, x3, y3 = segment
        for step in range(1, 25):
            t = step / 24
            u = 1 - t
            points.append((
                u**3 * x0 + 3 * u**2 * t * x1 + 3 * u * t**2 * x2 + t**3 * x3,
                u**3 * y0 + 3 * u**2 * t * y1 + 3 * u * t**2 * y2 + t**3 * y3,
            ))
    return points


def spread_page(image, points, colors):
    mask = Image.new("L", PIXELS)
    ImageDraw.Draw(mask).polygon(scaled(points), fill=255)
    image.paste(gradient(*colors), (0, 0), mask)


def rounded_line(draw, points, width, fill):
    coordinates = scaled(points)
    draw.line(coordinates, fill=fill, width=width * SCALE, joint="curve")
    radius = width * SCALE / 2
    for x, y in (coordinates[0], coordinates[-1]):
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=fill)


def main():
    root = Path(__file__).resolve().parents[1]
    image = Image.new("RGBA", PIXELS)
    image.paste((60, 89, 135, 65), (0, 0), rounded_mask((12, 15, 244, 246), 54).filter(ImageFilter.GaussianBlur(5 * SCALE)))
    image.paste(gradient("#cadff1", "#e3bdd4"), (0, 0), rounded_mask((10, 8, 246, 241), 53))
    image.paste(gradient("#f3fbff", "#fbe4f1"), (0, 0), rounded_mask((12, 10, 244, 239), 51))

    left = page_outline()
    right = [(SIZE - x, y) for x, y in left]
    shadow = Image.new("L", PIXELS)
    draw = ImageDraw.Draw(shadow)
    for points in (left, right):
        draw.polygon(scaled([(x, y + 5) for x, y in points]), fill=80)
    image.paste((77, 82, 137, 170), (0, 0), shadow.filter(ImageFilter.GaussianBlur(4 * SCALE)))
    spread_page(image, left, ("#69c8f0", "#347abf"))
    spread_page(image, right, ("#ffb5d5", "#d880ac"))

    ink = ImageDraw.Draw(image)
    rounded_line(ink, [(59, 103), (73, 102), (87, 104), (103, 111)], 5, "#dff6ff")
    rounded_line(ink, [(59, 122), (73, 121), (87, 123)], 5, "#dff6ff")
    rounded_line(ink, [(197, 103), (183, 102), (169, 104), (153, 111)], 5, "#fff2f9")
    rounded_line(ink, [(197, 122), (183, 121), (169, 123)], 5, "#fff2f9")

    icon = image.resize((SIZE, SIZE), Image.Resampling.LANCZOS)
    icon.save(root / "web" / "xiaoyu.png")
    icon.save(root / "desktop" / "xiaoyu.ico", sizes=[(size, size) for size in (16, 24, 32, 48, 64, 128, 256)])


if __name__ == "__main__":
    main()

