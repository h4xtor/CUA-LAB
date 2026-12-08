"""Image preparation for local vision models, standard library only.

A local vision model reads the screenshot we send. Two facts matter for a
computer-use loop: how large that image is (so model coordinates can be mapped
back to window pixels) and how much context it costs. Screenshots are therefore
measured here and, only when ``CUA_LAB_IMAGE_MAX_WIDTH`` asks for it, subsampled
with a nearest-neighbour pass that keeps UI text edges sharp.
"""
import base64
import struct
import zlib
from pathlib import Path

PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
JPEG_SIGNATURE = b'\xff\xd8\xff'
MAX_DECODE_PIXELS = 40_000_000
MAX_IMAGE_BYTES = 12 * 1024 * 1024

# 3x5 digit glyphs for the local vision self-test. '1' is ink.
DIGITS = {
    '0': ('111', '101', '101', '101', '111'),
    '1': ('010', '110', '010', '010', '111'),
    '2': ('111', '001', '111', '100', '111'),
    '3': ('111', '001', '111', '001', '111'),
    '4': ('101', '101', '111', '001', '001'),
    '5': ('111', '100', '111', '001', '111'),
    '6': ('111', '100', '111', '101', '111'),
    '7': ('111', '001', '010', '010', '010'),
    '8': ('111', '101', '111', '101', '111'),
    '9': ('111', '101', '111', '001', '111'),
}


class ImageError(RuntimeError):
    pass


def image_size(data):
    """Return (width, height) for PNG/JPEG bytes, or None when unreadable."""
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError('image_size expects bytes')
    if bytes(data[:8]) == PNG_SIGNATURE:
        if len(data) < 24 or bytes(data[12:16]) != b'IHDR':
            return None
        return struct.unpack('>II', bytes(data[16:24]))
    if bytes(data[:3]) == JPEG_SIGNATURE:
        index, end = 2, len(data)
        while index + 4 <= end:
            if data[index] != 0xFF:
                index += 1
                continue
            marker = data[index + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                index += 2
                continue
            if marker in (0xD9, 0xDA):
                return None
            length = struct.unpack('>H', bytes(data[index + 2:index + 4]))[0]
            if length < 2:
                return None
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if index + 9 > end:
                    return None
                height, width = struct.unpack('>HH', bytes(data[index + 5:index + 9]))
                return width, height
            index += 2 + length
    return None


def _decode_png(data):
    if bytes(data[:8]) != PNG_SIGNATURE:
        raise ImageError('Not a PNG image')
    position, end = 8, len(data)
    header, compressed = None, bytearray()
    while position + 8 <= end:
        length, kind = struct.unpack('>I4s', bytes(data[position:position + 8]))
        start, stop = position + 8, position + 8 + length
        if stop + 4 > end:
            raise ImageError('Truncated PNG')
        chunk = data[start:stop]
        position = stop + 4
        if kind == b'IHDR':
            width, height, depth, color, compression, filtering, interlace = struct.unpack('>IIBBBBB', bytes(chunk))
            if depth != 8 or compression or filtering or interlace or color not in (2, 6):
                raise ImageError('Unsupported PNG format')
            if width * height > MAX_DECODE_PIXELS:
                raise ImageError('Screenshot is too large to resample')
            header = (width, height, color)
        elif kind == b'IDAT':
            compressed += chunk
        elif kind == b'IEND':
            break
    if not header:
        raise ImageError('Missing PNG header')
    width, height, color = header
    channels = 3 if color == 2 else 4
    stride = width * channels
    try:
        raw = zlib.decompress(bytes(compressed))
    except zlib.error as exc:
        raise ImageError('Corrupt PNG data') from exc
    if len(raw) < height * (stride + 1):
        raise ImageError('Incomplete PNG data')
    pixels = bytearray(width * height * channels)
    previous = bytearray(stride)
    source = 0
    for row in range(height):
        method = raw[source]
        source += 1
        line = bytearray(raw[source:source + stride])
        source += stride
        if method == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif method == 2:
            for i in range(stride):
                line[i] = (line[i] + previous[i]) & 0xFF
        elif method == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + previous[i]) >> 1)) & 0xFF
        elif method == 4:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                up = previous[i]
                corner = previous[i - channels] if i >= channels else 0
                estimate = left + up - corner
                pa, pb, pc = abs(estimate - left), abs(estimate - up), abs(estimate - corner)
                if pa <= pb and pa <= pc:
                    predictor = left
                elif pb <= pc:
                    predictor = up
                else:
                    predictor = corner
                line[i] = (line[i] + predictor) & 0xFF
        elif method != 0:
            raise ImageError('Unsupported PNG filter')
        pixels[row * stride:(row + 1) * stride] = line
        previous = line
    return width, height, channels, bytes(pixels)


