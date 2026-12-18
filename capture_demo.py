"""Generate public examples using an isolated action log and synthetic callers."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from main import create_app
from service import ROOT, load


def capture():
    examples = []
    with TemporaryDirectory() as folder:
        with TestClient(create_app(Path(folder) / "actions.jsonl")) as client:
            for sample in load("sample_calls"):
                name = sample["tool"]
                request = sample["request"]
                path = "/tools/" + name
                refused = None
                if name == "reschedule_session":
                    other = {**request, "caller_id": "P001"}
                    refused = client.post(path, json=other).json()
                    assert refused["error"]["code"] == "forbidden"
                result = client.post(path, json=request).json()
                assert result["ok"]
                examples.append(
                    {
                        "name": name,
                        "request": request,
                        "response": result,
                        "refused": refused,
                    }
                )
    return examples


if __name__ == "__main__":
    destination = ROOT / "docs" / "examples.json"
    destination.write_text(json.dumps(capture(), indent=2) + "\n", encoding="utf8")
