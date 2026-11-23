"""End-to-end bridge log test using synthetic text and a silent fake worker."""
import queue
import subprocess
import sys
import threading
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / 'experiments' / '05-game-bridge'
FAKE = ROOT / 'tests' / 'fixtures' / 'fake_audio_worker.py'


class BridgeTest(unittest.TestCase):
    def test_new_complete_markers_only_and_stop_on_truncate(self):
        directory = ROOT / 'logs' / ('bridge_test_' + uuid.uuid4().hex)
        directory.mkdir(parents=True)
        log = directory / 'game.log'
        log.write_bytes(b'old [LJBRIDGE_TEST] PLAY_CZECH\n')
        code = ('import sys; sys.path.insert(0,sys.argv[1]); '
                'from log_bridge import run; from pathlib import Path; '
                'run(Path(sys.argv[2]),Path(sys.argv[3]),0.02)')
        proc = subprocess.Popen([sys.executable, '-X', 'utf8', '-c', code, str(EXPERIMENT), str(log), str(FAKE)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf8')
        output = queue.Queue()
        thread = threading.Thread(target=lambda: [output.put(line.strip()) for line in proc.stdout], daemon=True)
        thread.start()
        try:
            preloads = [output.get(timeout=10), output.get(timeout=10)]
            self.assertTrue(any(line.startswith('BRIDGE_PRELOAD language=czech ') for line in preloads))
            self.assertTrue(any(line.startswith('BRIDGE_PRELOAD language=english ') for line in preloads))
            self.assertTrue(output.get(timeout=10).startswith('BRIDGE_READY'))
            with self.assertRaises(queue.Empty):
                output.get(timeout=.2)  # Existing marker is not replayed.
            with log.open('ab') as f:
                f.write(b'new [LJBRIDGE_TEST] PLAY_'); f.flush()
                with self.assertRaises(queue.Empty):
                    output.get(timeout=.2)  # Incomplete lines cannot trigger.
                f.write(b'CZECH\n')
                f.write(b'[LJBRIDGE_TEST] FLUSH\n'); f.flush()
            bridge_line = output.get(timeout=10)
            self.assertRegex(bridge_line, r'^BRIDGE_PLAY id=1 seq=1 requested=czech loaded=czech '
                             r'archive=czech-part0\.pak key=synthetic_test_line state=playing '
                             r'load_play_ms=\d+\.\d+$')
            with log.open('ab') as f:
                f.write(b'[2026-11-22 02:05:00.000] [INFO] :: [LJBRIDGE_PLAY] seq=4 lang=english\n')
                f.write(b'[2026-11-22 02:05:00.001] [INFO] :: [LJBRIDGE_STOP]\n')
                f.flush()
            bridge_line2 = output.get(timeout=10)
            self.assertRegex(bridge_line2, r'^BRIDGE_PLAY id=2 seq=4 requested=english loaded=english ')
            stop_line = output.get(timeout=10)
            self.assertTrue(stop_line.startswith('BRIDGE_STOP state='))
            log.write_bytes(b'')
            self.assertNotEqual(proc.wait(timeout=10), 0)
            self.assertIn('truncated', proc.stderr.read())
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
            thread.join(timeout=2)
            proc.stdout.close()
            proc.stderr.close()


if __name__ == '__main__':
    unittest.main()
