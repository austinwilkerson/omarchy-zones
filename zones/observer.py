"""Read Zones-only button-state and compositor lifecycle events from Hyprland's IPC socket."""
import errno
import hashlib
import hmac
import json
import os
from pathlib import Path
import select
import socket
import stat
import time
from . import hypr

PLUGIN_NAME = 'omarchy-zones-observer'
MAX_LINE_BYTES = 262144
INITIAL_BACKOFF = 0.25
MAX_BACKOFF = 10.0

RELEVANT_EVENTS = frozenset({
    'openwindow',
    'closewindow',
    'workspace',
    'workspacev2',
    'focusedmon',
    'focusedmonv2',
    'monitoradded',
    'monitoraddedv2',
    'monitorremoved',
    'monitorremovedv2',
    'configreloaded',
    'changefloatingmode',
})


def verify_observer_library(path, *, expected_sha256=None):
    """Verify observer.so is a user-owned, non-symlink regular file with safe permissions and optional SHA-256."""
    target = Path(path)
    if target.is_symlink():
        raise RuntimeError('Refusing to load symlinked observer library: ' + str(target))
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(target, flags)
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise RuntimeError('Refusing to load symlinked observer library: ' + str(target)) from error
        raise RuntimeError('Build native/observer.so with scripts/build-observer.sh') from error
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RuntimeError('Observer library is not a regular file: ' + str(target))
        if hasattr(os, 'geteuid') and st.st_uid != os.geteuid():
            raise RuntimeError('Observer library is not owned by the current user: ' + str(target))
        if st.st_mode & 0o022:
            raise RuntimeError('Observer library has unsafe group/world write permissions: ' + str(target))
        digest = hashlib.sha256()
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            digest.update(chunk)
        actual = digest.hexdigest()
    finally:
        os.close(fd)
    if expected_sha256 is not None and not hmac.compare_digest(actual, expected_sha256):
        raise RuntimeError('Observer library failed SHA-256 integrity verification')
    return actual


