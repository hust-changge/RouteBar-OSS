"""In-memory fixture for isolated transaction tests. Never packaged."""
import json
from unittest.mock import patch
import vault


def fake_vault(case):
    saved = {}

    def seal(obj, purpose):
        token = str(len(saved))
        saved[token] = (purpose, json.dumps(obj))
        return {"fixture": token}

    def unseal(obj, purpose):
        key, data = saved[obj["fixture"]]
        if purpose != key:
            raise ValueError
        return json.loads(data)

    mock = patch.multiple(vault, seal=seal, open_sealed=unseal, available=lambda: True,
                          is_sealed=lambda obj: isinstance(obj, dict) and "fixture" in obj)
    mock.start()
    case.addCleanup(mock.stop)
