"""Native Herdr checks run in a temporary copy. The source checkout stays clean."""
from pathlib import Path
import shutil
import subprocess
import tempfile

root=Path(__file__).resolve().parents[1]
app=shutil.which("herdr-app")
if not app:
    raise SystemExit("请先把 herdr-app 加入 PATH。")
with tempfile.TemporaryDirectory() as folder:
    temp=Path(folder).resolve()/"extension"
    shutil.copytree(root/"extension",temp)
    mods=sorted((temp/"mods").iterdir())
    assert len(mods)==19
    for mod in mods:
        subprocess.run([app,"check",str(mod)],check=True,timeout=40)
    print(f"Passed native checks for {len(mods)} mods.")
