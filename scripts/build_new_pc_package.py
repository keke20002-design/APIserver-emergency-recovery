"""Build a private migration ZIP without starting the server."""
from pathlib import Path
import hashlib
import sqlite3
import tempfile
import zipfile
import re

root = Path(__file__).resolve().parents[1]
backup = root.parent / 'api_emergency_backup'
output = backup / 'APIserver-new-PC-PRIVATE.zip'
public = backup / 'public'
private = backup / 'private'
if not (public / 'install_new_pc.bat').exists() or not (private / '.env').exists():
    raise SystemExit('Run update_emergency_backup.ps1 first; private .env is required.')
cloud = Path.home() / '.cloudflared'
config = (cloud / 'config.yml').read_text(encoding='utf-8-sig')
match = re.search(r'^tunnel:\s*([\w-]+)\s*$', config, re.M)
if not match:
    raise SystemExit('Tunnel ID missing in config.yml')
credential = cloud / (match[1] + '.json')
if not credential.exists():
    raise SystemExit('Tunnel credential missing')
with tempfile.TemporaryDirectory(prefix='apiserver-package-') as temporary:
    stage = Path(temporary)
    databases = []
    for db in root.rglob('*.db'):
        if any(p in {'.git', '.venv', 'venv', '.tools'} for p in db.relative_to(root).parts):
            continue
        relative = db.relative_to(root)
        dest = stage / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        source = sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)
        target = sqlite3.connect(dest)
        try:
            source.backup(target)
            if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError(f'Database integrity check failed: {relative}')
        finally:
            target.close()
            source.close()
        databases.append((dest, relative))
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for base in (public, private):
            for file in base.rglob('*'):
                if file.is_file() and file.name != 'BACKUP_UPDATED.txt':
                    archive.write(file, file.relative_to(base).as_posix())
        archive.write(public / 'BACKUP_UPDATED.txt', 'BACKUP_UPDATED.txt')
        for file, relative in databases:
            archive.write(file, relative.as_posix())
        archive.writestr('.secrets/cloudflared/config.yml', re.sub(
            r'^credentials-file:.*$', f'credentials-file: .secrets/cloudflared/{credential.name}', config, flags=re.M))
        archive.write(credential, '.secrets/cloudflared/' + credential.name)
    with zipfile.ZipFile(output) as archive:
        assert archive.testzip() is None
        names = archive.namelist()
        assert len(names) == len(set(names)), 'Duplicate archive entries'
        for required in ['main.py', '.env', 'install_new_pc.bat', 'scripts/install_new_pc.ps1', 'NEW_PC_SETUP.md']:
            assert required in names, required
digest = hashlib.sha256(output.read_bytes()).hexdigest()
output.with_suffix('.zip.sha256').write_text(f'{digest}  {output.name}\n', encoding='ascii')
print(f'Private package: {output}')
print(f'Files: {len(names)}, SQLite snapshots: {len(databases)}, ZIP integrity: OK')
