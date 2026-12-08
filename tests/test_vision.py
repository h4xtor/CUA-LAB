import struct
import zlib
import pytest
from cua_lab import vision


def build_png(width, height, color_type, raw_rows):
    def chunk(kind, payload):
        return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind + payload) & 0xFFFFFFFF)

    header = struct.pack('>IIBBBBB', width, height, 8, color_type, 0, 0, 0)
    return (vision.PNG_SIGNATURE + chunk(b'IHDR', header)
            + chunk(b'IDAT', zlib.compress(bytes(raw_rows))) + chunk(b'IEND', b''))


def test_png_size_and_sub_filter_reconstruction():
    # RGB rows: first pixel (10,20,30); second stored as a Sub-filter difference (30,30,30).
    data = build_png(2, 1, 2, [1, 10, 20, 30, 30, 30, 30])
    assert vision.image_size(data) == (2, 1)
    width, height, channels, pixels = vision._decode_png(data)
    assert (width, height, channels) == (2, 1, 3)
    assert pixels == bytes([10, 20, 30, 40, 50, 60])


def test_png_resize_subsamples_and_reencodes():
    pixels = bytes([255, 0, 0, 255]) * 16
    source = vision._encode_png(4, 4, 4, pixels)
    resized, width, height = vision.resize_png(source, 2)
    assert (width, height) == (2, 2)
    assert vision.image_size(resized) == (2, 2)
    assert vision._decode_png(resized)[3] == bytes([255, 0, 0, 255]) * 4


def test_jpeg_size_is_parsed_without_decoding():
    app0 = b'\xff\xe0' + struct.pack('>H', 16) + b'JFIF\x00' + b'\x00' * 9
    sof0 = b'\xff\xc0' + struct.pack('>H', 17) + b'\x08' + struct.pack('>HH', 100, 200) + b'\x03' + b'\x00' * 9
    assert vision.image_size(b'\xff\xd8' + app0 + sof0) == (200, 100)


def test_encode_image_reports_scale_for_local_coordinate_mapping(tmp_path):
    path = tmp_path / 'shot.png'
    path.write_bytes(vision._encode_png(8, 4, 4, bytes([1, 2, 3, 255]) * 32))
    encoded = vision.encode_image(path, max_width=4)
    assert encoded['data_url'].startswith('data:image/png;base64,')
    assert (encoded['width'], encoded['height'], encoded['scale']) == (4, 2, 0.5)
    assert (encoded['source_width'], encoded['source_height']) == (8, 4)
    assert vision.image_size(path.read_bytes()) == (8, 4)


def test_palette_png_is_sent_untouched_when_resampling_is_unsupported():
    def chunk(kind, payload):
        return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind + payload) & 0xFFFFFFFF)

    palette = vision.PNG_SIGNATURE + chunk(b'IHDR', struct.pack('>IIBBBBB', 2, 1, 8, 3, 0, 0, 0)) \
        + chunk(b'PLTE', b'\x00\x00\x00\xff\xff\xff') + chunk(b'IDAT', zlib.compress(bytes([0, 0, 1]))) + chunk(b'IEND', b'')
    encoded = vision.encode_bytes(palette, max_width=1)
    assert (encoded['width'], encoded['height'], encoded['scale']) == (2, 1, 1.0)
    assert encoded['data_url'].startswith('data:image/png;base64,')


def test_digit_png_renders_a_readable_size():
    png = vision.digit_png(7, scale=10, margin=10)
    width, height = vision.image_size(png)
    assert (width, height) == (3 * 10 + 20, 5 * 10 + 20)
    pixels = vision._decode_png(png)[3]
    assert b'\x00\x00\x00' in pixels and b'\xff' in pixels


def test_unknown_image_format_rejected(tmp_path):
    path = tmp_path / 'garbage.bin'
    path.write_bytes(b'not an image')
    with pytest.raises(vision.ImageError):
        vision.encode_image(path)
