import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch
from zones import hypr
from zones.observer import PointerObserver


class ObserverTests(unittest.TestCase):
    def setUp(self):
        self.reader, self.writer = socket.socketpair()
        self.reader.setblocking(False)
        self.observer = object.__new__(PointerObserver)
        self.observer.socket = self.reader
        self.observer.state = dict(left=False, right=False, sequence=0)
        self.observer.buffer = b''
        self.observer.owned = False

    def tearDown(self):
        self.observer.close()
        self.writer.close()

    def test_filters_unrelated_events_and_partial_packets(self):
        self.writer.sendall(b'windowtitle>>private title ignored\nomarchy-zones-pointer>>{"left":true,')
        self.assertFalse(self.observer.read()['left'])
        self.writer.sendall(b'"right":false,"sequence":1}\n')
        self.assertTrue(self.observer.read()['left'])
        self.assertEqual(self.observer.buffer, b'')

    def test_preserves_all_pointer_transitions_in_order_and_collects_hypr_events(self):
        payload = (
            b'openwindow>>0x1,1,foot,Foot\n'
            b'omarchy-zones-pointer>>{"left":true,"right":false,"sequence":1}\n'
            b'workspacev2>>2,2\n'
            b'omarchy-zones-pointer>>{"left":false,"right":false,"sequence":2}\n'
            b'windowtitle>>ignored\n'
        )
        self.writer.sendall(payload)
        pointer_events, hypr_events = self.observer.read_events()
        self.assertEqual([e['sequence'] for e in pointer_events], [1, 2])
        self.assertTrue(pointer_events[0]['left'])
        self.assertFalse(pointer_events[1]['left'])
        self.assertEqual(hypr_events, ['openwindow', 'workspacev2'])
        self.assertEqual(self.observer.state['sequence'], 2)

    def test_large_burst_of_normal_events_does_not_trigger_overflow(self):
        # >300 KiB of normal lines processed incrementally must not drop the connection.
        filler = b'windowtitle>>' + (b'x' * 1000) + b'\n'
        total_lines = 320
        chunks = filler * total_lines + b'omarchy-zones-pointer>>{"left":true,"right":false,"sequence":9}\n'
        view = memoryview(chunks)
        sent = 0
        seen = []
        while sent < len(chunks):
            try:
                sent += self.writer.send(view[sent:sent + 16384])
            except BlockingIOError:
                pass
            ptr_events, _ = self.observer.read_events()
            seen.extend(ptr_events)
        ptr_events, _ = self.observer.read_events()
        seen.extend(ptr_events)
        self.assertIsNotNone(self.observer.state)
        self.assertEqual([e['sequence'] for e in seen], [9])

    def test_unterminated_oversized_line_disconnects(self):
        self.observer.buffer = b'x' * 262140
        self.writer.sendall(b'yyyyyyyy')
        self.observer.read_events()
        self.assertIsNone(self.observer.state)
        self.assertIsNone(self.observer.socket)

    def test_rejects_malformed_and_wrong_typed_state(self):
        self.writer.sendall(
            b'omarchy-zones-pointer>>not JSON\n'
            b'omarchy-zones-pointer>>[]\n'
            b'omarchy-zones-pointer>>{"left":1,"right":false,"sequence":1}\n'
        )
        self.assertFalse(self.observer.read()['left'])

    def test_disconnect_disables_snapping(self):
        self.writer.close()
        self.assertIsNone(self.observer.read())

    def test_unloads_stale_observer_before_loading_new_binary(self):
        with tempfile.TemporaryDirectory(prefix='obs-', dir='/tmp') as tmp:
            runtime = Path(tmp)
            sock_dir = runtime / 'hypr' / 'sig'
            sock_dir.mkdir(parents=True)
            sock_path = sock_dir / '.socket2.sock'
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(sock_path))
            server.listen(2)
            self.addCleanup(server.close)

            lib = runtime / 'native' / 'newkey' / 'observer.so'
            lib.parent.mkdir(parents=True)
            lib.write_bytes(b'new-binary')
            old_lib = runtime / 'native' / 'oldkey' / 'observer.so'
            old_lib.parent.mkdir(parents=True)
            old_lib.write_bytes(b'old-binary')

            calls = []

            def fake_ctl(*args):
                calls.append(args)
                if args == ('plugin', 'list', '-j'):
                    return json.dumps([{'name': 'omarchy-zones-observer', 'path': str(old_lib)}])
                if args == ('plugin', 'unload', str(old_lib)):
                    return 'ok'
                if args == ('plugin', 'load', str(lib)):
                    return 'ok'
                if args == ('plugin', 'unload', str(lib)):
                    return 'ok'
                return 'err'

            with patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(runtime), 'HYPRLAND_INSTANCE_SIGNATURE': 'sig'}), \
                 patch.object(hypr, '_ctl', side_effect=fake_ctl):
                obs = PointerObserver(lib)
                self.assertTrue(obs.owned)
                self.assertIsNotNone(obs.state)
                obs.close()
                self.assertFalse(obs.owned)

            self.assertEqual(calls, [
                ('plugin', 'list', '-j'),
                ('plugin', 'unload', str(old_lib)),
                ('plugin', 'load', str(lib)),
                ('plugin', 'unload', str(lib)),
            ])

    def test_bounded_exponential_backoff_reconnect(self):
        with tempfile.TemporaryDirectory(prefix='obs-rec-', dir='/tmp') as tmp:
            runtime = Path(tmp)
            sock_dir = runtime / 'hypr' / 'sig'
            sock_dir.mkdir(parents=True)
            sock_path = sock_dir / '.socket2.sock'

            lib = runtime / 'observer.so'
            lib.write_bytes(b'binary')

            def fake_ctl(*args):
                if args == ('plugin', 'list', '-j'):
                    return json.dumps([{'name': 'omarchy-zones-observer'}])
                return 'ok'

            with patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(runtime), 'HYPRLAND_INSTANCE_SIGNATURE': 'sig'}), \
                 patch.object(hypr, '_ctl', side_effect=fake_ctl):
                obs = PointerObserver(lib)
                self.assertIsNone(obs.state)
                # Before backoff expires -> False
                self.assertFalse(obs.maybe_reconnect(now=0.0))
                # Failure doubles backoff
                first_backoff = obs._backoff
                self.assertFalse(obs.maybe_reconnect(now=obs._next_reconnect + 1.0))
                self.assertEqual(obs._backoff, first_backoff * 2)

                # Bring socket up -> reconnect succeeds and resets backoff
                server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                server.bind(str(sock_path))
                server.listen(2)
                self.addCleanup(server.close)
                self.assertTrue(obs.maybe_reconnect(now=obs._next_reconnect + 1.0))
                self.assertIsNotNone(obs.state)
                self.assertIsNone(obs.error)
                self.assertEqual(obs._backoff, 0.25)
                obs.close()

    def test_rejects_symlinked_or_digest_mismatched_observer_before_loading(self):
        with tempfile.TemporaryDirectory(prefix='obs-sec-', dir='/tmp') as tmp:
            runtime = Path(tmp)
            sock_dir = runtime / 'hypr' / 'sig'
            sock_dir.mkdir(parents=True)
            sock_path = sock_dir / '.socket2.sock'
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(sock_path))
            server.listen(2)
            self.addCleanup(server.close)

            real_lib = runtime / 'real.so'
            real_lib.write_bytes(b'real-binary')
            link_lib = runtime / 'link.so'
            link_lib.symlink_to(real_lib)

            with patch.dict(os.environ, {'XDG_RUNTIME_DIR': str(runtime), 'HYPRLAND_INSTANCE_SIGNATURE': 'sig'}), \
                 patch.object(hypr, '_ctl') as ctl:
                obs_link = PointerObserver(link_lib)
                self.assertIsNone(obs_link.state)
                self.assertIn('symlinked', obs_link.error)
                ctl.assert_not_called()

                obs_bad_hash = PointerObserver(real_lib, expected_sha256='0' * 64)
                self.assertIsNone(obs_bad_hash.state)
                self.assertIn('SHA-256', obs_bad_hash.error)
                ctl.assert_not_called()

                os.chmod(real_lib, 0o666)
                obs_bad_mode = PointerObserver(real_lib)
                self.assertIsNone(obs_bad_mode.state)
                self.assertIn('permissions', obs_bad_mode.error)
                ctl.assert_not_called()


if __name__ == '__main__':
    unittest.main()
