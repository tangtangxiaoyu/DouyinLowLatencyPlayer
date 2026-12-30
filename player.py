"""Isolated decoder with a one-frame shared-memory mailbox."""
from __future__ import annotations
import ctypes
import multiprocessing as mp
import os
import queue
import time
from resolver import ResolveError, Target, resolve, USER_AGENT, REFERER

MAX_WIDTH, MAX_HEIGHT = 1920, 1080
MAX_BYTES = MAX_WIDTH * MAX_HEIGHT * 3

class Mailbox:
    def __init__(self, context=None):
        ctx = context or mp.get_context('spawn')
        self.pixels = ctx.RawArray(ctypes.c_ubyte, MAX_BYTES)
        self.meta = ctx.RawArray(ctypes.c_longlong, 3)
        self.stamp = ctx.RawValue(ctypes.c_double, 0)
        self.lock = ctx.Lock()

    def write(self, rgb):
        import numpy as np
        height, width = rgb.shape[:2]
        size = width * height * 3
        if size > MAX_BYTES:
            raise ValueError('Frame exceeds mailbox capacity')
        with self.lock:
            np.frombuffer(self.pixels, dtype=np.uint8, count=size)[:] = rgb.reshape(-1)
            self.meta[0], self.meta[1] = width, height
            self.meta[2] += 1
            self.stamp.value = time.monotonic()

    def read(self, after=0):
        # Non-blocking so a terminated writer cannot lock the GUI.
        if not self.lock.acquire(False):
            return None
        try:
            width, height, sequence = self.meta[:]
            if sequence <= after or not width or not height:
                return None
            size = width * height * 3
            return width, height, sequence, self.stamp.value, bytes(memoryview(self.pixels).cast('B')[:size])
        finally:
            self.lock.release()

def _send(messages, state, text='', **data):
    try:
        messages.put_nowait({'state': state, 'text': text, **data})
    except (queue.Full, OSError, ValueError):
        pass

def decode_worker(target: Target, mailbox: Mailbox, messages, stop, low_latency=True, reconnect=True):
    options = 'user_agent;' + USER_AGENT + '|referer;' + REFERER
    if low_latency:
        options += '|fflags;nobuffer|flags;low_delay|analyzeduration;100000|probesize;131072'
    os.environ['OPENCV_FFMPEG_CAPTURE_OPTIONS'] = options
    os.environ['OPENCV_LOG_LEVEL'] = 'SILENT'
    import cv2
    cv2.setNumThreads(2)
    max_attempts = 3 if reconnect else 1
    try:
        for attempt in range(max_attempts):
            if stop.is_set():
                return
            cap = None
            try:
                if attempt:
                    _send(messages, 'reconnecting', f'连接中断，正在重连 {attempt}/2…')
                    if stop.wait(min(attempt, 2)):
                        return
                else:
                    _send(messages, 'resolving', '正在获取直播间信息…' if target.kind != 'stream' else '正在检查流地址…')
                room = resolve(target)
                if stop.is_set():
                    return
                _send(messages, 'connecting', '正在连接视频流…', title=room.title, author=room.author, quality=room.quality)
                capture_params = [
                    cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 8000,
                    cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000,
                ]
                if low_latency:
                    # cv2.setNumThreads controls OpenCV operations, not the
                    # FFmpeg codec's independent frame-thread pipeline.
                    capture_params += [cv2.CAP_PROP_N_THREADS, 1]
                cap = cv2.VideoCapture(room.stream_url, cv2.CAP_FFMPEG, capture_params)
                if not cap.isOpened():
                    raise ResolveError('stream', '视频流连接失败，地址可能失效或被网络拦截。请重试或换一个直播间。')
                first = True
                while not stop.is_set():
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        raise ResolveError('stream', '视频流已中断，可能是直播结束、网络波动或地址失效。')
                    if stop.is_set():
                        return
                    height, width = frame.shape[:2]
                    scale = min(1.0, MAX_WIDTH / width, MAX_HEIGHT / height)
                    if scale < 1:
                        frame = cv2.resize(frame, (max(1, round(width * scale)), max(1, round(height * scale))), interpolation=cv2.INTER_AREA)
                    mailbox.write(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                    if first:
                        _send(messages, 'playing', '正在播放', width=width, height=height,
                              decoder_threads=int(cap.get(cv2.CAP_PROP_N_THREADS)))
                        first = False
            except ResolveError as error:
                if stop.is_set():
                    return
                if error.code in ('offline', 'input', 'empty', 'schema') or attempt == max_attempts - 1:
                    _send(messages, 'failed', str(error), code=error.code)
                    return
            except Exception:
                if not stop.is_set():
                    _send(messages, 'failed', '播放组件遇到错误，请停止后重试。若持续失败，请换一个直播间或流地址。', code='decoder')
                return
            finally:
                if cap is not None:
                    cap.release()
    finally:
        _send(messages, 'worker_done')
        messages.close()
        messages.join_thread()

class PlaybackJob:
    def __init__(self, target, low_latency=True, reconnect=True):
        ctx = mp.get_context('spawn')
        self.mailbox = Mailbox(ctx)
        self.messages = ctx.Queue(maxsize=32)
        self.stop_event = ctx.Event()
        self.process = ctx.Process(target=decode_worker, args=(target, self.mailbox, self.messages, self.stop_event, low_latency, reconnect), daemon=True, name='LiveDecoder')
        self.stopping_at = None
        self.process.start()

    def request_stop(self):
        if self.stopping_at is None:
            self.stopping_at = time.monotonic()
            self.stop_event.set()

    def poll_stopped(self):
        if self.stopping_at is not None and self.process.is_alive() and time.monotonic() - self.stopping_at > 0.8:
            self.process.terminate()
        if self.process.is_alive():
            return False
        self.process.join(timeout=0)
        return True

    def drain(self):
        result = []
        for _ in range(32):
            try:
                result.append(self.messages.get_nowait())
            except (queue.Empty, OSError, ValueError):
                break
        return result

    def dispose(self):
        self.messages.cancel_join_thread()
        self.messages.close()
        self.process.close()

    def close(self):
        self.request_stop()
        self.process.join(timeout=0.3)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(timeout=1.5)
        if self.process.is_alive():
            self.process.kill()
            self.process.join(timeout=1.5)
        self.dispose()
