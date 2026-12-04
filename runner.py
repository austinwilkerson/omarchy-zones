#!/usr/bin/env python3
"""Build an ABI-specific observer in the user cache, then start the snap backend."""
import argparse
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
from zones.observer import verify_observer_library

ROOT = Path(__file__).resolve().parent
BUILD = None
MANIFEST_NAME = 'observer.manifest.json'


def status(state, message=''):
    print(json.dumps(dict(event='setup', state=state, message=message)), flush=True)


def stop(*_):
    if BUILD is not None and BUILD.poll() is None:
        try:
            os.killpg(BUILD.pid, signal.SIGTERM)
            BUILD.wait(timeout=3)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(BUILD.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            BUILD.wait()
        except ProcessLookupError:
            pass
    raise SystemExit(0)


def build_key(root, version):
    digest = hashlib.sha256(json.dumps(version, sort_keys=True).encode())
    for name in ('native/pointer-observer.cpp', 'scripts/build-observer.sh'):
        digest.update((root / name).read_bytes())
    return digest.hexdigest()[:24]


def _ensure_private_dir(base, parts):
    base.mkdir(parents=True, exist_ok=True)
    current = base
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise RuntimeError('Refusing to use symlinked cache directory: ' + str(current))
        try:
            os.mkdir(current, 0o700)
        except FileExistsError:
            pass
        st = os.lstat(current)
        if not stat.S_ISDIR(st.st_mode):
            raise RuntimeError('Cache path is not a directory: ' + str(current))
        if hasattr(os, 'geteuid') and st.st_uid != os.geteuid():
            raise RuntimeError('Cache directory is not owned by the current user: ' + str(current))
        os.chmod(current, 0o700)
    return current


def _read_manifest_digest(manifest_path, expected_key):
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(manifest_path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        if hasattr(os, 'geteuid') and st.st_uid != os.geteuid():
            return None
        if st.st_mode & 0o022:
            return None
        raw = os.read(fd, 16384)
    finally:
        os.close(fd)
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or data.get('build_key') != expected_key:
        return None
    digest = data.get('binary_sha256')
    if not isinstance(digest, str) or len(digest) != 64:
        return None
    return digest


def _write_manifest(directory, manifest_path, key, binary_sha256):
    payload = json.dumps({'build_key': key, 'binary_sha256': binary_sha256}, sort_keys=True) + '\n'
    fd, tmp_name = tempfile.mkstemp(prefix='.manifest-', dir=directory)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, payload.encode('utf-8'))
        os.close(fd)
        fd = None
        if manifest_path.is_symlink():
            manifest_path.unlink()
        os.replace(tmp_name, manifest_path)
    finally:
        if fd is not None:
            os.close(fd)
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def _cached_library_valid(library, manifest_path, key):
    expected = _read_manifest_digest(manifest_path, key)
    if expected is None:
        return False
    try:
        verify_observer_library(library, expected_sha256=expected)
        return True
    except RuntimeError:
        return False


def ensure_observer(root=ROOT, cache=None, *, force_rebuild=False):
    global BUILD
    version = json.loads(subprocess.check_output(['hyprctl','version','-j'], text=True, timeout=5))
    if not isinstance(version, dict) or not version.get('abiHash'):
        raise RuntimeError('This Hyprland does not report its ABI. Use an Omarchy release with Floating workspace mode and a matching Hyprland SDK.')
    cache = Path(cache or os.environ.get('XDG_CACHE_HOME') or Path.home()/'.cache')
    key = build_key(root, version)
    directory = _ensure_private_dir(cache, ('omarchy-zones', 'native', key))
    library = directory / 'observer.so'
    manifest_path = directory / MANIFEST_NAME
    lock_path = directory / '.build.lock'
    lock_flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0)
    try:
        lock_fd = os.open(lock_path, lock_flags, 0o600)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise RuntimeError('Refusing to use symlinked build lock: ' + str(lock_path)) from error
        raise
    with os.fdopen(lock_fd, 'a+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if force_rebuild:
            # Retry invalidates only this ABI/source cache, under the build lock.
            library.unlink(missing_ok=True)
            manifest_path.unlink(missing_ok=True)
        elif _cached_library_valid(library, manifest_path, key):
            return library
        else:
            # Discard any unverified, tampered, or symlinked cache entry before rebuilding.
            if library.is_symlink() or library.exists():
                library.unlink(missing_ok=True)
            if manifest_path.is_symlink() or manifest_path.exists():
                manifest_path.unlink(missing_ok=True)
        status('building', 'Preparing Floating Snap Zones for this Hyprland version…')
        with tempfile.TemporaryFile(mode='w+') as log:
            BUILD = subprocess.Popen(['bash',str(root/'scripts/build-observer.sh'),str(library)],
                                     stdout=log,stderr=log,start_new_session=True)
            try:
                result = BUILD.wait(timeout=120)
            except subprocess.TimeoutExpired:
                os.killpg(BUILD.pid,signal.SIGKILL)
                BUILD.wait()
                raise RuntimeError('The native helper build timed out. Open Floating Snap Zones and choose Retry setup.')
            finally:
                BUILD = None
            if result:
                log.seek(0)
                detail = log.read()[-12000:]
                (directory/'build.log').write_text(detail)
                raise RuntimeError('Could not build the helper. Check that base-devel and the matching Hyprland headers are installed. Build details: '+str(directory/'build.log'))
        if library.is_symlink() or not library.is_file():
            raise RuntimeError('The build completed without producing the helper.')
        os.chmod(library, 0o700)
        binary_sha256 = verify_observer_library(library)
        _write_manifest(directory, manifest_path, key, binary_sha256)
    return library


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--rebuild-observer',action='store_true',help='Discard this cached observer and compile it again')
    parser.add_argument('backend_args', nargs=argparse.REMAINDER)
    options = parser.parse_args()
    args = options.backend_args
    if args[:1] == ['--']: args=args[1:]
    signal.signal(signal.SIGTERM,stop)
    signal.signal(signal.SIGINT,stop)
    status('checking')
    try:
        library=ensure_observer(force_rebuild=options.rebuild_observer)
        expected_sha256=verify_observer_library(library)
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as error:
        status('error',str(error))
        return 78
    status('starting')
    os.execv(sys.executable,[sys.executable,'-B',str(ROOT/'zonesd.py'),'--observer',str(library),'--observer-sha256',expected_sha256,*args])


if __name__=='__main__': sys.exit(main())
