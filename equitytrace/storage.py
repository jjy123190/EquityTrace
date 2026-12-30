"""Shared project paths and JSON I/O for the server and experiments."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile


ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / 'results'


def read_result(name):
    with (RESULTS / name).open(encoding='utf8') as stream:
        return json.load(stream)


def dump(path, data):
    """Replace a result only after the complete JSON has been written."""
    stream = NamedTemporaryFile('w', encoding='utf8', dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