def _encode_png(width, height, channels, pixels):
    stride = width * channels
    raw = bytearray()
    for row in range(height):
        raw.append(0)
        raw += pixels[row * stride:(row + 1) * stride]

    def chunk(kind, payload):
        return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind + payload) & 0xFFFFFFFF)

    header = struct.pack('>IIBBBBB', width, height, 8, 2 if channels == 3 else 6, 0, 0, 0)
    return PNG_SIGNATURE + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(bytes(raw), 6)) + chunk(b'IEND', b'')


def resize_png(data, width):
    """Nearest-neighbour resample to ``width``; returns (png_bytes, width, height)."""
    source_width, source_height, channels, pixels = _decode_png(data)
    width = int(width)
    if width < 1:
        raise ImageError('Invalid target width')
    if width >= source_width:
        return bytes(data), source_width, source_height
    height = max(1, round(source_height * width / source_width))
    columns = [min(source_width - 1, int(x * source_width / width)) for x in range(width)]
    rows = [min(source_height - 1, int(y * source_height / height)) for y in range(height)]
    output = bytearray(width * height * channels)
    for target_row, source_row in enumerate(rows):
        offset = target_row * width * channels
        start = source_row * source_width * channels
        for column in columns:
            source = start + column * channels
            output[offset:offset + channels] = pixels[source:source + channels]
            offset += channels
    return _encode_png(width, height, channels, output), width, height


def encode_bytes(data, max_width=0):
    """Wrap image bytes as an OpenAI-compatible data URL plus geometry.

    ``scale`` is the sent image width divided by the source width. The runtime
    divides model coordinates by it before executing a window click. Formats we
    cannot resample (JPEG, palette, 16-bit) are sent untouched with scale 1.0
    rather than failing an otherwise valid screenshot.
    """
    size = image_size(data)
    if size is None:
        raise ImageError('Unrecognised image format')
    mime = 'image/png' if bytes(data[:8]) == PNG_SIGNATURE else 'image/jpeg'
    width, height = size
    scale = 1.0
    if max_width and width > int(max_width) and mime == 'image/png':
        try:
            data, width, height = resize_png(data, int(max_width))
            scale = width / size[0]
        except ImageError:
            width, height = size
            scale = 1.0
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageError('Screenshot exceeds the 12 MB request limit')
    return {
        'data_url': 'data:%s;base64,%s' % (mime, base64.b64encode(data).decode('ascii')),
        'mime': mime,
        'width': width,
        'height': height,
        'source_width': size[0],
        'source_height': size[1],
        'scale': scale,
        'bytes': len(data),
    }


def encode_image(path, max_width=0):
    return encode_bytes(Path(path).read_bytes(), max_width)


def digit_png(*digits, scale=20, margin=24):
    """Render black digits on white, for a local vision capability probe."""
    glyphs = [DIGITS[str(int(digit) % 10)] for digit in digits] or [DIGITS['0']]
    gap = 2 * scale
    width = margin * 2 + sum(len(glyph[0]) for glyph in glyphs) * scale + gap * (len(glyphs) - 1)
    height = margin * 2 + 5 * scale
    pixels = bytearray(b'\xff' * (width * height * 3))
    origin = margin
    for glyph in glyphs:
        for row, pattern in enumerate(glyph):
            for column, ink in enumerate(pattern):
                if ink != '1':
                    continue
                for y in range(margin + row * scale, margin + (row + 1) * scale):
                    for x in range(origin + column * scale, origin + (column + 1) * scale):
                        offset = (y * width + x) * 3
                        pixels[offset:offset + 3] = b'\x00\x00\x00'
        origin += len(glyph[0]) * scale + gap
    return _encode_png(width, height, 3, bytes(pixels))
