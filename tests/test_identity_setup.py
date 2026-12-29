"""The Mac launcher generates account passwords once, outside version control."""
import json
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
        assert S_IMODE(path.with_name("south-accounts.json").stat().st_mode) == 0o600
    assert capsys.readouterr().out == ""


def test_existing_north_passwords_and_realm_memberships(tmp_path, monkeypatch):
    path = tmp_path / "accounts.json"
    monkeypatch.setattr(identity, "ACCOUNTS", path)
    original = {name: os.urandom(18).hex() for name in identity.NORTH}
    path.write_text(json.dumps(original))
    before = path.read_bytes()
    passwords = identity.credentials(create=True)
    assert path.read_bytes() == before
    assert original.items() <= passwords.items()
    realm = json.loads((identity.ROOT / "config" / "expenses-realm.json").read_text())
    assert {user["username"] for user in realm["users"]} == set(passwords)
    for user in realm["users"]:
        name = user["username"]
        tenant = "tenant-north" if name in original else "tenant-south"
        assert [r for r in user["realmRoles"] if r.startswith("tenant-")] == [tenant]
        assert identity.USERS[name] in user["realmRoles"]
        assert user["credentials"][0]["value"] == "${DEMO_" + name.upper() + "}"
