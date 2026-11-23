#!/usr/bin/env python3
"""Convert Sound Framework v1.4.0 SpeakLog records to JSON Lines.

The output preserves log order, not necessarily audible playback order. The
speaker field is a process address, not a persistent game character ID.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ENTRY = re.compile(r"SpeakLog: (?P<path>.*?) key '(?P<key>[^']*)' volume '(?P<volume>[^']*)' "
                   r"\(speaker (?P<address>[^,)]*)(?P<worker>, worker thread)?\)")


def records(lines):
    sequence = 0
    for line_number, line in enumerate(lines, 1):
        match = ENTRY.search(line)
        if not match:
            continue
        sequence += 1
        yield {'sequence_in_log': sequence, 'source_line': line_number,
               'log_prefix': line[:match.start()].strip(),
               'voice_path': match.group('path') or None,
               'text_key': match.group('key') or None,
               'volume': match.group('volume') or None,
               'speaker_address_ephemeral': match.group('address') or None,
               'worker_thread': bool(match.group('worker')),
               'raw': line.rstrip('\r\n')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log', type=Path, help='Sound Framework log file; output is printed to stdout')
    parser.add_argument('--output', type=Path, help='Write UTF-8 JSONL to a new file; never overwrite')
    args = parser.parse_args()
    count = 0
    out = args.output.open('x', encoding='utf-8', newline='\n') if args.output else sys.stdout
    try:
        with args.log.open('r', encoding='utf-8-sig', errors='replace') as f:
            for record in records(f):
                print(json.dumps(record, ensure_ascii=False), file=out)
                count += 1
    finally:
        if args.output:
            out.close()
    print(f'Parsed {count} matching records; unmatched lines were ignored.', file=sys.stderr)


if __name__ == '__main__':
    main()
