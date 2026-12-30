import multiprocessing as mp
import time
import numpy as np
import functools
import http.server
import threading
import cv2
from player import Mailbox, PlaybackJob, MAX_BYTES
from resolver import Target

def test_slow_display_reads_latest_frame_without_backlog():
    box = Mailbox()
    for i in range(1000):
        box.write(np.full((8, 12, 3), i % 256, dtype=np.uint8))
    width, height, sequence, stamp, pixels = box.read()
    assert (width, height, sequence) == (12, 8, 1000)
    assert pixels == bytes([999 % 256]) * (12 * 8 * 3)
    assert box.read(sequence) is None
    assert len(box.pixels) == MAX_BYTES

def test_gui_never_waits_on_locked_decoder():
    box = Mailbox()
    box.lock.acquire()
    try:
        start = time.monotonic()
        assert box.read() is None
        assert time.monotonic()-start < 0.1
    finally:
        box.lock.release()

def test_stop_during_connection_releases_child():
    job = PlaybackJob(Target('stream','http://127.0.0.1:9/unavailable'), reconnect=True)
    process = job.process
    job.close()
    assert process not in mp.active_children()

def test_stream_failure_is_reported_without_losing_terminal_message():
    job = PlaybackJob(Target('stream','http://127.0.0.1:9/unavailable'), reconnect=False)
    events = []
    try:
        deadline = time.monotonic()+12
        while time.monotonic() < deadline:
            events += job.drain()
            if not job.process.is_alive():
                break
            time.sleep(0.02)
        events += job.drain()
        assert not job.process.is_alive()
        assert any(e['state'] == 'failed' and e['code'] == 'stream' for e in events)
    finally:
        job.close()

def test_low_latency_worker_reports_single_codec_thread(tmp_path):
    # An actual silent local video exercises the real FFmpeg capture path.
    video = tmp_path/'test.avi'
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*'mp4v'), 30, (96,64))
    assert writer.isOpened()
    for i in range(120):
        writer.write(np.full((64,96,3), i, dtype=np.uint8))
    writer.release()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    server = http.server.ThreadingHTTPServer(('127.0.0.1',0), handler)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    job = PlaybackJob(Target('stream',f'http://127.0.0.1:{server.server_port}/test.avi'),low_latency=True,reconnect=False)
    events = []
    try:
        deadline=time.monotonic()+12
        while time.monotonic()<deadline:
            events += job.drain()
            if not job.process.is_alive():
                break
            time.sleep(.02)
        events += job.drain()
        playing = [e for e in events if e['state']=='playing']
        assert playing, events
        assert playing[0].get('decoder_threads') == 1
    finally:
        job.close()
        server.shutdown()
        server.server_close()
