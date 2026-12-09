"""Explicit, dry-run-first cleanup of completed user jobs only."""

import shutil


def prune(store, days=7, apply=False):
    if days < 0:
        raise ValueError("Days must be nonnegative.")
    root = store.settings.root.resolve()
    with store.connect() as db:
        rows = db.execute(
            "SELECT id,input_path FROM jobs WHERE state IN ('succeeded','failed','cancelled') AND completed_at < clock_timestamp()-make_interval(days=>%s) FOR UPDATE SKIP LOCKED",
            (days,),
        ).fetchall()
        if not apply:
            return {"dry_run": True, "eligible_jobs": len(rows), "older_than_days": days}
        for row in rows:
            identifier = str(row["id"])
            path = (root / "inputs" / f"{identifier}.csv").resolve()
            directory = (root / "attempts" / identifier).resolve()
            if not path.is_relative_to(root / "inputs") or not directory.is_relative_to(
                root / "attempts"
            ):
                raise RuntimeError("Cleanup target escaped the local data directory.")
            # Paths are derived from DB UUIDs, never from user-supplied filenames.
            if path.exists():
                path.unlink()
            if directory.exists():
                shutil.rmtree(directory)
            db.execute("DELETE FROM runtime_samples WHERE job_id=%s", (row["id"],))
            db.execute("DELETE FROM attempts WHERE job_id=%s", (row["id"],))
            db.execute("DELETE FROM jobs WHERE id=%s", (row["id"],))
    return {"dry_run": False, "removed_jobs": len(rows), "older_than_days": days}
