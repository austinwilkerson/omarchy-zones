#!/usr/bin/env python3
"""Floating-mode zone snapping with decorated-frame bounds and release tracking."""
import argparse
import json
import os
from pathlib import Path
import signal
import sys
import time
from zones.layout import load_config, pick_zone, layout_for_monitor
from zones.drag import PointerGesture
from zones import hypr
from zones.observer import PointerObserver

LAYOUT_EVENTS = frozenset({
    'monitoradded',
    'monitoraddedv2',
    'monitorremoved',
    'monitorremovedv2',
    'configreloaded',
    'workspace',
    'workspacev2',
    'focusedmon',
    'focusedmonv2',
})

CHROME_EVENTS = frozenset({
    'openwindow',
    'changefloatingmode',
    'monitoradded',
    'monitoraddedv2',
    'monitorremoved',
    'monitorremovedv2',
    'configreloaded',
})


def emit(obj):
    print(json.dumps(obj), flush=True)


def resolve_work_area(mon, gap_px, layers_data, shell_cfg, dock_depth, workspace):
    """Usable zone-snapping area: includes user gap and conservative dock margin."""
    dock = shell_cfg.get('dock', {})
    dock_active = (
        hypr.workspace_mode(workspace) == 'floating'
        and dock.get('visibility') != 'off'
    )
    return hypr.work_area(
        mon,
        gap_px=gap_px,
        layers_data=layers_data,
        dock_position=dock.get('position', 'bottom'),
        dock_depth=dock_depth,
        dock_active=dock_active,
    )


def resolve_chrome_area(mon, layers_data, shell_cfg, dock_depth, workspace):
    """Clearance area for visible/exclusive chrome only (gap_px=0, no auto-hidden dock)."""
    dock = shell_cfg.get('dock', {})
    dock_active = (
        hypr.workspace_mode(workspace) == 'floating'
        and dock.get('visibility') == 'always'
    )
    return hypr.chrome_work_area(
        mon,
        layers_data=layers_data,
        dock_position=dock.get('position', 'bottom'),
        dock_depth=dock_depth,
        dock_active=dock_active,
    )


def frame_eligible(client, workspace):
    return (
        hypr.workspace_mode(workspace) == 'floating'
        and client.get('floating')
        and client.get('mapped', True)
        and not client.get('hidden')
        and not client.get('fullscreen')
        and client.get('workspace', {}).get('id', -1) >= 1
    )


def spans_multiple_monitors(outer, monitors):
    hits = 0
    ox, oy, ow, oh = outer['x'], outer['y'], outer['w'], outer['h']
    for mon in monitors:
        box = hypr.logical_monitor(mon)
        if (ox < box['x'] + box['width'] and ox + ow > box['x']
                and oy < box['y'] + box['height'] and oy + oh > box['y']):
            hits += 1
            if hits > 1:
                return True
    return False


def fit_client(client, area, metrics, monitors=None):
    insets = hypr.decoration_insets(client, metrics)
    outer = hypr.outer_rect(client, insets)
    if monitors and spans_multiple_monitors(outer, monitors):
        return None
    # Don't retrieve intentionally parked/off-output windows as a side effect.
    if (outer['x'] + outer['w'] <= area['x'] or outer['x'] >= area['x'] + area['width']
            or outer['y'] + outer['h'] <= area['y'] or outer['y'] >= area['y'] + area['height']):
        return None
    fitted = hypr.clamp_rect(outer, area)
    if fitted == outer or area['width'] <= insets[0] + insets[2] or area['height'] <= insets[1] + insets[3]:
        return None
    return hypr.content_rect(fitted, insets)


def apply_rect(address, rect):
    return hypr.move_resize(address, rect['x'], rect['y'], rect['w'], rect['h'])


def _config_mtime(args):
    cfg_stat = Path(args.config).stat().st_mtime_ns
    settings_stat = (
        Path(args.settings).stat().st_mtime_ns
        if args.settings and Path(args.settings).exists()
        else 0
    )
    return (cfg_stat, settings_stat)


def _chrome_signature(monitors, layer_data, shell_cfg):
    dock = shell_cfg.get('dock', {})
    return (
        dock.get('position', 'bottom'),
        dock.get('visibility'),
        tuple(
            (mon.get('name', ''), tuple(hypr.bar_insets_for_monitor(mon, layer_data)))
            for mon in monitors
        ),
    )


