"""Create a small, reproducible source archive, excluding runtime and secrets."""
from pathlib import Path
import sys
import zipfile

root = Path(__file__).resolve().parent.parent
destination = Path(sys.argv[1])
excluded = {'.venv','work','dist','__pycache__','.pytest_cache','.git'}
with zipfile.ZipFile(destination,'w',zipfile.ZIP_DEFLATED) as archive:
    for path in sorted(root.rglob('*')):
        relative = path.relative_to(root)
        if not path.is_file() or any(part in excluded for part in relative.parts):
            continue
        archive.write(path,Path('DouyinLowLatencyPlayer')/relative)
print(destination, destination.stat().st_size)
