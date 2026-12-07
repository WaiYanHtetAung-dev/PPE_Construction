import tarfile
from io import BytesIO

import pytest

from scripts import build_staging_bundle as staging


@pytest.mark.parametrize(('status', 'path'), [
    ('100644 blob', 'backend-v2/.env.synthetic-stack'),
    ('100644 blob', 'backend-v2/keys/pilot.pem'),
    ('100644 blob', 'frontend-v2/credentials/demo.txt'),
    ('100644 blob', 'backend-v2/models/checkpoint.PT'),
    ('100644 blob', 'backend-v2/synthetic.db'),
    ('120000 blob', 'backend-v2/linked-source'),
    ('160000 commit', 'frontend-v2/linked-tree'),
])
def test_tracking_private_material_or_links_blocks_bundle(monkeypatch, status, path):
    record = f'{status} {"0" * 40}\t{path}\0'.encode()
    monkeypatch.setattr(staging.subprocess, 'check_output', lambda *args, **kwargs: record)
    with pytest.raises(ValueError, match='Unsupported or private source path'):
        staging.tracked_sources('0' * 40)


def test_archive_cannot_omit_expected_files_or_add_a_link(tmp_path):
    path = tmp_path / 'staging.tar'
    expected = {'ppe-v2/backend-v2/compose.synthetic.yaml', 'ppe-v2/frontend-v2/package.json'}
    with tarfile.open(path, 'w') as archive:
        for name in expected:
            entry = tarfile.TarInfo(name)
            entry.size = 2
            archive.addfile(entry, BytesIO(b'{}'))
    staging.verify_archive(path, expected)
    with pytest.raises(ValueError, match='Archive contents differ'):
        staging.verify_archive(path, expected | {'ppe-v2/backend-v2/extra.py'})
    with tarfile.open(path, 'a') as archive:
        link = tarfile.TarInfo('ppe-v2/backend-v2/link')
        link.type = tarfile.SYMTYPE
        link.linkname = '../../outside'
        archive.addfile(link)
    with pytest.raises(ValueError, match='Unexpected staging archive entry'):
        staging.verify_archive(path, expected)