def run_loop(args, initial_cfg, observer, max_iterations=None):
    if not os.environ.get('HYPRLAND_INSTANCE_SIGNATURE'):
        raise SystemExit('Run inside Hyprland, or use --dry-run.')
    cfg = initial_cfg
    gesture = PointerGesture()
    preview = None
    geometry_at = 0.0
    geometry_dirty = True
    chrome_check_needed = False
    last_chrome_sig = None
    last_adjusted = {}
    monitors = []
    workspaces = {}
    layer_data = {}
    shell_cfg = {}
    metrics = {}
    warning_shown = False
    try:
        cfg_mtime = _config_mtime(args)
    except OSError:
        cfg_mtime = (0, 0)
    held = False
    emit({'event': 'ready', 'snap': not args.no_snap, 'mode': 'floating-only'})

    def refresh_geometry(now):
        nonlocal monitors, workspaces, layer_data, shell_cfg, metrics
        nonlocal geometry_at, geometry_dirty, last_chrome_sig, chrome_check_needed
        monitors, workspaces, layer_data, metrics = hypr.geometry_snapshot()
        shell_cfg = hypr.shell_config()
        geometry_at = now
        geometry_dirty = False
        sig = _chrome_signature(monitors, layer_data, shell_cfg)
        if last_chrome_sig is not None and sig != last_chrome_sig:
            chrome_check_needed = True
        last_chrome_sig = sig

    iterations = 0
    while max_iterations is None or iterations < max_iterations:
        iterations += 1
        try:
            now = time.monotonic()
            if observer.state is None:
                if hasattr(observer, 'maybe_reconnect'):
                    observer.maybe_reconnect(now)
                if observer.state is None:
                    if not warning_shown:
                        emit({'event': 'warning',
                              'message': 'Pointer observer unavailable; snapping disabled. ' + str(observer.error)})
                        warning_shown = True
                    gesture.update(None, {})
                    held = False
                    if preview:
                        emit({'event': 'preview-clear'})
                        preview = None
                    if hasattr(observer, 'wait'):
                        observer.wait(0.5)
                    else:
                        time.sleep(0.5)
                    continue

            if warning_shown:
                warning_shown = False

            wait_timeout = 0.04 if held else 5.0
            if hasattr(observer, 'wait'):
                observer.wait(wait_timeout)
            else:
                time.sleep(wait_timeout)

            now = time.monotonic()
            if hasattr(observer, 'read_events'):
                pointer_events, hypr_events = observer.read_events()
            else:
                ptr_state = observer.read()
                pointer_events = [ptr_state] if ptr_state is not None else []
                hypr_events = []

            if observer.state is None:
                gesture.update(None, {})
                held = False
                if preview:
                    emit({'event': 'preview-clear'})
                    preview = None
                if not warning_shown:
                    emit({'event': 'warning',
                          'message': 'Pointer observer unavailable; snapping disabled. ' + str(observer.error)})
                    warning_shown = True
                continue

            try:
                mtime = _config_mtime(args)
                if mtime != cfg_mtime:
                    cfg = load_config(args.config, args.settings)
                    cfg_mtime = mtime
            except (OSError, ValueError, KeyError) as error:
                emit({'event': 'warning', 'message': 'Keeping previous config: ' + str(error)})

            if hypr_events:
                if any(ev in LAYOUT_EVENTS for ev in hypr_events):
                    geometry_dirty = True
                if any(ev in CHROME_EVENTS for ev in hypr_events):
                    chrome_check_needed = True

            # Idle fast path: no active drag, no pointer transitions, no chrome check.
            if not held and not pointer_events and not chrome_check_needed:
                if geometry_dirty:
                    refresh_geometry(now)
                if not chrome_check_needed:
                    continue

            if geometry_dirty or not monitors or (held and now - geometry_at >= 0.5):
                refresh_geometry(now)

            transitions = list(pointer_events)
            if not transitions and held:
                transitions = [observer.state]

            if transitions:
                active, cursor = hypr.drag_snapshot()
                gap = cfg['gap_px'] if args.gap is None else args.gap
                edge = cfg.get('edge_px', 24) if args.edge is None else args.edge
                for ptr in transitions:
                    gest = gesture.update(ptr, active)
                    held = gest['held']
                    released = gest['released']
                    if released and gest['snap']:
                        # A bar may have moved since the last snapshot.
                        refresh_geometry(now)
                    addr = active.get('address')
                    ws = workspaces.get(active.get('workspace', {}).get('id'), {})
                    eligible = bool(addr and frame_eligible(active, ws))
                    candidate = None
                    if (eligible and ptr and not gest['cancelled'] and gest['moving']
                            and not gest['resized'] and gest['address'] == addr
                            and (held or gest['snap'])):
                        mon = hypr.monitor_at(monitors, cursor['x'], cursor['y'])
                        if mon:
                            target_ws = workspaces.get(mon.get('activeWorkspace', {}).get('id'), ws)
                            area = resolve_work_area(mon, gap, layer_data, shell_cfg, args.dock_depth, target_ws)
                            if hypr.workspace_mode(target_ws) == 'floating' and area['width'] > 0 and area['height'] > 0:
                                lid, layout = layout_for_monitor(
                                    cfg, mon['name'], override=args.layout, workspace_id=target_ws.get('id'))
                                zone, rect = pick_zone(cursor['x'], cursor['y'], area, layout, gap, edge)
                                candidate = (lid, zone, rect, mon)
                                key = (addr, lid, zone['id'], tuple(rect.values()))
                                if key != preview and not released:
                                    emit({'event': 'preview', 'zone': zone['id'], 'layout': lid,
                                          'monitor': mon['name'], 'rect': rect, 'address': addr})
                                    preview = key
                    if released:
                        if candidate and gest['snap']:
                            lid, zone, outer, mon = candidate
                            rect = hypr.content_rect(outer, hypr.decoration_insets(active, metrics))
                            if not args.no_snap:
                                apply_rect(addr, rect)
                            emit({'event': 'snap-candidate', 'zone': zone['id'], 'rect': outer,
                                  'contentRect': rect, 'address': addr, 'applied': not args.no_snap})
                    if preview and (released or not held or not eligible or gest['resized']
                                    or gest['cancelled'] or gest['address'] != addr):
                        emit({'event': 'preview-clear'})
                        preview = None

            if not held and chrome_check_needed:
                chrome_check_needed = False
                if not args.no_snap:
                    all_clients = hypr.clients()
                    by_monitor = {m['id']: m for m in monitors}
                    active_workspaces = {m.get('activeWorkspace', {}).get('id') for m in monitors}
                    alive = {c['address'] for c in all_clients}
                    for stale in set(last_adjusted) - alive:
                        last_adjusted.pop(stale, None)
                    for client in all_clients:
                        address = client['address']
                        workspace = workspaces.get(client.get('workspace', {}).get('id'), {})
                        if not frame_eligible(client, workspace) or workspace.get('id') not in active_workspaces:
                            continue
                        mon = by_monitor.get(client.get('monitor'))
                        if not mon:
                            continue
                        area = resolve_chrome_area(mon, layer_data, shell_cfg, args.dock_depth, workspace)
                        rect = fit_client(client, area, metrics, monitors=monitors)
                        if rect:
                            key = tuple(rect.values())
                            previous = last_adjusted.get(address)
                            if previous and previous[0] == key and now - previous[1] < 2:
                                continue
                            apply_rect(address, rect)
                            last_adjusted[address] = (key, now)
        except Exception as error:
            # A stale client or transient compositor reply must not kill the service.
            emit({'event': 'warning', 'message': str(error)})
            if preview:
                emit({'event': 'preview-clear'})
                preview = None
            time.sleep(0.3)


