"""Cover thumbnails extracted from the immutable original book files."""
import base64
import io
import logging
import math
import os
import posixpath
import re
import tempfile
import threading
import zipfile
from urllib.parse import unquote

import pymupdf
from PIL import Image, ImageOps

from . import jobs, library
from .documents import parse
from .settings import DATA, config, cover_limits, digest, replace_file

LOCK = threading.Lock()
VERSION = "covers-1"
CACHE_PREFIX = ".cover-"
RASTER_FORMATS = frozenset({"PNG", "JPEG", "WEBP", "GIF", "BMP", "TIFF"})


def _cover_config():
    """Read ui.library.cover exactly (settings.cover_limits owns the keys and ceilings)."""
    return cover_limits(config()["ui"]["library"]["cover"])


def _local(node):
    tag = node.tag
    if isinstance(tag, str) and tag.startswith("{"):
        return tag.rsplit("}", 1)[-1]
    return tag if isinstance(tag, str) else ""


def _local_key(key):
    return key.rsplit("}", 1)[-1] if key.startswith("{") else key


def _attr(node, name):
    for key, value in node.attrib.items():
        if _local_key(key) == name:
            return value
    return None


def _directory(file_id):
    directory = jobs.file_dir(file_id)
    if directory.is_symlink():
        raise ValueError("Недопустимая ссылка на каталог.")
    directory.resolve().relative_to((DATA / "files").resolve())
    return directory.resolve()


def _original(directory):
    original = None
    for entry in sorted(directory.iterdir()):
        if entry.is_symlink() or not entry.is_file():
            continue
        if not entry.name.startswith("original."):
            continue
        if original is not None:
            return None
        if entry.resolve().parent != directory:
            continue
        original = entry
    return original


def _zip_member(archive, name):
    infos = {info.filename: info for info in archive.infolist()}
    return infos.get(name) or infos.get("./" + name)


def _zip_path(href, base):
    """Resolve a manifest href inside the ZIP root; None when unsafe."""
    if not isinstance(href, str) or not href or "\\" in href:
        return None
    if href.startswith("/") or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", href):
        return None
    path = posixpath.normpath(posixpath.join(base, unquote(href.split("#")[0])))
    if path.startswith("/") or path == ".." or path.startswith("../"):
        return None
    return path


def _extract_epub(path, cfg):
    with zipfile.ZipFile(path) as archive:
        if len(archive.infolist()) > cfg["max_zip_entries"]:
            return None
        container = _zip_member(archive, "META-INF/container.xml")
        if container is None or container.file_size > cfg["max_source_bytes"]:
            return None
        root = parse(archive.read(container))
        rootfiles = [n for n in root.iter() if _local(n) == "rootfile"]
        if not rootfiles:
            return None
        opf_path = _zip_path(rootfiles[0].get("full-path") or "", "")
        if opf_path is None:
            return None
        opf = _zip_member(archive, opf_path)
        if opf is None or opf.file_size > cfg["max_source_bytes"]:
            return None
        tree = parse(archive.read(opf))
        items = {n.get("id"): n for n in tree.iter()
                 if _local(n) == "item" and n.get("id") and n.get("href")}
        href = None
        for item in items.values():  # EPUB3: properties token cover-image first.
            if "cover-image" in (item.get("properties") or "").split():
                href = item.get("href")
                break
        if href is None:  # EPUB2: metadata meta name=cover content=id second.
            for meta in tree.iter():
                if _local(meta) == "meta" and _attr(meta, "name") == "cover":
                    item = items.get(_attr(meta, "content"))
                    if item is not None:
                        href = item.get("href")
                    break
        if not href:
            return None
        member_path = _zip_path(href, posixpath.dirname(opf_path))
        if member_path is None:
            return None
        member = _zip_member(archive, member_path)
        if member is None or member.file_size > cfg["max_image_bytes"]:
            return None
        return archive.read(member)


