"""Generate original app icon and collect installed third-party license texts."""
import importlib.metadata as metadata
from pathlib import Path
import shutil
import json
import sys
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QGuiApplication, QImage, QPainter, QColor, QPainterPath, QPen

root = Path(__file__).resolve().parent.parent
(root/'assets').mkdir(exist_ok=True)
app = QGuiApplication([])
image = QImage(256,256,QImage.Format.Format_ARGB32)
image.fill(Qt.GlobalColor.transparent)
p = QPainter(image)
p.setRenderHint(QPainter.RenderHint.Antialiasing)
p.setBrush(QColor('#101d2b'))
p.setPen(Qt.PenStyle.NoPen)
p.drawRoundedRect(QRectF(0,0,256,256),54,54)
p.setPen(QPen(QColor('#53dfc5'),12))
p.setBrush(Qt.BrushStyle.NoBrush)
p.drawRoundedRect(QRectF(43,53,170,150),24,24)
p.setPen(Qt.PenStyle.NoPen)
p.setBrush(QColor('#53dfc5'))
path = QPainterPath()
path.moveTo(108,91);path.lineTo(164,128);path.lineTo(108,165);path.closeSubpath()
p.drawPath(path)
p.end()
assert image.save(str(root/'assets/app.ico'))

notice = root/'third_party'
notice.mkdir(exist_ok=True)
manifest = []
for name in ('PySide6-Essentials','shiboken6','opencv-python-headless','numpy','requests',
             'charset-normalizer','idna','urllib3','certifi','pyinstaller','pyinstaller-hooks-contrib'):
    dist = metadata.distribution(name)
    files = []
    for file in dist.files or []:
        lower = str(file).lower()
        if '.dist-info/' in lower and ('license' in lower or 'copying' in lower or 'notice' in lower):
            source = Path(dist.locate_file(file))
            if source.is_file():
                dest = notice/name/Path(*file.parts[1:])
                dest.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(source,dest)
                files.append(str(dest.relative_to(notice)))
    manifest.append({'name':name,'version':dist.version,'licenses':files})
(notice/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
python_license = Path(sys.base_prefix)/'LICENSE.txt'
if python_license.exists():
    shutil.copy2(python_license,notice/'PYTHON-LICENSE.txt')
(notice/'README.txt').write_text(
    'Bundled libraries keep their own licenses. See subdirectories and manifest.json.\n'
    'PySide6 and Qt are dynamically loaded under LGPL-3.0. You may replace compatible DLLs,\n'
    'rebuild this application, and reverse engineer it for debugging library modifications.\n'
    'The application does not prohibit these rights. Source/build instructions are included.\n'
    'Qt/PySide source: https://download.qt.io/official_releases/QtForPython/pyside6/\n'
    'Qt source: https://download.qt.io/official_releases/qt/\n'
    'OpenCV/FFmpeg source/build: https://github.com/opencv/opencv-python\n'
    'FFmpeg source: https://ffmpeg.org/download.html\n',encoding='utf-8')
print('Icon and third-party notices prepared')
