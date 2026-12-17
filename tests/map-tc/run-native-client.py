#!/usr/bin/env python3
"""Capture the real .tc Map on Linux SDL2/X11; never renders a preview itself."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time


def until(description, predicate, timeout=12):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise RuntimeError('timeout: ' + description)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=Path, default=Path('build'))
    parser.add_argument('--wm', type=Path, required=True)
    parser.add_argument('--target-service', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    build, output = args.build.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    processes, handles = [], []
    peer = None
    env = dict(os.environ)
    # Use an existing X11 display (real desktop or Xvfb); do not change it.
    if not env.get('DISPLAY'):
        raise RuntimeError('DISPLAY is required; run on Linux X11 or under Xvfb/Openbox')

    def run(name, argv, cwd=root):
        log = (output / (name + '.log')).open('w')
        handles.append(log)
        process = subprocess.Popen([str(a) for a in argv], cwd=cwd, env=env,
                                   stdout=log, stderr=subprocess.STDOUT)
        processes.append(process)
        return process

    def logged(name, message):
        return message in (output / (name + '.log')).read_text()

    def window_id():
        result = subprocess.run(['xdotool', 'search', '--onlyvisible', '--name',
                                 '^Tactical Map \\(.tc\\)$'], env=env, text=True, capture_output=True)
        return result.stdout.splitlines()[0] if result.returncode == 0 else None

    def capture(name, xid):
        subprocess.run(['import', '-window', xid, str(output / name)], env=env, check=True)

    try:
        with tempfile.TemporaryDirectory(prefix='map143-', dir='/tmp') as tmp:
            directory = Path(tmp)
            tacc = root / 'compiler/build/install/tacc/bin/tacc'
            for app, source in [('map', 'app/map/tc/map.tc'), ('analyzer', 'app/analyzer/tc/observation.tc')]:
                subprocess.run([str(tacc), str(root / source), str(directory / (app + '.bc'))], check=True)
            with socket.socket() as reservation:
                reservation.bind(('127.0.0.1', 0))
                port = reservation.getsockname()[1]
            broker = run('broker', [build / 'tests/broker/tac-broker', port])
            until('Broker', lambda: logged('broker', 'Broker listening'))
            peer = socket.create_connection(('127.0.0.1', port), timeout=5)
            peer.settimeout(8)
            stream = peer.makefile('rb')
            peer.sendall(b'SUB targets.updated\nSUB observations\nSUB capture.ready\nPUB capture.ready {}\n')
            assert stream.readline().startswith(b'MSG capture.ready ')
            command, events, ipc = directory / 'wm.sock', Path('/tmp/tacos-wm-events.sock'), directory / 'ipc.sock'
            # The current native WM CLI uses its documented fixed event path.
            if events.exists():
                raise RuntimeError('stop the existing WM before this isolated native check')
            wm = run('wm', [args.wm.resolve(), '-socket', command, '-backend', 'sdl'])
            until('WM sockets', lambda: command.exists() and events.exists())
            config = {'ipcSocket': str(ipc), 'wmSocket': str(command), 'wmEventSocket': str(events),
                      'app': {'image': str(root / 'app/map/assets/test-map.png'),
                              'uiDirectory': str(root / 'app/map/assets/map-ui'), 'teamColor': 'red',
                              'brokerHost': '127.0.0.1', 'brokerPort': port}}
            config_file = directory / 'map.json'
            config_file.write_text(json.dumps(config))
            vm = run('map', [build / 'vm/tacvm', directory / 'map.bc', '--config', config_file])
            until('Map ready', lambda: logged('map', 'map-ready'))
            xid = until('native SDL window', window_id)
            analyzer_config = {'ipcSocket': str(ipc), 'position': {'latitude': 59.95, 'longitude': 30.311},
                               'heading': 0, 'app': {'observerId': 'native-observer', 'cycles': 2}}
            analyzer_file = directory / 'analyzer.json'
            analyzer_file.write_text(json.dumps(analyzer_config))
            # The deterministic vision helper confirms one red player per frame; nothing is uploaded.
            helper = directory / 'vision-helper'
            helper.write_text((root / 'tests/vision/fake_helper.py').read_text())
            helper.chmod(0o700)
            saved = dict(env)
            env.pop('OPENROUTER_API_KEY', None)
            env.update(TACOS_VISION_HELPER=str(helper),
                       TACOS_VISION_IMAGE=str(directory / 'frame.png'), TACOS_VISION_ALLOW_UPLOAD='1',
                       TACOS_TEST_VISION_STARTED=str(directory / 'vision.pid'),
                       TACOS_TEST_VISION_MODE='present', TACOS_TEST_VISION_COLOR='red')
            analyzer = run('analyzer', [build / 'vm/tacvm', directory / 'analyzer.bc', '--config', analyzer_file])
            env.clear()
            env.update(saved)
            assert analyzer.wait(timeout=10) == 0
            # Two actual .tc processes; no Target Service is running yet.
            for _ in range(2):
                line = stream.readline()
                assert line.startswith(b'MSG observations '), line
                assert len(json.loads(line.split(b' ', 2)[2])) == 6
            time.sleep(0.3)
            capture('local.png', xid)

            db_socket = directory / 'db.sock'
            db = run('dbms', [build / 'server/dbms/tacdb-server', '-socket', db_socket,
                              '-data', directory / 'database.json'])
            until('DBMS', lambda: db_socket.exists())
            target = run('target-service', [args.target_service.resolve(), '-broker',
                                            '127.0.0.1:' + str(port), '-dbms', db_socket])
            until('Target Service subscription', lambda: logged('target-service', 'subscribed to observations'))
            # Controlled six-field evidence goes through the real Target Service
            # and DBMS. No precomputed Target is injected in this native check.
            # The places are far apart, so Target Service assigns three targets.
            fixtures = [('red', 59.9505, 30.3095, 0.9), ('blue', 59.9495, 30.3125, 0.2),
                        ('unknown', 59.95, 30.311, 0.55)]
            stamp = int(time.time() * 1000)
            for team, latitude, longitude, confidence in fixtures:
                observation = dict(observerId='native-observer', team=team, latitude=latitude,
                                   longitude=longitude, confidence=confidence, timestamp=stamp)
                peer.sendall(('PUB observations ' + json.dumps(observation) + '\n').encode())
            accepted = {}
            while len(accepted) < 3:
                line = stream.readline()
                if line.startswith(b'MSG targets.updated '):
                    value = json.loads(line.split(b' ', 2)[2])
                    if value['targetId'].startswith('native-observer:'):
                        accepted[value['targetId']] = value
            for target_id in accepted:
                until('Map presented Target ' + target_id,
                      lambda: logged('map', 'map-target-presented ' + target_id))
            time.sleep(0.2)
            capture('network.png', xid)
            assert window_id() == xid, 'window was recreated'
            broker.terminate()
            broker.wait(timeout=5)
            until('STALE', lambda: logged('map', 'map-broker-offline'))
            time.sleep(1.2)
            capture('stale.png', xid)
            assert window_id() == xid
            subprocess.run(['xdotool', 'windowactivate', '--sync', xid], env=env, check=True)
            subprocess.run(['xdotool', 'key', '--clearmodifiers', 'alt+F4'], env=env, check=True)
            assert vm.wait(timeout=5) == 0
            assert logged('map', 'map-closed') and not ipc.exists()
            assert wm.poll() is None
            wm.terminate()
            assert wm.wait(timeout=5) == 0
            assert not command.exists() and not events.exists()
            result = {'backend': 'real SDL2/X11 WM', 'analyzerExit': analyzer.returncode,
                      'mapExit': vm.returncode, 'sameWindow': True, 'nativeClose': True,
                      'wmSurvivedMap': True, 'socketsRemoved': True, 'targets': accepted,
                      'screenshots': ['local.png', 'network.png', 'stale.png']}
            (output / 'native-result.json').write_text(json.dumps(result, indent=2) + '\n')
            print(json.dumps(result, indent=2))
    finally:
        if peer:
            peer.close()
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        for handle in handles:
            handle.close()


if __name__ == '__main__':
    main()
