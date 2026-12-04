"""Offline PNG selection and resumable publication for archived textbook pages."""
import math
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageChops, ImageFilter, ImageStat
from common import read_json, sha256, write_json
from compress_images import discover, image_info, instance_lock, prepare, select_tasks, target_rounds

SERVICE = 'local-png-v1'
# RMSE on the 0..255 RGB scale, relative to the original render.
LIMITS = {'rgb': 1.4, 'edges': 3.6, 'worst_tile': 4.5, 'low_frequency': 0.6}


def rmse(diff, mask=None):
    stat = ImageStat.Stat(diff, mask)
    return math.sqrt(sum(stat.sum2) / max(1, sum(stat.count)))


def errors(source, encoded, edges):
    diff = ImageChops.difference(source, encoded)
    w, h = source.size
    tiles = (diff.crop((x, y, min(w, x+256), min(h, y+256)))
             for y in range(0, h, 256) for x in range(0, w, 256))
    small = (max(1, w//8), max(1, h//8))
    low = ImageChops.difference(source.resize(small, Image.Resampling.BOX),
                                encoded.resize(small, Image.Resampling.BOX))
    return dict(rgb=rmse(diff), edges=rmse(diff, edges),
                worst_tile=max(map(rmse, tiles)), low_frequency=rmse(low))


def copy_atomic(source, target):
    temp = target.with_name(target.name + '.part')
    shutil.copyfile(source, temp)
    os.replace(temp, target)


def encode(original, folder):
    with Image.open(original) as im:
        if im.format != 'PNG':
            raise ValueError('Local compression requires PNG; render PNG or select the TinyPNG fallback')
        quantize = im.mode == 'RGB' and not {'icc_profile', 'srgb', 'gamma', 'chromaticity', 'transparency'}.intersection(im.info)
        source = im.convert('RGBA')
    rgb = source.convert('RGB')
    lum = rgb.convert('L')
    edges = ImageChops.difference(lum.filter(ImageFilter.MaxFilter(3)),
                                 lum.filter(ImageFilter.MinFilter(3))).point(lambda v: 255 if v >= 16 else 0)
    scores = {}
    best, method = original, 'original'
    with TemporaryDirectory(dir=folder) as tmp:
        for label, quality in [('lossless', None), ('q95', '80-95'), ('q85', '70-85'), ('q100-nofs', '80-100')]:
            path = Path(tmp)/(label+'.png')
            if quality:
                if not quantize:
                    continue
                flags = ['--nofs'] if label.endswith('nofs') else []
                result = subprocess.run(['pngquant', *flags, '--quality', quality, '--speed', '4',
                                         '--output', path, '--', original])
                if result.returncode == 99:
                    continue
                result.check_returncode()
            else:
                shutil.copyfile(original, path)
            subprocess.run(['oxipng', '-q', '-o', '2', path], check=True)
            with Image.open(path) as candidate:
                if candidate.format != 'PNG' or candidate.size != source.size:
                    raise ValueError('Encoder changed page dimensions or format')
                if quality:
                    metrics = errors(rgb, candidate.convert('RGB'), edges)
                    accepted = all(metrics[k] <= v for k, v in LIMITS.items())
                else:
                    if ImageChops.difference(source, candidate.convert('RGBA')).getbbox(alpha_only=False):
                        raise ValueError('Lossless encoder changed pixels')
                    metrics, accepted = {}, True
            scores[label] = dict(bytes=path.stat().st_size, errors=metrics, accepted=accepted)
            if accepted and path.stat().st_size < best.stat().st_size:
                best, method = path, label
        copy_atomic(best, folder/'final.png')
    return method, scores


def verify_files(folder, state, resource_id, relative):
    if (state['service'], state['resource_id'], state['file']) != (SERVICE, resource_id, relative):
        raise ValueError('Local compression receipt identity mismatch')
    for key, filename in [('original', 'original.png'), ('output', 'final.png')]:
        if image_info(folder/filename) != state[key]:
            raise ValueError('Damaged local compression file: ' + filename)
    if any(state['original'][k] != state['output'][k] for k in ('width','height')):
        raise ValueError('Local compression dimensions mismatch')


def verify_record(book, record, resource_id):
    folder = Path(book)/'local-compression'/Path(record['file']).name
    state = read_json(folder/'state.json')
    verify_files(folder, state, resource_id, record['file'])
    if (record.get('original_sha256'), record['sha256']) != (state['original']['sha256'], state['output']['sha256']):
        raise ValueError('Archive hashes differ from local compression receipt')


def process(task):
    book, target = task['book'], task['target']
    receipt = read_json(book/'archive.json')
    row = next(r for r in receipt['files'] if r['file'] == task['file'])
    current = sha256(target)
    if row.get('compression_service') == SERVICE:
        verify_record(book, row, task['resource_id'])
        if current != row['sha256']:
            raise ValueError('Archived image changed')
        return 'verified local'
    if row.get('compression_rounds'):
        goal = row.get('compression_target_rounds', 5)
        if row['compression_rounds'] != goal or current != row['sha256']:
            raise ValueError('Invalid historical compression receipt')
        if 'compression_target_rounds' in row:
            _, previous = prepare(task)
            if previous['rounds'][target_rounds(previous)-1]['output']['sha256'] != current:
                raise ValueError('Historical output mismatch')
        return 'verified archive'
    if target.suffix.lower() != '.png':
        raise ValueError('Local mode requires PNG; render PNG or select --backend tinypng')
    folder = book/'local-compression'/target.name
    folder.mkdir(parents=True, exist_ok=True)
    manifest = folder/'state.json'
    if not manifest.exists():
        if current != row['sha256']:
            raise ValueError('Input differs from archive')
        old = book/'compression'/target.name/'state.json'
        if old.exists():
            _, previous = prepare(task)
            if current != previous['original']['sha256']:
                raise ValueError('Finish interrupted historical publication before switching backends')
        for exe in ('pngquant','oxipng'):
            if not shutil.which(exe):
                raise ValueError(f'Missing {exe}; install local tools or select authorized TinyPNG fallback')
        copy_atomic(target, folder/'original.png')
        method, scores = encode(folder/'original.png', folder)
        state = dict(service=SERVICE, resource_id=task['resource_id'], file=task['file'],
                     original=image_info(folder/'original.png'), output=image_info(folder/'final.png'),
                     method=method, limits=LIMITS, candidates=scores)
        write_json(manifest, state)
    state = read_json(manifest)
    verify_files(folder, state, task['resource_id'], task['file'])
    before, after = state['original']['sha256'], state['output']['sha256']
    if row['sha256'] != before or current not in (before, after):
        raise ValueError('Cannot resume local publication; archive identity changed')
    if current != after:
        copy_atomic(folder/'final.png', target)
    row.update(sha256=after, original_sha256=before, compression_service=SERVICE)
    write_json(book/'archive.json', receipt)
    return state['method']


def run(args):
    work = args.work_dir.expanduser().resolve()
    books = [args.book_dir] if args.book_dir else read_json(work/'books.json')
    if args.action == 'status':
        for book in books:
            files = read_json(Path(book)/'archive.json')['files']
            print(book, 'local', sum(r.get('compression_service') == SERVICE for r in files),
                  'TinyPNG', sum(bool(r.get('compression_rounds')) for r in files))
        return 0
    with instance_lock(work/'compression.lock'):
        tasks = select_tasks(discover(books), args.sample, args.files)
        if args.files and set(args.files) - {t['target'].name for t in tasks}:
            raise ValueError('Unknown requested image')
        for book in dict.fromkeys(task['book'] for task in tasks):
            with instance_lock(book/'compression.lock'):
                for task in tasks:
                    if task['book'] == book:
                        print(task['target'].name, process(task), flush=True)
    return 0
