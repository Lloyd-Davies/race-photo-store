"""Private local benchmarks using the sibling desktop pipeline and actual uploader.

Run with the preprocessor's Python environment. Outputs stay under .localdata.
Real inputs are read-only; only this tool's generated synthetic images upload.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import threading
import time
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / '.localdata' / 'benchmarks'
BASE = 'http://127.0.0.1:18081'
TOKEN = 'local-only-admin'
PHOTO_ROOT = ROOT / '.localdata' / 'collaboration' / 'photos'


def sizes(root):
    return sum(p.stat().st_size for p in root.rglob('*') if p.is_file()) if root.exists() else 0


def headroom(required):
    if shutil.disk_usage(ROOT).free < required + 512 * 1024 * 1024:
        raise RuntimeError('Insufficient local benchmark disk headroom')


def cooldown():
    # Separate independent experiments; do not alter production/server rate limits.
    print('Cooling down between experiments (61 seconds; excluded from timings)', flush=True)
    time.sleep(31)
    time.sleep(30)


@contextmanager
def experiment_lock():
    """One measurement process at a time; OS releases the lock after process death."""
    PRIVATE.mkdir(parents=True, exist_ok=True)
    with (PRIVATE / '.experiment.lock').open('a+b') as stream:
        if stream.seek(0, 2) == 0:
            stream.write(b'0')
            stream.flush()
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise RuntimeError('Another benchmark is running; run experiments sequentially') from exc
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == 'nt':
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def peak_memory():
    """Process lifetime peak, not a sampled whole-machine/container measurement."""
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [
                (n, ctypes.c_size_t) for n in ('PeakWorkingSetSize', 'WorkingSetSize',
                'QuotaPeakPagedPoolUsage', 'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage',
                'QuotaNonPagedPoolUsage', 'PagefileUsage', 'PeakPagefileUsage')]
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        ctypes.windll.kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        ctypes.windll.psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE,
            ctypes.POINTER(Counters), wintypes.DWORD]
        if ctypes.windll.psapi.GetProcessMemoryInfo(
                ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            return counters.PeakWorkingSetSize
        return None
    import resource
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return value if sys.platform == 'darwin' else value * 1024


def save(report, directory):
    directory.mkdir(parents=True, exist_ok=True)
    try:
        report['process_lifetime_peak_bytes'] = peak_memory()
    except (OSError, ValueError):
        report['process_lifetime_peak_bytes'] = None
    (directory / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2), flush=True)


def revision(repo):
    return subprocess.check_output(['git', '-c', f'safe.directory={repo.as_posix()}',
        '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.digest()


def source_images(source, limit):
    """Exported event folders contain originals and proofs; never mix the two."""
    selected_root = source / 'originals' if (source / 'originals').is_dir() else source
    available = sorted(p for p in selected_root.rglob('*') if p.is_file() and p.suffix.lower() in {'.jpg', '.jpeg'})
    count = min(len(available), limit)
    if not count:
        raise ValueError('No JPEG inputs')
    return [available[i * len(available) // count] for i in range(count)], len(available)


def synthetic(root, slug, count):
    from PIL import Image, ImageDraw
    templates = root / '.templates'
    templates.mkdir(parents=True)
    for i in range(6):
        # Noise avoids unrealistically tiny solid-colour JPEGs. EXIF rotates a subset.
        width, height = ((1800, 1200), (1200, 1800), (2400, 1600))[i % 3]
        image = Image.effect_noise((width, height), 40).convert('RGB')
        ImageDraw.Draw(image).text((width // 3, height // 2), f'{100 + i}', fill='white', stroke_width=2)
        exif = Image.Exif()
        exif[274] = 6 if i >= 3 else 1
        for kind, scale in [('originals', 1), ('proofs', 0.4)]:
            path = templates / f'{kind}-{i}.jpg'
            rendered = image if scale == 1 else image.resize((int(width * scale), int(height * scale)))
            rendered.save(path, quality=82, exif=exif)
    for i in range(count):
        for kind in ('originals', 'proofs'):
            path = root / kind / slug / f'{slug}-{i:05d}.jpg'
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(templates / f'{kind}-{i % 6}.jpg', path)
    (root / '.synthetic.json').write_text(json.dumps({'slug': slug, 'count': count}))


def summarize(runs):
    values = [r['wall_seconds'] for r in runs]
    return {'median_seconds': statistics.median(values), 'range_seconds': [min(values), max(values)]}


def processing(args, directory):
    from preprocessor.pipeline import ProcessConfig, process_photo
    source = args.source.resolve()
    if PRIVATE.resolve().is_relative_to(source) or source.is_relative_to(PRIVATE.resolve()):
        raise ValueError('Source must be separate from private benchmark outputs')
    paths, available_count = source_images(source, args.limit)
    source_hashes = [digest(p) for p in paths]
    workers = args.workers or max(1, min(len(paths), max(2, (os.cpu_count() or 4) - 1)))
    headroom(sum(p.stat().st_size for p in paths) * 2)
    runs = []
    for number in range(args.repeats):
        output = directory / f'processing-{number}'
        config = ProcessConfig(event_slug='benchmark', output_root=output, skip_existing=False)
        started = time.perf_counter()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda pair: process_photo(str(pair[1]), config,
                f'benchmark-{pair[0]:05d}'), enumerate(paths)))
        elapsed = time.perf_counter() - started
        stages = {}
        for result in results:
            for stage, seconds in result.timings.items():
                stages[stage] = stages.get(stage, 0) + seconds
        run = {'wall_seconds': elapsed, 'successes': sum(r.success for r in results),
            'failures': sum(not r.success for r in results), 'photos_per_minute': len(paths) / elapsed * 60,
            'concurrent_task_seconds': stages, 'original_bytes': sizes(output / 'originals'),
            'proof_bytes': sizes(output / 'proofs')}
        runs.append(run)
        print(json.dumps({'processing_run': number, **run}), flush=True)
        save({'mode': 'processing_checkpoint', 'count': len(paths), 'workers': workers, 'runs': runs}, directory)
        if run['failures']:
            raise RuntimeError('Processing failures; input names/details deliberately omitted')
        # Remove only generated originals from this unique tool-owned run; sources remain untouched.
        shutil.rmtree(output / 'originals')
        shutil.rmtree(output / 'proofs')
    assert source_hashes == [digest(p) for p in paths], 'Source images changed'
    report = {'mode': 'processing', 'count': len(paths), 'workers': workers, 'runs': runs,
        'available_originals': available_count, 'input_kind': 'originals' if (source / 'originals').is_dir() else 'JPEG folder',
        'summary': summarize(runs), 'source_unchanged': True,
        'settings': {'proof_size': 1600, 'quality': 82, 'jpeg_mode': 'fast'},
        'storage_scenarios': {str(n): {
            'original_bytes': round(statistics.median(r['original_bytes'] for r in runs) / len(paths) * n),
            'proof_bytes': round(statistics.median(r['proof_bytes'] for r in runs) / len(paths) * n)
        } for n in (1000, 3000, 5000)}}
    if args.ocr:
        import importlib.util
        ocr_paths = paths[:args.ocr_limit]
        if not importlib.util.find_spec('rapidocr_onnxruntime'):
            report['ocr'] = {'status': 'unavailable', 'reason': 'Installed OCR package missing'}
        else:
            # RapidOCR's installed wheel bundles its ONNX models; refuse absent models.
            package = Path(importlib.util.find_spec('rapidocr_onnxruntime').origin).parent
            if len(list(package.rglob('*.onnx'))) < 3:
                report['ocr'] = {'status': 'unavailable', 'reason': 'Bundled local models missing'}
            else:
                from preprocessor.bib_scan import scan_bibs_for_photo
                from preprocessor.bib_ocr import describe_ocr_runtime
                config.auto_bib_scan_enabled = True
                config.auto_bib_scan_backend = 'ocr'
                config.ocr_device = 'cpu'
                ocr_runs = []
                for number in range(args.repeats):
                    started = time.perf_counter()
                    # Fixed single worker avoids multiplying model memory during discovery.
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        detections = list(pool.map(lambda p: scan_bibs_for_photo(str(p), config), ocr_paths))
                    ocr_runs.append({'wall_seconds': time.perf_counter() - started,
                        'detections': sum(len(d) for d in detections)})
                    print(json.dumps({'ocr_run': number, **ocr_runs[-1]}), flush=True)
                report['ocr'] = {'status': 'measured', 'count': len(ocr_paths), 'workers': 1,
                    'runtime': describe_ocr_runtime('cpu'), 'runs': ocr_runs, 'summary': summarize(ocr_runs)}
    return report


class UploadSession:
    def __init__(self, directory, count):
        import httpx
        from preprocessor import store_api
        self.client = httpx.Client(base_url=BASE, timeout=60, trust_env=False)
        config = self.client.get('/api/config')
        config.raise_for_status()
        if config.json()['site_name'] != 'Local synthetic photo store':
            raise ValueError('Refusing non-local stack')
        # Generated synthetic data only; no source-directory parameter exists here.
        self.slug = 'bench-' + uuid4().hex[:12]
        self.root = directory / self.slug
        headroom(count * 4 * 1024 * 1024)
        synthetic(self.root, self.slug, count)
        started = time.perf_counter()
        login = self.client.post('/api/admin/login', json={'admin_token': TOKEN})
        login.raise_for_status()
        self.headers = {'Authorization': 'Bearer ' + login.json()['access_token']}
        created = self.client.post('/api/admin/events', headers=self.headers, json={
            'slug': self.slug, 'name': 'Synthetic workflow benchmark',
            'date': datetime.now(timezone.utc).isoformat(), 'photo_price_pence': 0})
        created.raise_for_status()
        self.event = created.json()['id']
        self.creation_seconds = time.perf_counter() - started
        self.actual = store_api.upload_photo
        self.calls = []
        self.lock = threading.Lock()

    def call(self, *args):
        start = time.perf_counter()
        row = {'kind': args[4], 'payload_bytes': args[5].stat().st_size, 'accepted': False}
        try:
            result = self.actual(*args)
            row['accepted'] = True
            return result
        finally:
            row['request_seconds'] = time.perf_counter() - start
            with self.lock:
                self.calls.append(row)

    def run(self, workers=4, operation='upload', fault=None, **kwargs):
        from preprocessor.workers.deploy_worker import DeployWorker
        from preprocessor import store_api
        import preprocessor.config as cfg
        worker = DeployWorker(upload_bibs=False, max_workers=workers, operation=operation, **kwargs)
        finished, verified = [], []
        worker.finished.connect(lambda ok, msg: finished.append(ok))
        def diagnostic(message):
            if 'FAILED' in message:
                with self.lock:
                    with (self.root.parent / 'worker-errors.log').open('a', encoding='utf-8') as stream:
                        stream.write(message + '\n')
        worker.log.connect(diagnostic)
        worker.verification.connect(verified.append)
        offset = len(self.calls)
        started = time.perf_counter()
        phases = {}
        verification_passes = []
        import httpx
        request_rows = []
        actual_request = httpx.Client.request
        def request(client, method, url, **values):
            before = time.perf_counter()
            row = {'status': None, 'error': None}
            try:
                response = actual_request(client, method, url, **values)
                row['status'] = response.status_code
                return response
            except Exception as exc:
                row['error'] = type(exc).__name__
                raise
            finally:
                row['seconds'] = time.perf_counter() - before
                with self.lock:
                    request_rows.append(row)
        actual_batch = worker._upload_batch
        actual_verify = worker._verify
        def batch(*values):
            before = time.perf_counter()
            try:
                return actual_batch(*values)
            finally:
                phases[values[1] + '_upload_wall_seconds'] = time.perf_counter() - before
        def verify(*values):
            before = time.perf_counter()
            try:
                return actual_verify(*values)
            finally:
                verification_passes.append(time.perf_counter() - before)
                phases['verification_pass_wall_seconds'] = list(verification_passes)
        with ExitStack() as stack:
            for name, value in {'get_store_url': BASE, 'get_admin_credential': TOKEN,
                    'get_event_slug': self.slug, 'get_output_root': str(self.root)}.items():
                stack.enter_context(patch.object(cfg, name, return_value=value))
            stack.enter_context(patch.object(store_api, 'upload_photo', side_effect=
                (lambda *a: fault(worker, *a)) if fault else self.call))
            stack.enter_context(patch.object(worker, '_upload_batch', side_effect=batch))
            stack.enter_context(patch.object(worker, '_verify', side_effect=verify))
            stack.enter_context(patch.object(httpx.Client, 'request', new=request))
            worker.run()
        calls = self.calls[offset:]
        return {'wall_seconds': time.perf_counter() - started,
            'success': finished[-1] if finished else False, 'attempts': len(calls),
            'phases': phases,
            'http_requests': len(request_rows),
            'http_rate_limits': sum(r['status'] == 429 for r in request_rows),
            'http_failures': sum(r['error'] is not None or (r['status'] or 0) >= 400 for r in request_rows),
            'payload_bytes_attempted': sum(c['payload_bytes'] for c in calls),
            'payload_bytes_accepted': sum(c['payload_bytes'] for c in calls if c['accepted']),
            'concurrent_request_seconds': {kind: sum(c['request_seconds'] for c in calls if c['kind'] == kind)
                for kind in ('proof', 'original')},
            'missing': verified[-1].missing_upload_count if verified else None,
            'mismatched': (len(getattr(verified[-1], 'mismatched_proofs', [])) +
                           len(getattr(verified[-1], 'mismatched_originals', []))) if verified else None,
            'unavailable': len(getattr(verified[-1], 'unavailable', [])) if verified else None}

    def integrity(self):
        from preprocessor import store_api
        paths = [p for kind in ('originals', 'proofs') for p in (self.root / kind / self.slug).glob('*.jpg')]
        statuses = store_api.get_photo_upload_statuses(BASE, TOKEN, self.event)
        records = sum(s.record_exists for s in statuses.values())
        mismatches = sum(not (PHOTO_ROOT / p.relative_to(self.root)).exists() or
            digest(p) != digest(PHOTO_ROOT / p.relative_to(self.root)) for p in paths)
        return {'files_checked': len(paths), 'mismatches': mismatches, 'database_records': records}

    def close(self):
        self.client.close()
        # These are tool-created fixtures, never operator input or server/photo volumes.
        if self.root.resolve().is_relative_to(PRIVATE.resolve()) and (self.root / '.synthetic.json').exists():
            shutil.rmtree(self.root)


def uploads(args, directory):
    from preprocessor import store_api
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication([])
    runs = []
    for number in range(args.repeats):
        if number:
            cooldown()
        session = UploadSession(directory, args.limit)
        try:
            run = session.run(args.workers or 4)
            assert run['success'], run
            repeat = session.run(args.workers or 4)
            assert repeat['success'] and repeat['attempts'] == 0, repeat
            started = time.perf_counter()
            verified = session.run(operation='verify')
            verification_seconds = time.perf_counter() - started
            integrity = session.integrity()
            assert not integrity['mismatches'] and integrity['database_records'] == args.limit
            ids = sorted(p.stem for p in (session.root / 'proofs' / session.slug).glob('*.jpg'))
            started = time.perf_counter()
            bibs = store_api.upload_bib_tags(BASE, TOKEN, session.event,
                [{'photo_id': p, 'bib': str(100 + i), 'confidence': 1.0} for i, p in enumerate(ids)])
            bib_seconds = time.perf_counter() - started
            run.update({'repeat': repeat, 'verification_seconds': verification_seconds,
                'verification_success': verified['success'], 'integrity': integrity,
                'event_creation_seconds': session.creation_seconds, 'bib_seconds': bib_seconds,
                'bib_tags_added': bibs.get('added'), 'original_bytes': sizes(session.root / 'originals'),
                'proof_bytes': sizes(session.root / 'proofs')})
            runs.append(run)
            print(json.dumps({'upload_run': number, **run}), flush=True)
            save({'mode': 'upload_checkpoint', 'count': args.limit, 'runs': runs}, directory)
        finally:
            session.close()
    app.processEvents()
    return {'mode': 'upload', 'count': args.limit, 'workers': args.workers or 4,
        'runs': runs, 'summary': summarize(runs),
        'verification_mode': 'sha256' if hasattr(store_api, 'verify_photos') else 'presence',
        'limitations': 'Loopback end-to-end request timing includes API ingest/DB; not WAN throughput. Payload bytes exclude HTTP framing. Independent file hashes supplement the installed uploader verification mode.'}


def recovery(args, directory):
    import httpx
    from preprocessor import store_api
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication([])
    rows = []
    for scenario in ('connection_loss', 'server_rejection', 'lost_response', 'cancel'):
        cooldown()
        session = UploadSession(directory, args.limit)
        target = sorted((session.root / 'originals' / session.slug).glob('*.jpg'))[0]
        injections = []
        def fault(worker, *values):
            if values[5] == target:
                injections.append(scenario)
                if scenario == 'connection_loss':
                    raise httpx.ConnectError('Synthetic connection loss')
                if scenario == 'server_rejection':
                    raise httpx.HTTPStatusError('Synthetic rejection', request=httpx.Request('POST', BASE),
                        response=httpx.Response(400))
                result = session.call(*values)
                if scenario == 'lost_response':
                    raise httpx.ReadTimeout('Synthetic lost response after accepted write')
                worker.stop()
                return result
            return session.call(*values)
        try:
            interrupted = session.run(workers=1, fault=fault)
            assert injections, 'Fault was not exercised'
            verified = session.run(operation='verify')
            repaired = session.run(workers=1)
            assert repaired['success'], repaired
            integrity = session.integrity()
            assert integrity['mismatches'] == 0 and integrity['database_records'] == args.limit
            repeated = session.run(workers=1)
            assert repeated['success'] and repeated['attempts'] == 0
            rows.append({'scenario': scenario, 'injections': len(injections), 'initial': interrupted,
                'verification': verified, 'recovery': repaired, 'integrity': integrity,
                'manual_actions': 'Verify, then rerun upload; no repair to already-present files'})
        finally:
            session.close()
    # Actual child-process death after accepted writes, without touching server services.
    cooldown()
    session = UploadSession(directory, args.limit)
    marker = session.root / 'child-progress'
    child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), 'child',
        '--child-root', str(session.root), '--child-event', str(session.event),
        '--preprocessor', str(args.preprocessor)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 120
        while not marker.exists():
            if child.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError('Child did not acknowledge accepted uploads')
            time.sleep(0.1)
        child.kill()
        child.wait(timeout=30)
        verified = session.run(operation='verify')
        repaired = session.run(workers=1)
        assert repaired['success']
        integrity = session.integrity()
        assert integrity['mismatches'] == 0 and integrity['database_records'] == args.limit
        rows.append({'scenario': 'process_death', 'verification': verified,
            'recovery': repaired, 'integrity': integrity, 'accepted_before_kill': int(marker.read_text())})
        # Presence-only verification should be exposed, not strengthened by this measurement slice.
        target = sorted((session.root / 'originals' / session.slug).glob('*.jpg'))[0]
        destination = PHOTO_ROOT / target.relative_to(session.root)
        original = destination.read_bytes()
        try:
            destination.write_bytes(b'')
            presence = session.run(operation='verify')
            damaged = session.integrity()
            rows.append({'scenario': 'zero_byte_file', 'verification': presence,
                'independent_integrity': damaged})
            assert damaged['mismatches'] == 1
            if hasattr(store_api, 'verify_photos'):
                assert not presence['success'] and presence['mismatched'] == 1
        finally:
            destination.write_bytes(original)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=30)
        session.close()
    # Existing upload-missing selection is exercised separately rather than normal rerun.
    cooldown()
    session = UploadSession(directory, args.limit)
    target = sorted((session.root / 'originals' / session.slug).glob('*.jpg'))[-1]
    def missing_fault(worker, *values):
        if values[5] == target:
            raise httpx.ConnectError('Synthetic missing original')
        return session.call(*values)
    try:
        session.run(workers=1, fault=missing_fault)
        result = session.run(workers=1, operation='upload_missing', missing_originals=[target])
        assert result['success'] and result['attempts'] == 1
        rows.append({'scenario': 'upload_missing', 'recovery': result, 'integrity': session.integrity()})
    finally:
        session.close()
    app.processEvents()
    return {'mode': 'recovery', 'count': args.limit, 'scenarios': rows,
        'limitations': 'Transport faults injected at client boundary; server rejection simulated. Process death is real. No production fault injection.'}


def child_upload(args):
    import httpx
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication([])
    root = args.child_root.resolve()
    if not root.is_relative_to(PRIVATE.resolve()) or not root.name.startswith('bench-'):
        raise ValueError('Child requires generated private synthetic output')
    generated = json.loads((root / '.synthetic.json').read_text())
    if generated['slug'] != root.name:
        raise ValueError('Synthetic marker mismatch')
    session = UploadSession.__new__(UploadSession)
    session.client = httpx.Client(base_url=BASE, trust_env=False)
    response = session.client.get('/api/config')
    response.raise_for_status()
    if response.json()['site_name'] != 'Local synthetic photo store':
        raise ValueError('Not isolated local server')
    from preprocessor import store_api
    session.root, session.slug, session.event = root, root.name, args.child_event
    session.actual, session.calls, session.lock = store_api.upload_photo, [], threading.Lock()
    def pause_after_commit(worker, *values):
        result = session.call(*values)
        if len(session.calls) == 3:
            (root / 'child-progress').write_text('3')
            time.sleep(120)
        return result
    session.run(workers=1, fault=pause_after_commit)
    session.close()


def database_inventory():
    query = """SELECT json_build_object('database_bytes',pg_database_size(current_database()),
      'events',(SELECT count(*) FROM events),'photos',(SELECT count(*) FROM photos),
      'schema',(SELECT version_num FROM alembic_version));"""
    result = subprocess.run(['docker', '--context', 'desktop-linux', 'compose', '--env-file',
        'scripts/local.env', '-p', 'race-photo-local', '-f', 'compose.local.yml', 'exec', '-T',
        'postgres', 'psql', '-U', 'photostore', '-d', 'photostore', '-Atc', query],
        cwd=ROOT, capture_output=True, text=True, timeout=30)
    if result.returncode:
        return {'status': 'unavailable', 'reason': 'Local database inspection failed'}
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['processing', 'upload', 'recovery', 'inventory', 'child'])
    parser.add_argument('--source', type=Path)
    parser.add_argument('--preprocessor', type=Path, default=ROOT.parent / 'race-photo-preprocessor')
    parser.add_argument('--limit', type=int, default=1000)
    parser.add_argument('--workers', type=int, default=0)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--ocr', action='store_true')
    parser.add_argument('--ocr-limit', type=int, default=100)
    parser.add_argument('--child-root', type=Path)
    parser.add_argument('--child-event', type=int)
    args = parser.parse_args()
    if min(args.limit, args.repeats, args.ocr_limit) < 1 or args.workers < 0:
        parser.error('Counts/repeats must be positive and workers nonnegative')
    if args.mode == 'processing' and args.source is None:
        parser.error('processing requires --source')
    sys.path.insert(0, str(args.preprocessor.resolve()))
    if args.mode == 'child':
        child_upload(args)
        return
    directory = PRIVATE / (datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S') + '-' + uuid4().hex[:8])
    directory.mkdir(parents=True)
    with experiment_lock():
        if args.mode == 'processing':
            report = processing(args, directory)
        elif args.mode == 'upload':
            report = uploads(args, directory)
        elif args.mode == 'recovery':
            report = recovery(args, directory)
        else:
            report = {'mode': 'inventory', 'photo_bytes': {
                kind: sizes(PHOTO_ROOT / kind) for kind in ('originals', 'proofs', 'cache', 'zips')},
                'benchmark_bytes': sizes(PRIVATE), 'disk_free_bytes': shutil.disk_usage(ROOT).free,
                'database': database_inventory(),
                'limitations': 'Local disk only; benchmark outputs and server copies are separate physical copies.'}
    report.update({'server_commit': revision(ROOT), 'desktop_commit': revision(args.preprocessor.resolve()),
        'python': platform.python_version(), 'logical_cpus': os.cpu_count(),
        'timestamp_utc': datetime.now(timezone.utc).isoformat()})
    save(report, directory)


if __name__ == '__main__':
    main()
