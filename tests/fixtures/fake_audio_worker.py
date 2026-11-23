"""Synthetic JSONL worker for the bridge integration test; produces no audio."""
import json
import sys

for line in sys.stdin:
    request = json.loads(line)
    cmd = request.get('command')
    if cmd == 'quit':
        print(json.dumps({'ok': True, 'state': 'closed'}), flush=True)
        break
    if cmd == 'preload':
        language = request['language']
        archive = 'czech-part0.pak' if language == 'czech' else 'english-part0.pak'
        print(json.dumps({'ok': True, 'state': 'ready', 'preloaded': True, 'cached': False, 'recording': {
            'language': language, 'archive': archive, 'text_key': 'synthetic_test_line'
        }}), flush=True)
    elif cmd == 'load':
        language = request['language']
        archive = 'czech-part0.pak' if language == 'czech' else 'english-part0.pak'
        print(json.dumps({'ok': True, 'state': 'ready', 'recording': {
            'language': language, 'archive': archive, 'text_key': 'synthetic_test_line'
        }}), flush=True)
    elif cmd == 'play':
        print(json.dumps({'ok': True, 'state': 'playing'}), flush=True)
    elif cmd == 'seek_ratio':
        print(json.dumps({'ok': True, 'state': 'ready', 'position_seconds': 0.0}), flush=True)
    elif cmd == 'stop':
        print(json.dumps({'ok': True, 'state': 'ready'}), flush=True)
    else:
        print(json.dumps({'ok': False, 'error': 'unexpected command'}), flush=True)
