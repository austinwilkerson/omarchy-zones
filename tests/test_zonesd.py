"""Unit tests for zonesd.py chrome clearance, multi-monitor skipping, and event-driven loop."""
import argparse
import os
import tempfile
import unittest
from unittest.mock import patch

import zonesd
from zones import hypr
from zones.layout import load_config


class FakeObserver:
    def __init__(self, script):
        # script: list of (pointer_events, hypr_events) tuples per loop iteration
        self.script = list(script)
        self.state = {'left': False, 'right': False, 'sequence': 0}
        self.error = None
        self.wait_timeouts = []

    def wait(self, timeout):
        self.wait_timeouts.append(timeout)
        return bool(self.script)

    def read_events(self):
        if not self.script:
            return [], []
        ptr_events, hypr_events = self.script.pop(0)
        if ptr_events:
            self.state = ptr_events[-1]
        return ptr_events, hypr_events

    def maybe_reconnect(self, now=None):
        return self.state is not None


class ZonesdTests(unittest.TestCase):
    def setUp(self):
        self.mon1 = dict(id=0, name='DP-1', x=0, y=0, width=1600, height=900,
                         scale=1, reserved=[0, 30, 0, 0], activeWorkspace={'id': 1})
        self.mon2 = dict(id=1, name='DP-2', x=1600, y=0, width=1600, height=900,
                         scale=1, reserved=[0, 30, 0, 0], activeWorkspace={'id': 2})
        self.ws1 = dict(id=1, tiledLayout='floating')
        self.layers = {
            'DP-1': {
                'levels': {
                    '2': [
                        {'namespace': 'omarchy-bar', 'x': 0, 'y': 0, 'w': 1600, 'h': 30},
                        {'namespace': 'omarchy-dock', 'x': 0, 'y': 760, 'w': 1600, 'h': 140},
                    ]
                }
            }
        }
        self.metrics = dict(border=2, titlebar=30, enabled=True, tag='')

    def test_chrome_area_vs_snap_work_area(self):
        # Auto-hidden dock ('first-app' or omitted): snap area reserves gap + dock;
        # chrome clearance area reserves ONLY the bar (gap=0, no auto-hidden dock).
        for shell_cfg in ({}, {'dock': {'position': 'bottom', 'visibility': 'first-app'}},
                          {'dock': {'position': 'bottom', 'visibility': 'hidden'}}):
            with self.subTest(shell_cfg=shell_cfg):
                snap_area = zonesd.resolve_work_area(self.mon1, 8, self.layers, shell_cfg, 51, self.ws1)
                chrome_area = zonesd.resolve_chrome_area(self.mon1, self.layers, shell_cfg, 51, self.ws1)
                self.assertEqual(snap_area, dict(x=8, y=38, width=1584, height=803))
                self.assertEqual(chrome_area, dict(x=0, y=30, width=1600, height=870))

        # Always-visible dock: chrome clearance ALSO clears the always-visible dock (still gap=0).
        always_cfg = {'dock': {'position': 'bottom', 'visibility': 'always'}}
        chrome_always = zonesd.resolve_chrome_area(self.mon1, self.layers, always_cfg, 51, self.ws1)
        self.assertEqual(chrome_always, dict(x=0, y=30, width=1600, height=819))

    def test_fit_client_skips_multi_monitor_windows_and_respects_chrome_only(self):
        chrome_area = zonesd.resolve_chrome_area(self.mon1, self.layers, {}, 51, self.ws1)
        # Window placed manually at x=2 (inside gap_px=8) and near bottom (inside auto-hidden dock):
        # must NOT be moved by chrome clearance!
        manual_client = dict(address='0x1', at=[4, 62], size=[500, 830], floating=True, workspace={'id': 1})
        self.assertIsNone(zonesd.fit_client(manual_client, chrome_area, self.metrics, monitors=[self.mon1, self.mon2]))

        # Window intruding under the top bar (outer y = 10 < 30): MUST be pushed below bar.
        under_bar = dict(address='0x2', at=[100, 42], size=[500, 300], floating=True, workspace={'id': 1})
        fitted = zonesd.fit_client(under_bar, chrome_area, self.metrics, monitors=[self.mon1, self.mon2])
        self.assertIsNotNone(fitted)
        self.assertEqual(fitted['y'], 30 + 32)  # bar(30) + border(2) + titlebar(30)

        # Window intentionally spanning DP-1 and DP-2: MUST be skipped!
        spanning = dict(address='0x3', at=[1400, 20], size=[500, 300], floating=True, workspace={'id': 1})
        self.assertIsNone(zonesd.fit_client(spanning, chrome_area, self.metrics, monitors=[self.mon1, self.mon2]))

    def test_event_driven_loop_zero_idle_ipc_and_event_triggered_chrome_check(self):
        cfg = load_config()
        args = argparse.Namespace(
            config=os.path.join(os.path.dirname(zonesd.__file__), 'layouts.json'),
            settings=None,
            no_snap=False,
            dock_depth=51,
            layout=None,
            gap=None,
            edge=None,
        )
        # 3 idle iterations followed by an openwindow event
        observer = FakeObserver([
            ([], []),
            ([], []),
            ([], []),
            ([], ['openwindow']),
        ])
        under_bar = dict(
            address='0x10', monitor=0, at=[100, 40], size=[500, 300],
            floating=True, mapped=True, hidden=False, fullscreen=0, workspace={'id': 1},
        )
        with patch.dict(os.environ, {'HYPRLAND_INSTANCE_SIGNATURE': 'test-sig'}), \
             patch.object(hypr, 'geometry_snapshot', return_value=([self.mon1], {1: self.ws1}, self.layers, self.metrics)) as snap, \
             patch.object(hypr, 'shell_config', return_value={}), \
             patch.object(hypr, 'drag_snapshot', side_effect=AssertionError('drag_snapshot must not run while idle')), \
             patch.object(hypr, 'clients', return_value=[under_bar]) as clients_mock, \
             patch.object(zonesd, 'apply_rect') as apply_mock, \
             patch.object(zonesd, 'emit'):
            zonesd.run_loop(args, cfg, observer, max_iterations=4)

        # Geometry snapshot runs ONLY once on initial dirty load; idle ticks do 0 IPC!
        self.assertEqual(snap.call_count, 1)
        # clients() and apply_rect() ran ONLY once when 'openwindow' arrived!
        self.assertEqual(clients_mock.call_count, 1)
        self.assertEqual(apply_mock.call_count, 1)
        # All idle waits used the long 5.0s select timeout.
        self.assertEqual(observer.wait_timeouts, [5.0, 5.0, 5.0, 5.0])

    def test_quick_press_move_release_transitions_all_processed_in_order(self):
        cfg = load_config()
        args = argparse.Namespace(
            config=os.path.join(os.path.dirname(zonesd.__file__), 'layouts.json'),
            settings=None,
            no_snap=False,
            dock_depth=51,
            layout='halves',
            gap=4,
            edge=24,
        )
        # Press in tick 1, move + release in tick 2 (two pointer events in one batch)
        observer = FakeObserver([
            ([{'left': True, 'right': False, 'sequence': 1}], []),
            ([{'left': True, 'right': False, 'sequence': 2}, {'left': False, 'right': False, 'sequence': 3}], []),
        ])
        snapshots = [
            (dict(address='0x20', monitor=0, at=[100, 100], size=[400, 300], floating=True, mapped=True, hidden=False, fullscreen=0, workspace={'id': 1}), {'x': 200, 'y': 200}),
            (dict(address='0x20', monitor=0, at=[300, 200], size=[400, 300], floating=True, mapped=True, hidden=False, fullscreen=0, workspace={'id': 1}), {'x': 300, 'y': 200}),
        ]
        emitted = []
        with patch.dict(os.environ, {'HYPRLAND_INSTANCE_SIGNATURE': 'test-sig'}), \
             patch.object(hypr, 'geometry_snapshot', return_value=([self.mon1], {1: self.ws1}, self.layers, self.metrics)), \
             patch.object(hypr, 'shell_config', return_value={}), \
             patch.object(hypr, 'drag_snapshot', side_effect=snapshots), \
             patch.object(zonesd, 'apply_rect') as apply_mock, \
             patch.object(zonesd, 'emit', side_effect=emitted.append):
            zonesd.run_loop(args, cfg, observer, max_iterations=2)

        self.assertEqual(apply_mock.call_count, 1)
        snaps = [e for e in emitted if e.get('event') == 'snap-candidate']
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]['zone'], 'left')
        self.assertTrue(snaps[0]['applied'])


if __name__ == '__main__':
    unittest.main()
