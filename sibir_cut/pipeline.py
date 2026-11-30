from pathlib import Path
from .geometry import load_svg, remove_duplicate_paths, join_close_endpoints, simplify_path, optimize_order, transformed_paths

def detect_import_kind(filename):
    path=Path(filename)
    if not path.exists() or not path.is_file():
        raise ValueError(f'Файл не найден: {filename}')
    try:
        with open(path,'rb') as fh:
            head=fh.read(16384)
    except OSError as exc:
        raise ValueError(f'Не удалось прочитать файл: {exc}') from exc

    # Binary image signatures are checked first: PNG metadata may embed an
    # "<svg" snippet, which does not make the file an SVG.
    if head.startswith((b'\x89PNG\r\n\x1a\n',b'\xff\xd8\xff',b'BM',b'GIF87a',b'GIF89a')) or (len(head)>=12 and head[:4]==b'RIFF' and head[8:12]==b'WEBP'):
        raise ValueError('Это растровое изображение. Поддерживается только векторный SVG.')

    low=head.lstrip(b'\xef\xbb\xbf\x00\t\r\n ').lower()
    if low.startswith(b'<svg') or (low.startswith(b'<?xml') and b'<svg' in low):
        return 'svg'
    if path.suffix.lower()=='.svg':
        raise ValueError(
            'Файл имеет расширение .svg, но внутри не найден SVG-код (<svg>). '
            'Возможно, это изображение с неправильным расширением.'
        )
    raise ValueError(f'Неподдерживаемый формат: {path.suffix.lower() or "без расширения"}. Поддерживается только SVG.')

def import_paths(filename):
    detect_import_kind(filename)
    return load_svg(filename)

def prepare_paths(objects, join_tolerance=0.05, simplify_tolerance=0.03):
    """Transform scene objects into an ordered list of pen paths (outlines only, no fill)."""
    paths=[]
    for obj in objects:
        paths.extend(transformed_paths(obj))
    paths=remove_duplicate_paths(paths)
    paths=join_close_endpoints(paths,join_tolerance)
    paths=[simplify_path(p,simplify_tolerance) for p in paths if len(p)>=2]
    return optimize_order(paths)
