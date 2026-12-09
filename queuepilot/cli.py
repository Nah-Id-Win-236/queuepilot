import argparse
import json
import os
from pathlib import Path

from .config import Settings


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="queuepilot", description="Local CSV job processing. No paid services."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init", help="Create a dedicated local PostgreSQL database")
    init.add_argument("--pg-bin", required=True, type=Path)
    sub.add_parser("start", help="Start database, API and two workers; open browser")
    sub.add_parser("stop", help="Stop only recorded QueuePilot processes and its database")
    sub.add_parser("doctor")
    sub.add_parser("serve")
    worker = sub.add_parser("worker")
    worker.add_argument("--once", action="store_true")
    bench = sub.add_parser("benchmark")
    bench.add_argument("--files", type=int, default=60)
    bench.add_argument("--output", type=Path, default=Path("examples/evaluation.json"))
    sub.add_parser("train")
    cleanup = sub.add_parser(
        "prune", help="Preview removal of old completed jobs; --apply removes them"
    )
    cleanup.add_argument("--older-than-days", type=int, default=7)
    cleanup.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    root = Path(os.environ.get("QUEUEPILOT_HOME", ".local")).resolve()
    if args.command == "init":
        from .local import initialize

        initialize(args.pg_bin, root)
        print(
            "Dedicated local PostgreSQL ready on 127.0.0.1:5433. No Windows service was installed."
        )
        return 0
    settings = Settings.load()
    from .db import Store

    store = Store(settings)
    if args.command == "start":
        from .local import launch

        launch(root)
        print("QueuePilot ready at http://127.0.0.1:8770")
    elif args.command == "stop":
        from .local import stop_processes

        stop_processes(root)
    elif args.command == "serve":
        import uvicorn

        uvicorn.run("queuepilot.app:app", host="127.0.0.1", port=8770)
    elif args.command == "worker":
        from .worker import Worker

        store.initialize()
        process = Worker(settings)
        process.run_one() if args.once else process.run()
    elif args.command == "doctor":
        store.initialize()
        print(
            json.dumps(
                {
                    "database": "reachable",
                    "policy": store.policy(),
                    "workers": len([w for w in store.workers() if w["alive"]]),
                    "local_data": str(settings.root),
                    "paid_services": False,
                },
                indent=2,
            )
        )
    elif args.command == "train":
        from .prediction import Predictor, train

        artifact, *_ = train(store.samples())
        Predictor(root).save(artifact)
        print(json.dumps(artifact["metrics"], indent=2))
    elif args.command == "prune":
        from .maintenance import prune

        print(json.dumps(prune(store, args.older_than_days, args.apply), indent=2))
    elif args.command == "benchmark":
        from .benchmark import benchmark

        report = benchmark(settings, args.files)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n")
        (root / "evaluation.json").write_text(json.dumps(report, indent=2))
        print(
            json.dumps(
                {k: v for k, v in report.items() if k not in {"samples", "replays", "live"}},
                indent=2,
            )
        )
    return 0