def live(args, cfg):
    observer = PointerObserver(args.observer, expected_sha256=args.observer_sha256)
    try:
        run_loop(args, cfg, observer)
    finally:
        observer.close()


def dry_run(args, cfg):
    width, height = map(int, args.monitor.lower().split('x'))
    px, py = map(int, args.pointer.split(','))
    gap = cfg['gap_px'] if args.gap is None else args.gap
    edge = cfg.get('edge_px', 24) if args.edge is None else args.edge
    area = hypr.work_area(
        dict(name=args.monitor_name or '', x=0, y=0, width=width, height=height, scale=1, reserved=[0, 0, 0, 0]),
        gap_px=gap,
        layers_data={},
    )
    lid, layout = layout_for_monitor(cfg, args.monitor_name, override=args.layout, workspace_id=args.workspace)
    zone, rect = pick_zone(px, py, area, layout, gap, edge)
    print(json.dumps({'layout': lid, 'zone': zone['id'], 'rect': rect, 'work_area': area}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=str(Path(__file__).with_name('layouts.json')))
    parser.add_argument('--settings', help='Separate padding and preview preferences file')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--observer', help='Locally compiled read-only Hyprland observer library')
    parser.add_argument('--observer-sha256', help='Expected SHA-256 hex digest of the observer library')
    parser.add_argument('--snap', action='store_true', help='Compatibility: snapping is enabled by default')
    parser.add_argument('--no-snap', action='store_true')
    parser.add_argument('--dock-depth', type=int, default=51, help='Actual dock body depth from the shell theme')
    parser.add_argument('--layout')
    parser.add_argument('--monitor-name')
    parser.add_argument('--workspace', type=int)
    parser.add_argument('--pointer', default='2560,720')
    parser.add_argument('--monitor', default='5120x1440')
    parser.add_argument('--gap', type=int)
    parser.add_argument('--edge', type=int)
    args = parser.parse_args()
    cfg = load_config(args.config, args.settings)
    if args.gap is not None and args.gap < 0:
        parser.error('--gap must be nonnegative')
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    dry_run(args, cfg) if args.dry_run else live(args, cfg)


if __name__ == '__main__':
    main()
