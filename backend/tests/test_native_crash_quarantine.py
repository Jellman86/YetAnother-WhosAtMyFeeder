import json
import signal
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.native_crash_quarantine import NativeCrashQuarantine, NativeCrashQuarantinedError, artifact_digest


def test_native_crash_survives_new_policy_instance_and_blocks_only_same_profile(tmp_path):
    profile = {"model": "birds/eu", "provider": "intel_gpu", "runtime": "test-runtime"}
    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    assert policy.guard() == profile
    assert policy.record(profile, -signal.SIGSEGV)
    with pytest.raises(NativeCrashQuarantinedError):
        NativeCrashQuarantine(lambda: profile, root=tmp_path).guard()
    for change in ({"provider": "intel_npu"}, {"model": "birds/na"}, {"runtime": "new-runtime"}):
        assert NativeCrashQuarantine(lambda: profile | change, root=tmp_path).guard() == profile | change


@pytest.mark.parametrize("exit_code", [None, 0, 1, -signal.SIGTERM, -9])
def test_normal_errors_shutdown_and_oom_signals_do_not_claim_native_crashes(tmp_path, exit_code):
    policy = NativeCrashQuarantine(lambda: {"model": "bird"}, root=tmp_path)
    assert not policy.record(policy.guard(), exit_code)
    assert not list(tmp_path.glob("*.json"))


