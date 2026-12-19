"""Bounded JPEG/PNG processing, independent of any cloud provider."""
import hashlib
from io import BytesIO
import warnings
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 12_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS

class InvalidPhoto(ValueError):
    pass

def make_thumbnail(data: bytes, grayscale: bool = False):
    if not data or len(data) > MAX_BYTES:
        raise InvalidPhoto('Upload a non-empty PNG/JPEG, at most 2 MiB.')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as original:
                fmt = original.format
                if fmt not in {'PNG', 'JPEG'}:
                    raise InvalidPhoto('Only PNG and JPEG are supported.')
                width, height = original.size
                if width * height > MAX_PIXELS:
                    raise InvalidPhoto('Image exceeds 12 million pixels.')
                original.verify()
            with Image.open(BytesIO(data)) as source:
                picture = ImageOps.exif_transpose(source).convert('RGB')
                picture.thumbnail((512, 512))
                if grayscale:
                    picture = ImageOps.grayscale(picture).convert('RGB')
                # Build a fresh image: do not copy source EXIF or other metadata.
                clean = Image.new('RGB', picture.size)
                clean.paste(picture)
                out = BytesIO()
                clean.save(out, format='PNG', optimize=True)
                result = out.getvalue()
                return result, dict(width=width, height=height, format=fmt,
                    thumbnail_width=clean.width, thumbnail_height=clean.height,
                    original_bytes=len(data), thumbnail_bytes=len(result),
                    sha256=hashlib.sha256(data).hexdigest(), grayscale=grayscale)
    except InvalidPhoto:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError,
            Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise InvalidPhoto('Invalid or excessively large image.') from exc