def _extract_fb2(path, cfg):
    if path.stat().st_size > cfg["max_source_bytes"]:
        return None
    tree = parse(path.read_bytes())
    href = None
    for info in tree.iter():
        if _local(info) != "title-info":
            continue
        for page in info:
            if _local(page) != "coverpage":
                continue
            for image in page:
                if _local(image) in ("image", "img"):
                    candidate = _attr(image, "href")
                    if isinstance(candidate, str) and candidate.startswith("#"):
                        href = candidate
    if not href:
        return None
    binary_id = href.strip()[1:]
    for node in tree.iter():
        if _local(node) != "binary" or node.get("id") != binary_id:
            continue
        encoded = "".join((node.text or "").split())
        if not encoded or len(encoded) > cfg["max_image_bytes"]:
            return None
        data = base64.b64decode(encoded, validate=True)
        if len(data) > cfg["max_image_bytes"]:
            return None
        return data
    return None


def _render_pdf(path, cfg):
    with pymupdf.open(path) as doc:
        if len(doc) < 1:
            return None
        rect = doc[0].rect
        if not (math.isfinite(rect.width) and math.isfinite(rect.height)
                and rect.width > 0 and rect.height > 0):
            return None
        zoom = min(cfg["width"] / rect.width, cfg["height"] / rect.height)
        pix = doc[0].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        return pix.tobytes("png")


def _image(raw, cfg):
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            if probe.format not in RASTER_FORMATS:
                return None
            if probe.width * probe.height > cfg["max_image_pixels"]:
                return None
        with Image.open(io.BytesIO(raw)) as source:
            image = ImageOps.exif_transpose(source)
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGBA" if "A" in image.getbands()
                                      or image.mode in ("P", "LA") else "RGB")
            image.thumbnail((cfg["width"], cfg["height"]))
            fresh = Image.frombytes(image.mode, image.size, image.tobytes())
            stream = io.BytesIO()
            fresh.save(stream, format="PNG")
            return stream.getvalue()
    except (Image.DecompressionBombError, OSError, ValueError):
        return None


def _read_cache(directory, key, cfg):
    for path in (directory / f"{CACHE_PREFIX}{key}.png",
                 directory / f"{CACHE_PREFIX}{key}.absent"):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            if path.stat().st_size > cfg["max_image_bytes"]:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        if path.name.endswith(".absent") and data:
            logging.warning("Invalid cover cache marker")
            continue
        if path.name.endswith(".png") and not data.startswith(b"\x89PNG\r\n\x1a\n"):
            continue
        return data
    return None


def _write_cache(directory, path, data):
    with LOCK:
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(dir=directory, prefix=CACHE_PREFIX + "tmp")
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            replace_file(tmp, path)
        except OSError as exc:
            logging.warning("Cover cache failed (%s)", type(exc).__name__)
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass


def thumbnail(file_id):
    """Return a normalized PNG cover as bytes, or None when absent/unsupported."""
    library.get_book(file_id)
    try:
        cfg = _cover_config()
        directory = _directory(file_id)
        original = _original(directory) or (jobs.original(file_id) if (directory / jobs.LINK_FILE).is_file() else None)
        if original is None:
            return None
        key = digest({"version": VERSION, "config": cfg})
        cached = _read_cache(directory, key, cfg)
        if cached is not None:
            return cached or None
        suffix = original.suffix.lower().lstrip(".")
        if suffix == "pdf":
            raw = _render_pdf(original, cfg)
        elif suffix in ("djvu", "djv"):
            converted = directory / "parsed" / "djvu-original.pdf"
            if converted.is_symlink() or not converted.is_file() \
                    or converted.parent.is_symlink() or converted.resolve().parent != directory / "parsed" \
                    or converted.stat().st_size > cfg["max_source_bytes"]:
                return None
            raw = _render_pdf(converted, cfg)
        elif suffix == "epub":
            raw = _extract_epub(original, cfg)
        elif suffix == "fb2":
            raw = _extract_fb2(original, cfg)
        else:
            raw = None
        data = _image(raw, cfg) if raw else None
        if data is not None:
            _write_cache(directory, directory / f"{CACHE_PREFIX}{key}.png", data)
        else:
            _write_cache(directory, directory / f"{CACHE_PREFIX}{key}.absent", b"")
        return data
    except Exception as exc:  # malformed inputs: log id and class only
        logging.warning("Cover failed for %s (%s)", file_id, type(exc).__name__)
        return None
