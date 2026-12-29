from pathlib import Path
import re


def _pinned_version(content: str, package_name: str) -> str | None:
    pattern = re.compile(rf"^{re.escape(package_name)}==([^\s;#]+)", re.MULTILINE)
    match = pattern.search(content)
    return match.group(1) if match else None


def _version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _load_requirements() -> str:
    backend_root = Path(__file__).resolve().parents[1]
    pending = [backend_root / "requirements.txt"]
    seen: set[Path] = set()
    contents: list[str] = []

    while pending:
        requirements = pending.pop()
        if requirements in seen:
            continue
        seen.add(requirements)
        content = requirements.read_text(encoding="utf-8")
        contents.append(content)
        for line in content.splitlines():
            stripped = line.strip()
            if stripped.startswith("-r "):
                pending.append(requirements.parent / stripped.removeprefix("-r ").strip())

    return "\n".join(contents)


def test_openvino_version_constraint():
    content = _load_requirements()
    openvino_lines = [line.strip() for line in content.splitlines() if line.strip().startswith("openvino")]
    assert openvino_lines, "openvino requirement missing"
    assert all(line.partition(";")[0].strip() == "openvino>=2026.4.1,<2027.0" for line in openvino_lines)


def test_cpu_onnxruntime_floor_is_consistent_across_runtime_flavors():
    backend_root = Path(__file__).resolve().parents[1]
    requirements = {
        flavor: (backend_root / f"requirements-provider-{flavor}.txt").read_text(encoding="utf-8")
        for flavor in ("cpu", "intel", "full")
    }

    assert "onnxruntime>=1.31.1" in requirements["cpu"]
    assert "onnxruntime>=1.31.1" in requirements["intel"]
    assert 'onnxruntime>=1.31.1 ; platform_machine == "aarch64"' in requirements["full"]
    assert "onnxruntime-gpu[cuda,cudnn]>=1.24.0,<1.27.0" in requirements["full"]


def test_gpu_onnxruntime_window_is_held_below_cuda_13_everywhere():
    """1.27+ means CUDA 13 userspace and a newer host driver: a 3.0 decision, not a bump.

    Both amd64 GPU images must carry the same window, and Dependabot must be told not to
    propose past it, or the next weekly PR re-opens the question with a green tick from a CI
    job that never installs this file.
    """
    backend_root = Path(__file__).resolve().parents[1]
    window = "onnxruntime-gpu[cuda,cudnn]>=1.24.0,<1.27.0"
    for flavor in ("cuda", "full"):
        content = (backend_root / f"requirements-provider-{flavor}.txt").read_text(encoding="utf-8")
        assert window in content, flavor

    dependabot = (backend_root.parent / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    pip_block = dependabot.split("- package-ecosystem: pip", 1)[1].split("- package-ecosystem:", 1)[0]
    assert '- dependency-name: "onnxruntime-gpu"' in pip_block
    assert 'versions: [">=1.27.0"]' in pip_block


def test_openvino_floor_is_consistent_across_intel_capable_flavors():
    backend_root = Path(__file__).resolve().parents[1]
    for flavor in ("intel", "full"):
        content = (backend_root / f"requirements-provider-{flavor}.txt").read_text(encoding="utf-8")
        assert "openvino>=2026.4.1,<2027.0" in content


def test_msal_pin_is_compatible_with_cryptography_pin():
    content = _load_requirements()
    cryptography_version = _pinned_version(content, "cryptography")
    msal_version = _pinned_version(content, "msal")

    assert cryptography_version, "cryptography pin missing"

    if msal_version and _version_tuple(cryptography_version) >= (44, 0, 0):
        assert _version_tuple(msal_version) >= (1, 34, 0), (
            "msal must be >=1.34.0 when cryptography is pinned to >=44; "
            "older msal releases cap cryptography below 44 and break CI installs"
        )


def test_python_version_is_the_same_in_every_image_ci_job_and_lint_target():
    """The Dockerfiles, both workflows and Ruff must name one Python minor version.

    CI installs with `setup-python` and never builds an image on a pull request, so a
    base-image bump on its own gets a green tick from an interpreter the image will not
    run. Python 3.15 was proposed that way while TensorFlow, ONNX Runtime and OpenVINO
    had no wheels for it. Holding these in step makes that bump fail here instead.
    """
    repository_root = Path(__file__).resolve().parents[2]

    def versions(relative_path: str, pattern: str) -> set[str]:
        found = set(re.findall(pattern, (repository_root / relative_path).read_text(encoding="utf-8"), re.MULTILINE))
        assert found, f"{relative_path} names no Python version"
        return found

    image_pattern = r"^FROM python:(\d+\.\d+)-slim"
    workflow_pattern = r"python-version: [\"'](\d+\.\d+)[\"']"
    named = {
        "Dockerfile": versions("Dockerfile", image_pattern),
        "backend/Dockerfile": versions("backend/Dockerfile", image_pattern),
        ".github/workflows/ci.yml": versions(".github/workflows/ci.yml", workflow_pattern),
        ".github/workflows/build-and-push.yml": versions(".github/workflows/build-and-push.yml", workflow_pattern),
        "pyproject.toml": {
            f"{major}.{minor}"
            for major, minor in re.findall(
                r'^target-version = "py(\d)(\d+)"',
                (repository_root / "pyproject.toml").read_text(encoding="utf-8"),
                re.MULTILINE,
            )
        },
    }

    assert all(len(found) == 1 for found in named.values()), named
    assert len(set.union(*named.values())) == 1, named


def test_numpy_is_capped_below_2_6_for_tensorflow_compatibility():
    """NumPy 2.6.0 made np.issubdtype a C builtin, breaking tensorflow-cpu 2.22.1 on import.

    The full and intel images inherit openvino's numpy<2.6 constraint, so CI's
    test-backend job (which installs requirements-provider-full.txt) would not
    catch a numpy 2.6 bump; cpu and cuda omit openvino and crash on boot.
    """
    backend_root = Path(__file__).resolve().parents[1]
    base_requirements = (backend_root / "requirements-base.txt").read_text(encoding="utf-8")
    assert "numpy<2.6.0" in base_requirements.splitlines()

    dependabot = (backend_root.parent / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    pip_block = dependabot.split("- package-ecosystem: pip", 1)[1].split("- package-ecosystem:", 1)[0]
    assert '- dependency-name: "numpy"' in pip_block
    assert 'versions: [">=2.6.0"]' in pip_block
