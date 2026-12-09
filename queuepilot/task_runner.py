"""Child process isolates job timeout/cancellation from the worker supervisor."""

import json
import sys
from pathlib import Path

from .tasks import InvalidInput, atomic_json, process_csv


def main():
    output = Path(sys.argv[1]).resolve()
    request = json.loads((output / "request.json").read_text())
    try:
        process_csv(Path(request["input_path"]), request["operation"], request["options"], output)
        return 0
    except InvalidInput as exc:
        atomic_json(output / "failure.json", {"error": str(exc), "transient": False})
        return 2
    except Exception:
        atomic_json(
            output / "failure.json",
            {
                "error": "Temporary processing failure; inspect the local worker log.",
                "transient": True,
            },
        )
        import traceback

        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
