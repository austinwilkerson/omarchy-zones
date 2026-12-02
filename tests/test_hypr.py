"""Tests for direct Unix domain socket IPC and [[BATCH]] queries in zones/hypr.py."""
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

from zones import hypr


class FakeHyprSocket:
    def __init__(self, socket_path, responder):
        self.path = Path(socket_path)
        self.responder = responder
        self.requests = []
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(str(self.path))
        self.sock.listen(8)
        self.sock.settimeout(0.2)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(1.0)
                data = conn.recv(65536).decode('utf-8')
                self.requests.append(data)
                reply = self.responder(data)
                conn.sendall(reply.encode('utf-8'))

    def close(self):
        self._stop.set()
        self.sock.close()
        self._thread.join(timeout=2)


class HyprSocketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='hypr-sock-', dir='/tmp')
        self.runtime = Path(self.tmp.name)
        self.instance = 'test-sig'
        sock_dir = self.runtime / 'hypr' / self.instance
        sock_dir.mkdir(parents=True)
        self.sock_path = sock_dir / '.socket.sock'

    def tearDown(self):
        self.tmp.cleanup()

    def test_direct_socket_json_and_batch_snapshot(self):
        def respond(payload):
            if payload == 'j/monitors':
                return json.dumps([{'id': 0, 'name': 'DP-1'}])
            if payload.startswith('[[BATCH]]'):
                cmds = payload[len('[[BATCH]]'):].split(';')
                replies = []
                for cmd in cmds:
                    if cmd == 'j/monitors':
                        replies.append(json.dumps([{'id': 0, 'name': 'DP-1', 'x': 0, 'y': 0, 'width': 1920, 'height': 1080, 'scale': 1}]))
                    elif cmd == 'j/workspaces':
                        replies.append(json.dumps([{'id': 1, 'tiledLayout': 'floating'}]))
                    elif cmd == 'j/layers':
                        replies.append(json.dumps({}))
                    elif cmd == 'j/getoption general:border_size':
                        replies.append(json.dumps({'int': 2}))
                    elif cmd == 'j/getoption plugin:hyprbars:bar_height':
                        replies.append(json.dumps({'int': 30}))
                    elif cmd == 'j/getoption plugin:hyprbars:enabled':
                        replies.append(json.dumps({'bool': True}))
                    elif cmd == 'j/getoption plugin:hyprbars:workspace_tag':
                        replies.append('no such option')
                    elif cmd == 'j/activewindow':
                        replies.append(json.dumps({'address': '0x1', 'at': [10, 20], 'size': [400, 300]}))
                    elif cmd == 'j/cursorpos':
                        replies.append(json.dumps({'x': 100, 'y': 200}))
                    else:
                        replies.append('ok')
                # Simulate Hyprland's trailing \n\n\n batch delimiter.
                return '\n\n\n'.join(replies) + '\n\n\n'
            return 'ok'

        server = FakeHyprSocket(self.sock_path, respond)
        self.addCleanup(server.close)
        env = {'XDG_RUNTIME_DIR': str(self.runtime), 'HYPRLAND_INSTANCE_SIGNATURE': self.instance}
        with patch.dict(os.environ, env, clear=False), \
             patch.object(hypr.subprocess, 'run', side_effect=AssertionError('subprocess must not be forked')):
            self.assertEqual(hypr.monitors(), [{'id': 0, 'name': 'DP-1'}])
            mons, ws_map, layer_data, metrics = hypr.geometry_snapshot()
            self.assertEqual(mons[0]['name'], 'DP-1')
            self.assertEqual(ws_map[1]['tiledLayout'], 'floating')
            self.assertEqual(layer_data, {})
            self.assertEqual(metrics, {'border': 2, 'titlebar': 30, 'enabled': True, 'tag': ''})
            active, cursor = hypr.drag_snapshot()
            self.assertEqual(active['address'], '0x1')
            self.assertEqual(cursor, {'x': 100, 'y': 200})

        self.assertEqual(len(server.requests), 3)
        self.assertEqual(server.requests[0], 'j/monitors')
        self.assertTrue(server.requests[1].startswith('[[BATCH]]j/monitors;j/workspaces;j/layers;'))
        self.assertEqual(server.requests[2], '[[BATCH]]j/activewindow;j/cursorpos')

    def test_falls_back_to_hyprctl_when_env_unset(self):
        class Result:
            stdout = '[{"name":"FALLBACK-1"}]'

        clean_env = {k: v for k, v in os.environ.items()
                     if k not in ('HYPRLAND_INSTANCE_SIGNATURE', 'XDG_RUNTIME_DIR')}
        with patch.dict(os.environ, clean_env, clear=True), \
             patch.object(hypr.subprocess, 'run', return_value=Result()) as run:
            self.assertEqual(hypr.monitors(), [{'name': 'FALLBACK-1'}])
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0], ['hyprctl', 'monitors', '-j'])


if __name__ == '__main__':
    unittest.main()
