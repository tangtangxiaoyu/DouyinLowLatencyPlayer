from __future__ import annotations
import json
import multiprocessing as mp
from pathlib import Path
import sys
import time

VERSION = '1.1.0'

def run():
    from PySide6.QtCore import Qt, QTimer, Signal
    from PySide6.QtGui import QColor, QFont, QImage, QPainter, QKeySequence, QShortcut, QIcon
    from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                                   QLabel, QLineEdit, QPushButton, QComboBox, QCheckBox, QFrame)
    from resolver import normalize_input, ResolveError
    from player import PlaybackJob

    app = QApplication(sys.argv)
    app.setApplicationName('近帧直播播放器')
    app.setOrganizationName('JinFrame')
    app.setFont(QFont('Microsoft YaHei UI', 10))
    icon_path = Path(getattr(sys, '_MEIPASS', Path(__file__).parent)) / 'assets' / 'app.ico'
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    class Canvas(QWidget):
        toggle_fullscreen = Signal()
        def __init__(self):
            super().__init__()
            self.image = QImage()
            self.headline = '让画面，靠近此刻'
            self.subtitle = '输入直播间 ID，开始观看'
            self.setMinimumSize(420, 240)
            self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        def show_frame(self, width, height, data):
            self.image = QImage(data, width, height, width * 3, QImage.Format.Format_RGB888).copy()
            self.update()
        def clear(self, headline='让画面，靠近此刻', subtitle='输入直播间 ID，开始观看'):
            self.image = QImage()
            self.headline, self.subtitle = headline, subtitle
            self.update()
        def paintEvent(self, event):
            painter = QPainter(self)
            painter.fillRect(self.rect(), QColor('#090d14'))
            if not self.image.isNull():
                size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
                x, y = (self.width()-size.width())//2, (self.height()-size.height())//2
                painter.drawImage(x, y, self.image.scaled(size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation))
            else:
                center = self.height() // 2
                painter.setPen(QColor('#53dfc5'))
                painter.setFont(QFont('Segoe UI', 30, QFont.Weight.Light))
                painter.drawText(self.rect().adjusted(0, 0, 0, -110), Qt.AlignmentFlag.AlignCenter, '▷')
                painter.setPen(QColor('#e8edf4'))
                painter.setFont(QFont('Microsoft YaHei UI', 19, QFont.Weight.DemiBold))
                painter.drawText(0, center-5, self.width(), 44, Qt.AlignmentFlag.AlignCenter, self.headline)
                painter.setPen(QColor('#7d8b9f'))
                painter.setFont(QFont('Microsoft YaHei UI', 10))
                painter.drawText(12, center+46, self.width()-24, 45, Qt.AlignmentFlag.AlignHCenter | Qt.TextFlag.TextWordWrap, self.subtitle)
        def mouseDoubleClickEvent(self, event):
            self.toggle_fullscreen.emit()

    class Window(QMainWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle('近帧 · 抖音低延迟播放器')
            self.resize(1120, 790)
            self.setMinimumSize(860, 620)
            self.job = None
            self.pending = None
            self.sequence = self.displayed = self.last_stats_count = 0
            self.started = self.frame_stamp = 0
            self.last_stats_time = time.monotonic()
            self.state = 'idle'
            self.smoke = None
            self.smoke_events = []
            self.smoke_phases = set()
            self.smoke_max_age = 0.0
            self.smoke_frames = 0
            self.decoder_threads = 0
            root = QWidget()
            self.setCentralWidget(root)
            layout = QVBoxLayout(root)
            layout.setContentsMargins(26, 21, 26, 18)
            layout.setSpacing(16)
            header = QHBoxLayout()
            brand = QLabel('近帧  /  LIVE')
            brand.setObjectName('brand')
            header.addWidget(brand)
            desc = QLabel('抖音低延迟播放器')
            desc.setObjectName('muted')
            header.addWidget(desc)
            header.addStretch()
            badge = QLabel('无声画面版  ·  v' + VERSION)
            badge.setObjectName('muted')
            header.addWidget(badge)
            self.header_widget = QWidget()
            self.header_widget.setLayout(header)
            layout.addWidget(self.header_widget)

            controls = QFrame()
            controls.setObjectName('controls')
            controls_layout = QVBoxLayout(controls)
            controls_layout.setContentsMargins(16, 14, 16, 14)
            row = QHBoxLayout()
            self.mode = QComboBox()
            self.mode.addItems(['直播间 ID / 链接', '手动流地址'])
            self.mode.setMinimumWidth(162)
            row.addWidget(self.mode)
            self.input = QLineEdit()
            self.input.setPlaceholderText('输入直播间 ID，例如 402393295159')
            self.input.setClearButtonEnabled(True)
            self.input.setAccessibleName('直播间输入')
            self.input.returnPressed.connect(self.play)
            row.addWidget(self.input, 1)
            self.play_button = QPushButton('开始播放')
            self.play_button.setObjectName('primary')
            self.play_button.clicked.connect(self.play)
            self.play_button.setMinimumWidth(100)
            row.addWidget(self.play_button)
            self.stop_button = QPushButton('停止')
            self.stop_button.setEnabled(False)
            self.stop_button.clicked.connect(self.stop)
            row.addWidget(self.stop_button)
            controls_layout.addLayout(row)
            options = QHBoxLayout()
            self.latency = QComboBox()
            self.latency.addItems(['低延迟优先', '兼容模式'])
            self.latency.setToolTip('低延迟优先：FFmpeg 低缓冲选项。兼容模式：默认解码缓冲。两种模式均只保留最新显示帧。')
            options.addWidget(self.latency)
            self.reconnect = QCheckBox('断流自动重连（最多 2 次）')
            self.reconnect.setChecked(True)
            options.addWidget(self.reconnect)
            options.addStretch()
            self.catchup = QPushButton('重新追帧')
            self.catchup.setToolTip('重新解析并连接视频源，丢弃本次连接中可能积压的数据。')
            self.catchup.clicked.connect(self.play)
            self.catchup.setEnabled(False)
            options.addWidget(self.catchup)
            self.full_button = QPushButton('全屏  F11')
            self.full_button.clicked.connect(self.toggle_fullscreen)
            options.addWidget(self.full_button)
            controls_layout.addLayout(options)
            self.controls = controls
            layout.addWidget(controls)
            status_row = QHBoxLayout()
            self.status_label = QLabel('●  待输入')
            self.status_label.setObjectName('state')
            status_row.addWidget(self.status_label)
            self.room_label = QLabel('准备就绪')
            self.room_label.setObjectName('room')
            self.room_label.setTextFormat(Qt.TextFormat.PlainText)
            self.room_label.setMaximumHeight(26)
            status_row.addWidget(self.room_label, 1)
            self.resolution = QLabel('—')
            self.resolution.setObjectName('muted')
            status_row.addWidget(self.resolution)
            self.status_widget = QWidget()
            self.status_widget.setLayout(status_row)
            layout.addWidget(self.status_widget)
            self.canvas = Canvas()
            self.canvas.toggle_fullscreen.connect(self.toggle_fullscreen)
            layout.addWidget(self.canvas, 1)
            self.notice = QLabel('低延迟优先会在网络抖动时允许丢帧或卡顿，以减少本地积压。')
            self.notice.setObjectName('notice')
            self.notice.setTextFormat(Qt.TextFormat.PlainText)
            self.notice.setWordWrap(True)
            layout.addWidget(self.notice)
            footer = QHBoxLayout()
            self.stats = QLabel('显示 — FPS    ·    解码 — 线程    ·    最新帧槽 1')
            self.stats.setObjectName('muted')
            footer.addWidget(self.stats)
            footer.addStretch()
            self.hint = QLabel('Enter 播放  ·  双击全屏  ·  Esc 退出全屏')
            self.hint.setObjectName('muted')
            footer.addWidget(self.hint)
            self.footer_widget = QWidget()
            self.footer_widget.setLayout(footer)
            layout.addWidget(self.footer_widget)
            self.mode.currentIndexChanged.connect(self.mode_changed)
            QShortcut(QKeySequence('F11'), self, self.toggle_fullscreen)
            QShortcut(QKeySequence('Escape'), self, self.escape)
            QShortcut(QKeySequence('Ctrl+Shift+S'), self, self.stop)
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.tick)
            self.timer.start(16)
            self.input.setFocus()

        def mode_changed(self):
            self.input.setPlaceholderText('粘贴完整的视频流 URL（HTTP / HTTPS / RTMP / RTSP）' if self.mode.currentIndex() else '输入直播间 ID，例如 402393295159')

        def set_state(self, state, message=''):
            labels = {'idle':'待输入','resolving':'解析中','connecting':'连接中','playing':'播放中',
                      'stopping':'停止中','stopped':'已停止','failed':'失败','reconnecting':'重连中'}
            self.state = state
            self.status_label.setText('●  ' + labels.get(state, state))
            color = '#ff9b98' if state == 'failed' else '#53dfc5' if state == 'playing' else '#a9b8cb'
            self.status_label.setStyleSheet('color:' + color + ';font-weight:600;')
            if message:
                self.notice.setText(message)
            self.notice.setStyleSheet('color:#ffb3ad;' if state == 'failed' else '')
            self.smoke_events.append({'state':state,'text':message,'time':round(time.monotonic()-self.started,2) if self.started else 0})

        def play(self):
            try:
                target = normalize_input(self.input.text(), self.mode.currentIndex() == 1)
            except ResolveError as error:
                if self.job:
                    self.notice.setText(str(error))
                else:
                    self.set_state('failed', str(error))
                    self.canvas.clear('请检查输入', str(error))
                self.input.setFocus()
                return
            self.pending = (target, self.latency.currentIndex() == 0, self.reconnect.isChecked())
            if self.job:
                self.job.request_stop()
                self.set_state('stopping', '正在释放上一段连接…')
            else:
                self.start_pending()

        def start_pending(self):
            if not self.pending:
                return
            args, self.pending = self.pending, None
            self.sequence = self.displayed = self.last_stats_count = 0
            self.started = self.last_stats_time = time.monotonic()
            self.frame_stamp = 0
            self.canvas.clear('正在连接直播', '首次连接可能需要数秒，请稍候')
            self.resolution.setText('—')
            self.room_label.setText('手动视频流' if args[0].kind == 'stream' else '直播间 ' + args[0].value)
            self.set_state('resolving', '正在获取直播间信息…')
            try:
                self.job = PlaybackJob(*args)
            except Exception:
                self.set_state('failed', '无法启动解码进程，请关闭程序后重试。')
                return
            self.stop_button.setEnabled(True)
            self.catchup.setEnabled(True)
            self.play_button.setText('切换 / 重试')

        def stop(self):
            self.pending = None
            if self.job:
                self.job.request_stop()
                self.set_state('stopping', '正在停止播放…')
            else:
                self.stopped()

        def stopped(self):
            self.stop_button.setEnabled(False)
            self.catchup.setEnabled(False)
            self.play_button.setText('开始播放')
            self.canvas.clear('播放已停止', '输入新的直播间 ID，或点击开始播放重试')
            self.resolution.setText('—')
            self.stats.setText('显示 — FPS    ·    解码 — 线程    ·    最新帧槽 1')
            self.set_state('stopped', '已停止，视频连接和解码进程已释放。')

        def tick(self):
            job = self.job
            if job:
                if job.stopping_at is not None:
                    if job.poll_stopped():
                        job.dispose()
                        self.job = None
                        if self.pending:
                            self.start_pending()
                        else:
                            self.stopped()
                    self.smoke_tick()
                    return
                for event in job.drain():
                    state = event['state']
                    if state == 'worker_done':
                        continue
                    if 'title' in event:
                        self.room_label.setText('  /  '.join(x for x in [event.get('author'), event.get('title')] if x)[:120])
                    if state == 'playing':
                        self.decoder_threads = event.get('decoder_threads', 0)
                        self.resolution.setText(f"{event['width']} × {event['height']}")
                        self.set_state(state, '正在播放 · 无声画面 · 最新帧显示。观看延迟仍取决于视频源、传输与解码。')
                        self.smoke_events[-1]['decoder_threads'] = self.decoder_threads
                    elif state == 'failed':
                        self.set_state(state, event['text'])
                        self.canvas.clear('暂时无法播放', event['text'])
                    else:
                        self.set_state(state, event['text'])
                frame = job.mailbox.read(self.sequence)
                if frame and self.state != 'failed':
                    width, height, self.sequence, self.frame_stamp, data = frame
                    self.canvas.show_frame(width, height, data)
                    self.displayed += 1
                    self.smoke_frames += 1
                    self.smoke_max_age = max(self.smoke_max_age, time.monotonic()-self.frame_stamp)
                now = time.monotonic()
                if now - self.last_stats_time >= 1:
                    fps = (self.displayed-self.last_stats_count)/(now-self.last_stats_time)
                    self.stats.setText(f'显示 {fps:.0f} FPS    ·    解码 {self.decoder_threads} 线程    ·    最新帧槽 1')
                    self.stats.setToolTip('解码线程数读取自 FFmpeg 后端。低延迟模式固定为 1，减少多帧线程排队；帧槽始终只保留最新画面。这里没有显示端到端延迟估计值。')
                    self.last_stats_count, self.last_stats_time = self.displayed, now
                if not job.process.is_alive():
                    if self.state not in ('failed', 'stopped'):
                        self.set_state('failed', '视频连接已结束，请点击重试。')
                    job.process.join(timeout=0)
                    job.dispose()
                    self.job = None
                    self.stop_button.setEnabled(False)
                    self.catchup.setEnabled(False)
                    self.play_button.setText('开始播放')
            self.smoke_tick()

        def toggle_fullscreen(self):
            full = not self.isFullScreen()
            for widget in (self.header_widget, self.controls, self.status_widget, self.notice, self.footer_widget):
                widget.setVisible(not full)
            margins = (0,0,0,0) if full else (26,21,26,18)
            self.centralWidget().layout().setContentsMargins(*margins)
            self.showFullScreen() if full else self.showNormal()

        def escape(self):
            if self.isFullScreen():
                self.toggle_fullscreen()

        def closeEvent(self, event):
            self.timer.stop()
            if self.job:
                self.job.close()
                self.job = None
            event.accept()

        def smoke_tick(self):
            if not self.smoke:
                return
            elapsed = time.monotonic()-self.smoke['start']
            for seconds, name, callback in self.smoke['steps']:
                if elapsed >= seconds and name not in self.smoke_phases:
                    self.smoke_phases.add(name)
                    callback()

    app.setStyleSheet('''
        QWidget { background:#101722; color:#dce5ef; font-family:"Microsoft YaHei UI"; font-size:13px; }
        QLabel { background:transparent; }
        QLabel#brand { color:#effaf7; font-size:23px; font-weight:700; }
        QLabel#muted { color:#8392a7; font-size:12px; }
        QLabel#room { color:#b9c7d8; }
        QLabel#state { min-width:78px; }
        QLabel#notice { color:#8ea0b8; font-size:12px; padding:0 2px; }
        QFrame#controls { background:#172130; border:1px solid #263448; border-radius:12px; }
        QLineEdit { background:#0c1420; border:1px solid #34435a; border-radius:7px; padding:10px; selection-background-color:#237a71; }
        QLineEdit:focus { border:1px solid #53dfc5; }
        QPushButton { background:#233147; border:1px solid #35465e; border-radius:7px; padding:9px 14px; }
        QPushButton:hover { background:#30425a; border-color:#5c728d; }
        QPushButton:pressed { background:#18283a; }
        QPushButton:disabled { background:#182230; color:#536176; border-color:#273346; }
        QPushButton#primary { background:#53dfc5; border-color:#53dfc5; color:#092b29; font-weight:700; }
        QPushButton#primary:hover { background:#7debd7; }
        QComboBox { background:#1b293b; border:1px solid #34445a; border-radius:6px; padding:8px 10px; }
        QComboBox::drop-down { border:0; width:22px; }
        QComboBox QAbstractItemView { background:#1b293b; selection-background-color:#31534f; padding:5px; }
        QCheckBox { background:transparent; color:#9cacc1; spacing:7px; }
        QCheckBox::indicator { width:15px; height:15px; border:1px solid #546780; border-radius:4px; background:#142030; }
        QCheckBox::indicator:checked { background:#53dfc5; border-color:#53dfc5; }
        QToolTip { background:#24334a; color:#e9f0f6; border:1px solid #536780; padding:6px; }
    ''')
    window = Window()
    window.show()
    # Developer-only packaged lifecycle harness, absent from normal operation.
    if '--smoke' in sys.argv:
        index = sys.argv.index('--smoke')
        room_id, report = sys.argv[index+1:index+3]
        screenshot = sys.argv[index+3] if len(sys.argv) > index+3 else ''
        def set_input(value):
            window.input.setText(value)
            window.play()
        def save_screenshot():
            if screenshot:
                window.grab().save(screenshot)
        def finish():
            window.close()
            Path(report).write_text(json.dumps({
                'version': VERSION, 'events': window.smoke_events,
                'displayed_frames': window.smoke_frames,
                'max_mailbox_age_seconds': round(window.smoke_max_age, 4),
                'children_after_close': len(mp.active_children()),
            }, ensure_ascii=False, indent=2), encoding='utf-8')
            app.quit()
        window.smoke = {'start':time.monotonic(), 'steps':[
            (0.2,'empty',lambda:set_input('')),
            (0.5,'invalid',lambda:set_input('not-a-room')),
            (0.8,'play',lambda:set_input(room_id)),
            (10,'screenshot',save_screenshot),
            (12,'stop',window.stop),
            (14,'replay',lambda:set_input(room_id)),
            (20,'switch',lambda:set_input('https://live.douyin.com/'+room_id)),
            (27,'stop-again',window.stop),
            (29,'close',finish),
        ]}
    return app.exec()

if __name__ == '__main__':
    mp.freeze_support()
    raise SystemExit(run())
