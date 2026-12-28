"""The Mac launcher generates account passwords once, outside version control."""
import os
from stat import S_IMODE

import pytest

from scripts import identity


def test_local_identity_setup(tmp_path, monkeypatch, capsys):
    path = tmp_path / "private" / "accounts.json"
    monkeypatch.setattr(identity, "ACCOUNTS", path)
    with pytest.raises(SystemExit, match="Start the identity demo first"):
        identity.credentials()
    created = identity.credentials(create=True)
    assert set(created) == set(identity.USERS)
    assert len(set(created.values())) == len(identity.USERS)
    assert created == identity.credentials() == identity.credentials(create=True)
    if os.name == "posix":
        assert S_IMODE(path.stat().st_mode) == 0o600
    assert capsys.readouterr().out == ""