class PointerObserver:
    _closed = False
    _backoff = INITIAL_BACKOFF
    _next_reconnect = 0.0
    error = None

    def __init__(self, library=None, expected_sha256=None):
        self.socket = None
        self.owned = False
        self.library = Path(library) if library else Path(__file__).resolve().parents[1] / 'native/observer.so'
        self.expected_sha256 = expected_sha256
        self.buffer = b''
        self.state = None
        self.error = None
        self._closed = False
        self._backoff = INITIAL_BACKOFF
        self._next_reconnect = 0.0
        try:
            self._connect_socket()
            self._load_plugin()
            self.state = dict(left=False, right=False, sequence=0)
        except Exception as error:
            self.error = str(error)
            self._close_socket()
            if self.owned:
                self._unload_owned()
            self._next_reconnect = time.monotonic() + self._backoff

    def _socket_path(self):
        instance = os.environ['HYPRLAND_INSTANCE_SIGNATURE']
        return Path(os.environ['XDG_RUNTIME_DIR']) / 'hypr' / instance / '.socket2.sock'

    def _connect_socket(self):
        path = self._socket_path()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(2)
            sock.connect(str(path))
            sock.setblocking(False)
        except Exception:
            sock.close()
            raise
        self._close_socket()
        self.socket = sock
        self.buffer = b''

    def _unload_existing(self, plugins):
        existing = [p for p in plugins if p.get('name') == PLUGIN_NAME]
        if not existing:
            return
        candidates = []
        for entry in existing:
            path = entry.get('path')
            if isinstance(path, str) and path and path not in candidates:
                candidates.append(path)
        lib_str = str(self.library)
        if lib_str not in candidates:
            candidates.append(lib_str)
        # Also consider sibling ABI/source cache slots from earlier versions.
        parent = self.library.parent.parent
        if parent.name == 'native' and parent.is_dir() and not parent.is_symlink():
            for sibling in sorted(parent.glob('*/observer.so')):
                if sibling.is_symlink():
                    continue
                sib_str = str(sibling)
                if sib_str not in candidates:
                    candidates.append(sib_str)
        for candidate in candidates:
            try:
                reply = hypr._ctl('plugin', 'unload', candidate)
                if reply.strip().lower().startswith('ok'):
                    break
            except Exception:
                continue

    def _load_plugin(self):
        verify_observer_library(self.library, expected_sha256=self.expected_sha256)
        plugins = json.loads(hypr._ctl('plugin', 'list', '-j'))
        self._unload_existing(plugins)
        result = hypr._ctl('plugin', 'load', str(self.library))
        if not result.strip().lower().startswith('ok'):
            raise RuntimeError(result.strip())
        self.owned = True

    def _close_socket(self):
        if self.socket is not None:
            try:
                self.socket.close()
            except OSError:
                pass
            self.socket = None
        self.buffer = b''

    def _unload_owned(self):
        if self.owned:
            try:
                hypr._ctl('plugin', 'unload', str(self.library))
            except Exception:
                pass
            self.owned = False

    def _handle_disconnect(self, reason):
        self._close_socket()
        self.state = None
        self.error = str(reason)
        self._next_reconnect = time.monotonic() + self._backoff

    def maybe_reconnect(self, now=None):
        """Attempt bounded exponential-backoff reconnect when disconnected."""
        if self._closed or self.socket is not None:
            return self.socket is not None
        now = time.monotonic() if now is None else now
        if now < self._next_reconnect:
            return False
        try:
            self._connect_socket()
            plugins = json.loads(hypr._ctl('plugin', 'list', '-j'))
            if not any(p.get('name') == PLUGIN_NAME for p in plugins):
                self._load_plugin()
            self.state = dict(left=False, right=False, sequence=0)
            self.error = None
            self._backoff = INITIAL_BACKOFF
            self._next_reconnect = 0.0
            return True
        except Exception as error:
            self._close_socket()
            self.state = None
            self.error = str(error)
            self._backoff = min(self._backoff * 2, MAX_BACKOFF)
            self._next_reconnect = now + self._backoff
            return False

    def wait(self, timeout):
        """Block until socket data arrives or timeout expires."""
        if self.socket is None:
            remaining = max(0.05, self._next_reconnect - time.monotonic())
            time.sleep(min(timeout, remaining))
            return False
        try:
            ready, _, _ = select.select([self.socket], [], [], timeout)
            return bool(ready)
        except (OSError, ValueError) as error:
            self._handle_disconnect(error)
            return False

    def read_events(self):
        """Drain socket and return (pointer_transitions, hypr_events) in arrival order."""
        pointer_events = []
        hypr_events = []
        if self.state is None or self.socket is None:
            return pointer_events, hypr_events
        while True:
            try:
                part = self.socket.recv(16384)
            except BlockingIOError:
                break
            except OSError as error:
                self._handle_disconnect(error)
                break
            if not part:
                self._handle_disconnect('Pointer observer socket closed')
                break
            self.buffer += part
            # Process complete lines incrementally before checking the cap on an incomplete line.
            while b'\n' in self.buffer:
                line, self.buffer = self.buffer.split(b'\n', 1)
                if line.startswith(b'omarchy-zones-pointer>>'):
                    try:
                        msg = json.loads(line.split(b'>>', 1)[1])
                        if (isinstance(msg, dict) and type(msg.get('left')) is bool
                                and type(msg.get('right')) is bool
                                and type(msg.get('sequence')) is int):
                            self.state = msg
                            pointer_events.append(msg)
                    except (ValueError, KeyError, TypeError):
                        pass
                elif b'>>' in line:
                    event_name = line.split(b'>>', 1)[0].decode('utf-8', errors='ignore')
                    if event_name in RELEVANT_EVENTS:
                        hypr_events.append(event_name)
            if len(self.buffer) > MAX_LINE_BYTES:
                self._handle_disconnect('Pointer observer line exceeded buffer cap')
                break
        return pointer_events, hypr_events

    def read(self):
        """Backward-compatible helper returning the latest pointer state or None."""
        self.read_events()
        return self.state

    def close(self):
        self._closed = True
        self._close_socket()
        self._unload_owned()
