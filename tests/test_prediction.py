import pytest

from queuepilot.benchmark import replay
from queuepilot.prediction import Predictor, features, train


def test_grouped_split_and_baseline(tmp_path):
    samples = [
        {
            "input_hash": str(i),
            "input_bytes": 1000 * (i + 1),
            "columns_count": 3,
            "operation": operation,
            "trim": False,
            "deduplicate": False,
            "duration_seconds": (i + 1) / 10,
        }
        for i in range(20)
        for operation in ("profile", "clean")
    ]
    artifact, training, test, _, _ = train(samples)
    assert not {s["input_hash"] for s in training} & {s["input_hash"] for s in test}
    assert artifact["metrics"]["group_overlap"] == 0
    predictor = Predictor(tmp_path)
    assert predictor.predict(samples[0])[1] == "cold_start_default"
    assert predictor.predict(samples[0], samples)[1] == "operation_median"
    predictor.save(artifact)
    assert predictor.predict(samples[0])[1] == "random_forest"
    changed = dict(samples[0], duration_seconds=999)
    assert features(samples[0]) == features(changed)
    with pytest.raises(ValueError):
        train(samples[:4])


def test_simulation_matches_hand_calculated_fifo_and_shortest():
    jobs = [{"duration_seconds": x} for x in [10, 1, 1]]
    fifo = replay(jobs, [10, 1, 1], "fifo", workers=1, seed=5)
    shortest = replay(jobs, [10, 1, 1], "shortest", workers=1, seed=5)
    assert fifo["mean_wait_seconds"] == pytest.approx(7)
    assert shortest["mean_wait_seconds"] == pytest.approx(1)
    assert fifo["throughput_jobs_per_second"] == pytest.approx(3 / 12)


def test_simulation_ageing_is_exercised_with_long_waits():
    jobs = [{"duration_seconds": 100}] + [{"duration_seconds": 10} for _ in range(20)]
    predictions = [100] + [10] * 20
    aged = replay(jobs, predictions, "ageing", workers=1, seed=5)
    shortest = replay(jobs, predictions, "shortest", workers=1, seed=5)
    assert aged["max_wait_seconds"] != shortest["max_wait_seconds"]
