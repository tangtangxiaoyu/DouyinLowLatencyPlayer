"""Fail release validation unless the packaged GUI actually displayed live frames."""
import json
from pathlib import Path
import sys

report = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
states = [event['state'] for event in report['events']]
assert report['displayed_frames'] >= 30, 'No usable live video was displayed'
assert states.count('playing') >= 3, 'Play/replay/switch did not all reach live video'
assert states.count('stopped') >= 2, 'Stop did not complete twice'
assert report['children_after_close'] == 0, 'Decoder child remains after close'
if report['version'] != '1.0.0':
    assert all(event.get('decoder_threads') == 1 for event in report['events'] if event['state']=='playing'), 'Low-latency codec thread count is not 1'
assert not any('播放组件遇到错误' in event.get('text','') for event in report['events'])
print('PASS: live playback, stop, replay, reconnect, and child cleanup')
