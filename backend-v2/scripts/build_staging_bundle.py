"""Package the tracked V2 sources at an exact commit for disposable staging."""

import argparse
import gzip
import hashlib
import re
import shutil
import subprocess
import tarfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOTS = ('backend-v2', 'frontend-v2')
PREFIX = 'ppe-v2/'
PRIVATE_DIRS = {'.git', '.venv', 'node_modules', 'dist', '__pycache__', 'secrets', 'credentials'}
PRIVATE_SUFFIXES = {'.pt', '.pth', '.onnx', '.pem', '.key', '.crt', '.pfx', '.p12', '.db', '.sqlite', '.sqlite3'}


def tracked_sources(commit: str) -> dict[str, tuple[bytes, bytes]]:
    records = subprocess.check_output(
        ['git', 'ls-tree', '-r', '-z', commit, '--', *SOURCE_ROOTS], cwd=ROOT,
    )
    files = {}
    for record in records.split(b'\0'):
        if not record:
            continue
        metadata, encoded = record.split(b'\t', 1)
        mode, kind, object_id = metadata.split(b' ')
        name = encoded.decode('utf-8')
        path = PurePosixPath(name)
        parts = tuple(part.lower() for part in path.parts)
        if (kind != b'blob' or mode not in (b'100644', b'100755')
                or parts[0] not in SOURCE_ROOTS or '..' in parts or ':' in name or '\\' in name
                or PRIVATE_DIRS.intersection(parts)
                or any(part.startswith('.env') and part != '.env.example' for part in parts)
                or path.suffix.lower() in PRIVATE_SUFFIXES):
            raise ValueError(f'Unsupported or private source path: {name!r}')
        files[PREFIX + name] = (mode, object_id)
    if not all(any(name.startswith(PREFIX + root + '/') for name in files) for root in SOURCE_ROOTS):
        raise ValueError('The commit must contain both V2 source directories')
    return files


def archive_sources(tar_path: Path, sources: dict[str, tuple[bytes, bytes]]) -> None:
    # Read the checked blobs directly, so excluded root paths are never unpacked.
    with subprocess.Popen(['git', 'cat-file', '--batch'], cwd=ROOT,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as git:
        assert git.stdin is not None and git.stdout is not None
        with tarfile.open(tar_path, 'w') as archive:
            for name, (mode, object_id) in sorted(sources.items()):
                git.stdin.write(object_id + b'\n')
                git.stdin.flush()
                header = git.stdout.readline().split()
                if len(header) != 3 or header[:2] != [object_id, b'blob']:
                    raise ValueError(f'Git did not return the expected staging blob: {name!r}')
                entry = tarfile.TarInfo(name)
                entry.mode = int(mode, 8) & 0o777
                entry.size = int(header[2])
                archive.addfile(entry, git.stdout)
                if git.stdout.read(1) != b'\n':
                    raise ValueError(f'Incomplete staging blob: {name!r}')
        git.stdin.close()
        if git.wait() != 0:
            raise ValueError('Git failed to stream the staging sources')


def verify_archive(tar_path: Path, expected: set[str]) -> None:
    actual = set()
    with tarfile.open(tar_path, 'r:') as archive:
        for member in archive:
            if member.isdir():
                if member.name != PREFIX.rstrip('/') and not any(
                        name.startswith(member.name + '/') for name in expected):
                    raise ValueError(f'Unexpected staging directory: {member.name!r}')
                continue
            if not member.isfile() or member.name not in expected or member.name in actual:
                raise ValueError(f'Unexpected staging archive entry: {member.name!r}')
            actual.add(member.name)
    if actual != expected:
        raise ValueError('Archive contents differ from the checked commit paths')


def build(commit: str, destination: Path) -> None:
    git_commit = subprocess.check_output(
        ['git', 'rev-parse', '--verify', f'{commit}^{{commit}}'], cwd=ROOT, text=True,
    ).strip()
    if git_commit != commit:
        raise ValueError('Provide the exact commit SHA')
    expected = tracked_sources(commit)
    destination.mkdir(parents=True, exist_ok=True)
    bundle = destination / f'ppe-v2-staging-{commit}.tar.gz'
    checksum = destination / f'{bundle.name}.sha256'
    if bundle.exists() or checksum.exists():
        raise ValueError('A staging bundle already exists at this destination')
    with TemporaryDirectory(dir=destination) as work:
        tar_path = Path(work) / 'source.tar'
        archive_sources(tar_path, expected)
        verify_archive(tar_path, set(expected))
        with tar_path.open('rb') as source, bundle.open('xb') as target:
            with gzip.GzipFile(fileobj=target, filename='', mode='wb', mtime=0) as compressed:
                shutil.copyfileobj(source, compressed)
    with bundle.open('rb') as source:
        sha256 = hashlib.file_digest(source, 'sha256').hexdigest()
    with checksum.open('x', encoding='ascii', newline='\n') as target:
        target.write(f'{sha256}  {bundle.name}\n')
    print(f'PPE_STAGING_BUNDLE: {commit}, {len(expected)} tracked files, SHA-256 {sha256}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r'[0-9a-f]{40}', args.commit):
        parser.error('--commit must be a full lowercase Git commit SHA')
    try:
        build(args.commit, args.output_dir.resolve())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