def test_concurrent_incident_writers_keep_both_retirement_and_crash_evidence(tmp_path):
    # Workers sharing one launch profile can record a retirement and a
    # native abort at the same time; the merge must be one transaction,
    # or whichever writer finishes last silently drops the other cause.
    import threading

    profile = {"model": "bird", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    barrier = threading.Barrier(3)

    def retire():
        barrier.wait()
        for _ in range(15):
            policy.record_retirement(profile, "CL_OUT_OF_RESOURCES", "clFlush failed")

    def crash():
        barrier.wait()
        for _ in range(15):
            policy.record(profile, -signal.SIGABRT)

    threads = [threading.Thread(target=retire), threading.Thread(target=crash)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join()

    evidence = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert evidence["retirement"]["error_code"] == "CL_OUT_OF_RESOURCES"
    assert evidence["exit_code"] == -signal.SIGABRT


def test_remembering_a_retirement_never_waits_on_evidence_persistence(tmp_path):
    # remember_retirement() runs on the supervisor's event loop; if it
    # shared the persistence lock, a slow fsync in a writer thread would
    # stall the loop (deadlines, watchdog, API) behind disk I/O.
    profile = {"model": "bird", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)

    policy._persist_lock.acquire()
    try:
        started = time.monotonic()
        assert policy.remember_retirement(profile) is True
        assert time.monotonic() - started < 0.5
    finally:
        policy._persist_lock.release()


def test_corrupt_record_does_not_silently_unblock_the_profile(tmp_path):
    policy = NativeCrashQuarantine(lambda: {"model": "bird"}, root=tmp_path)
    profile = policy.guard()
    policy.record(profile, -signal.SIGABRT)
    path = next(tmp_path.glob("*.json"))
    path.write_text("broken json")
    with pytest.raises(NativeCrashQuarantinedError):
        NativeCrashQuarantine(lambda: profile, root=tmp_path).guard()


def test_persistence_failure_still_blocks_current_supervisor(tmp_path, monkeypatch):
    policy = NativeCrashQuarantine(lambda: {"model": "bird"}, root=tmp_path)
    profile = policy.guard()
    monkeypatch.setattr(policy, "_persist", lambda *a: (_ for _ in ()).throw(OSError("read-only")))
    assert policy.record(profile, -signal.SIGSEGV)
    with pytest.raises(NativeCrashQuarantinedError):
        policy.guard()


def test_evidence_contains_only_profile_and_signal_not_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_PRIVATE_TOKEN", "must-not-appear")
    policy = NativeCrashQuarantine(lambda: {"model": "bird"}, root=tmp_path)
    policy.record(policy.guard(), -signal.SIGSEGV)
    content = next(tmp_path.glob("*.json")).read_text()
    assert "must-not-appear" not in content
    assert json.loads(content)["exit_code"] == -signal.SIGSEGV


def test_artifact_identity_changes_with_weights_not_path_or_timestamp(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    first.write_bytes(b"weights")
    second.write_bytes(b"weights")
    assert artifact_digest(str(first)) == artifact_digest(str(second))
    first.write_bytes(b"updated")
    assert artifact_digest(str(first)) != artifact_digest(str(second))
    assert artifact_digest(str(tmp_path / "missing")) is None


@pytest.mark.parametrize("replacement", [False, True])
def test_artifact_digest_does_not_reuse_coarse_timestamps_for_changed_weights(tmp_path, monkeypatch, replacement):
    path = tmp_path / "model.onnx"
    path.write_bytes(b"weights")
    timestamp = time.time_ns() if not replacement else time.time_ns() - 10_000_000_000
    original_stat = Path.stat

    def coarse_stat(candidate, *args, **kwargs):
        stat = original_stat(candidate, *args, **kwargs)
        if candidate != path:
            return stat
        return SimpleNamespace(
            st_mode=stat.st_mode,
            st_size=stat.st_size,
            st_mtime_ns=timestamp,
            st_ctime_ns=timestamp,
            st_ino=stat.st_ino,
            st_dev=stat.st_dev,
        )

    monkeypatch.setattr(Path, "stat", coarse_stat)
    before = artifact_digest(str(path))
    if replacement:
        updated = tmp_path / "updated"
        updated.write_bytes(b"updated")
        updated.replace(path)
    else:
        path.write_bytes(b"updated")

    assert artifact_digest(str(path)) != before


def test_memory_quarantine_precedes_persistence(tmp_path):
    policy = NativeCrashQuarantine(lambda: {"model": "bird"}, root=tmp_path)
    assert policy.remember(policy.guard(), -signal.SIGSEGV)
    assert not list(tmp_path.iterdir())
    with pytest.raises(NativeCrashQuarantinedError):
        policy.guard()


def test_native_signal_is_batched_as_sanitized_deduplicated_health_telemetry(tmp_path, monkeypatch):
    from app.services import error_diagnostics
    from app.services.telemetry_service import build_health_issue_report

    history = error_diagnostics.ErrorDiagnosticsHistory()
    monkeypatch.setattr(error_diagnostics, "error_diagnostics_history", history)
    profile = {"model_id": "only-model", "provider": "intel_gpu", "private_path": "secret"}
    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    for _ in range(3):
        policy.record(profile, -signal.SIGSEGV)
    report = build_health_issue_report(
        installation_id="test", app_version="test", diagnostics_snapshot=history.snapshot()
    )
    assert len(report["issues"]) == 1
    assert report["issues"][0]["count"] == 1
    assert report["issues"][0]["sample_context"]["error_type"] == "SIGSEGV"
    assert report["issues"][0]["sample_context"]["configured_provider"] == "intel_gpu"
    assert "active_provider" not in report["issues"][0]["sample_context"]
    assert "secret" not in json.dumps(report)


@pytest.mark.parametrize("exit_code", [0xC0000005, -1073741819])
def test_windows_native_fault_blocks_the_exact_profile_and_reports_its_status(tmp_path, monkeypatch, exit_code):
    import app.services.native_crash_quarantine as module
    from app.services import error_diagnostics

    monkeypatch.setattr(module.sys, "platform", "win32")
    history = error_diagnostics.ErrorDiagnosticsHistory()
    monkeypatch.setattr(error_diagnostics, "error_diagnostics_history", history)
    profile = {"model_id": "bird", "provider": "cuda"}
    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    assert policy.record(profile, exit_code)
    with pytest.raises(NativeCrashQuarantinedError):
        NativeCrashQuarantine(lambda: profile, root=tmp_path).guard()
    assert "STATUS_ACCESS_VIOLATION" in json.dumps(history.snapshot())


@pytest.mark.parametrize("exit_code", [1, 0xC000013A, 0xC0000017, 0xDEADBEEF])
def test_windows_normal_shutdown_oom_and_unknown_status_do_not_claim_native_faults(tmp_path, monkeypatch, exit_code):
    import app.services.native_crash_quarantine as module

    monkeypatch.setattr(module.sys, "platform", "win32")
    policy = NativeCrashQuarantine(lambda: {"model_id": "bird"}, root=tmp_path)
    assert not policy.record(policy.guard(), exit_code)


def test_settled_unchanged_weights_reuse_the_hash_cache(tmp_path, monkeypatch):
    from unittest.mock import Mock
    import app.services.native_crash_quarantine as module

    path = tmp_path / "settled.onnx"
    path.write_bytes(b"weights")
    monkeypatch.setattr(module, "time", SimpleNamespace(time_ns=lambda: time.time_ns() + 3_000_000_000))
    hashing = Mock(wraps=module._hash_artifact_file)
    monkeypatch.setattr(module, "_hash_artifact_file", hashing)
    digests = [artifact_digest(str(path)) for _ in range(10)]
    assert len(set(digests)) == 1
    hashing.assert_called_once_with(path)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows NTSTATUS exit-code handling")
def test_native_windows_synthetic_fault_exit_is_retained_and_blocks_restart(tmp_path):
    import subprocess
    from app.utils.python_subprocess import python_subprocess_launch

    executable, environment = python_subprocess_launch()
    # A synthetic status exercises supervision without causing a driver fault.
    child = subprocess.run(
        [executable, "-c", "import ctypes;ctypes.windll.kernel32.ExitProcess(0xC0000005)"],
        env=environment,
        timeout=5,
    )
    assert child.returncode == 0xC0000005
    profile = {"model_id": "synthetic", "provider": "cuda"}
    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    assert policy.record(profile, child.returncode)
    with pytest.raises(NativeCrashQuarantinedError):
        NativeCrashQuarantine(lambda: profile, root=tmp_path).guard()


def test_driver_identity_upgrade_preserves_legacy_quarantine_and_crash_file(tmp_path):
    legacy = {"model_id": "bird", "provider": "intel_gpu", "runtime_signature": "old-runtime"}
    NativeCrashQuarantine(lambda: legacy, root=tmp_path).record(legacy, -signal.SIGSEGV)
    path = next(tmp_path.glob("*.json"))
    evidence = path.read_bytes()
    upgraded = legacy | {"runtime_signature": "bound-driver-runtime", "legacy_runtime_signature": "old-runtime"}

    with pytest.raises(NativeCrashQuarantinedError):
        NativeCrashQuarantine(lambda: upgraded, root=tmp_path).guard()
    assert path.read_bytes() == evidence
    assert len(list(tmp_path.glob("*.json"))) == 1
    changed_model = upgraded | {"model_id": "other"}
    assert NativeCrashQuarantine(lambda: changed_model, root=tmp_path).guard() == changed_model


def test_legacy_runtime_alias_does_not_change_new_profile_quarantine_key(tmp_path):
    profile = {"model_id": "bird", "provider": "intel_gpu", "runtime_signature": "bound-driver-runtime"}
    aliased = profile | {"legacy_runtime_signature": "old-runtime"}
    policy = NativeCrashQuarantine(lambda: aliased, root=tmp_path)
    policy.record_retirement(aliased, "CL_OUT_OF_RESOURCES", "device failure")

    with pytest.raises(NativeCrashQuarantinedError):
        NativeCrashQuarantine(lambda: profile, root=tmp_path).guard()
    assert NativeCrashQuarantine(lambda: profile | {"runtime_signature": "other-driver"}, root=tmp_path).guard()


def test_classifier_launch_profile_keeps_pre_upgrade_crash_blocked(tmp_path, monkeypatch):
    from app.config import settings
    from app.services.classifier_service import ClassifierService

    model = tmp_path / "bird.onnx"
    model.write_bytes(b"fixture model identity only; never loaded")
    service = ClassifierService.__new__(ClassifierService)
    service._resolve_active_bird_model_spec = lambda: {
        "model_id": "bird",
        "model_path": str(model),
        "runtime": "onnx",
    }
    monkeypatch.setattr(settings.classification, "inference_provider", "intel_gpu")
    current = service._native_launch_profile()
    legacy = dict(current)
    legacy["runtime_signature"] = legacy.pop("legacy_runtime_signature")
    evidence_root = tmp_path / "incidents"
    NativeCrashQuarantine(lambda: legacy, root=evidence_root).record(legacy, -signal.SIGABRT)

    with pytest.raises(NativeCrashQuarantinedError):
        NativeCrashQuarantine(service._native_launch_profile, root=evidence_root).guard()


def _approved(policy, profile):
    assert policy.release_after_revalidation(profile, policy.capture_revalidation(profile))
    assert policy.save_approval(profile) == "saved"


def test_a_passed_owner_check_survives_restarts_until_the_profile_crashes_again(tmp_path):
    profile = {"model": "birds/eu", "provider": "intel_gpu", "runtime": "test-runtime"}
    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    policy.record(profile, -signal.SIGSEGV)
    _approved(policy, profile)

    for _restart in range(3):
        assert NativeCrashQuarantine(lambda: profile, root=tmp_path).guard() == profile

    restarted = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    restarted.guard()
    restarted.record(profile, -signal.SIGSEGV)
    for blocked in (restarted, NativeCrashQuarantine(lambda: profile, root=tmp_path)):
        with pytest.raises(NativeCrashQuarantinedError):
            blocked.guard()


def test_a_saved_approval_covers_only_the_checked_profile_and_never_the_api_process(tmp_path):
    profile = {"model": "birds/eu", "provider": "intel_gpu", "auxiliary_artifacts": "one"}
    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    policy.record(profile, -signal.SIGSEGV)
    _approved(policy, profile)

    restarted = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    with pytest.raises(NativeCrashQuarantinedError):
        restarted.guard(profile | {"auxiliary_artifacts": "two"})
    with pytest.raises(NativeCrashQuarantinedError):
        restarted.guard_in_process()
    assert restarted.guard() == profile


def test_a_new_crash_blocks_even_when_its_record_or_the_approval_cannot_be_changed(tmp_path, monkeypatch):
    profile = {"model": "birds/eu", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    policy.record(profile, -signal.SIGSEGV)
    _approved(policy, profile)
    monkeypatch.setattr(policy, "_persist_incident", lambda *args: None)

    policy.record(profile, -signal.SIGSEGV)

    with pytest.raises(NativeCrashQuarantinedError):
        policy.guard()


@pytest.mark.parametrize("damage", [b"", b"[]", b"{", b'{"evidence": {}}'])
def test_a_damaged_approval_approves_nothing(tmp_path, damage):
    profile = {"model": "birds/eu", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    policy.record(profile, -signal.SIGSEGV)
    _approved(policy, profile)
    next((tmp_path / "approvals").iterdir()).write_bytes(damage)

    with pytest.raises(NativeCrashQuarantinedError):
        NativeCrashQuarantine(lambda: profile, root=tmp_path).guard()


def test_a_withdrawn_approval_stays_withdrawn_after_a_restart(tmp_path):
    profile = {"model": "birds/eu", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    policy.record(profile, -signal.SIGSEGV)
    _approved(policy, profile)

    policy.revoke_revalidation(profile)

    with pytest.raises(NativeCrashQuarantinedError):
        NativeCrashQuarantine(lambda: profile, root=tmp_path).guard()


def test_an_approval_saved_while_the_gpu_crashes_again_does_not_cover_the_new_crash(tmp_path, monkeypatch):
    profile = {"model": "birds/eu", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    policy.record(profile, -signal.SIGSEGV)
    assert policy.release_after_revalidation(profile, policy.capture_revalidation(profile))
    held = policy.worker_approval

    def approved_then_crashed(value):
        approval = held(value)
        monkeypatch.setattr(policy, "worker_approval", held)
        # Another process sharing /config, so this one still believes in its approval.
        NativeCrashQuarantine(lambda: profile, root=tmp_path).record(profile, -signal.SIGBUS)
        return approval

    monkeypatch.setattr(policy, "worker_approval", approved_then_crashed)

    assert policy.save_approval(profile) == "withdrawn"
    with pytest.raises(NativeCrashQuarantinedError):
        NativeCrashQuarantine(lambda: profile, root=tmp_path).guard()


def test_a_crash_while_a_restarted_process_reads_the_approval_still_blocks_it(tmp_path, monkeypatch):
    profile = {"model": "birds/eu", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    policy.record(profile, -signal.SIGSEGV)
    _approved(policy, profile)
    restarted = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    snapshot = restarted._incident_snapshot

    def crashed_elsewhere_first(*args):
        monkeypatch.setattr(restarted, "_incident_snapshot", snapshot)
        NativeCrashQuarantine(lambda: profile, root=tmp_path).record(profile, -signal.SIGBUS)
        return snapshot(*args)

    monkeypatch.setattr(restarted, "_incident_snapshot", crashed_elsewhere_first)

    for _ in range(2):
        with pytest.raises(NativeCrashQuarantinedError):
            restarted.guard()


def test_an_approval_that_could_not_be_written_is_told_apart_from_one_a_crash_withdrew(tmp_path, monkeypatch):
    import app.services.native_crash_quarantine as module

    profile = {"model": "birds/eu", "provider": "intel_gpu"}
    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    policy.record(profile, -signal.SIGSEGV)
    assert policy.release_after_revalidation(profile, policy.capture_revalidation(profile))

    with monkeypatch.context() as patch:
        patch.setattr(module, "_write_json", lambda *args: (_ for _ in ()).throw(OSError("read-only")))
        assert policy.save_approval(profile) == "not_written"

    policy.record(profile, -signal.SIGBUS)
    assert policy.save_approval(profile) == "withdrawn"


def _strip_clean_shutdown(root):
    """What a version before the clean shutdown (#1306) wrote."""
    for path in root.glob("*.json"):
        record = json.loads(path.read_text())
        record.pop("clean_shutdown")
        path.write_text(json.dumps(record))


def test_an_abort_left_by_an_older_versions_shutdown_no_longer_keeps_the_gpu_off(tmp_path):
    from app.services.native_crash_quarantine import set_aside_shutdown_aborts

    profile = {"model": "birds/eu", "provider": "intel_gpu"}
    NativeCrashQuarantine(lambda: profile, root=tmp_path).record(profile, -signal.SIGABRT)
    _strip_clean_shutdown(tmp_path)
    saved = {path.name: path.read_bytes() for path in tmp_path.glob("*.json")}

    assert set_aside_shutdown_aborts(tmp_path) == len(saved)

    policy = NativeCrashQuarantine(lambda: profile, root=tmp_path)
    assert policy.guard() == profile
    kept = tmp_path / "set-aside-shutdown-aborts"
    assert {path.name: path.read_bytes() for path in kept.iterdir()} == saved
    # A real fault is saved again, and this version's records are never set aside.
    policy.record(profile, -signal.SIGABRT)
    assert set_aside_shutdown_aborts(tmp_path) == 0
    with pytest.raises(NativeCrashQuarantinedError):
        NativeCrashQuarantine(lambda: profile, root=tmp_path).guard()


def test_other_crash_records_are_never_set_aside(tmp_path):
    from app.services.native_crash_quarantine import set_aside_shutdown_aborts

    segfault, retired = {"model": "a"}, {"model": "b"}
    policy = NativeCrashQuarantine(lambda: segfault, root=tmp_path)
    policy.record(segfault, -signal.SIGSEGV)
    policy.record(retired, -signal.SIGABRT)
    policy.record_retirement(retired, "CL_OUT_OF_RESOURCES", "clFlush failed")
    _strip_clean_shutdown(tmp_path)
    (tmp_path / f"{'0' * 64}.json").write_text("not json")
    before = sorted(path.name for path in tmp_path.glob("*.json"))

    assert set_aside_shutdown_aborts(tmp_path) == 0
    assert set_aside_shutdown_aborts(tmp_path / "missing") == 0
    assert sorted(path.name for path in tmp_path.glob("*.json")) == before
