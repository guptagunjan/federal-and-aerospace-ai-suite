# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
"""The ZIP package the guides tell a user to install: where it is published, what it holds, and that `make init` works in it.

The guides say: curl -OjL <release URL>/uav-mission-apps.zip, unzip it, cd into an application folder, run `make init`.
The package is built here from the repository with the same `make uav-mission-apps` CI uses, so a change that breaks the
package (a new top-level folder, a file left out, device state or the test suite leaking in) fails the pull request.
"""

import glob
import os
import re
import shutil
import subprocess
import time
import zipfile

import pytest

from lib import docs, repo

pytestmark = [pytest.mark.package]

ROOT = repo.ROOT
ZIP_NAME = "uav-mission-apps.zip"
APPS = ("uav-vision-analytics", "uav-ground-station")
TOP_LEVEL = {"uav-mission-compute-sdk", "uav-vision-analytics", "uav-ground-station"}
URL_RE = re.compile(r"https://github\.com/[^\s)`\"']+/releases/download/[^\s)`\"']+")
EXPECTED_URL = f"https://github.com/open-edge-platform/federal-and-aerospace-ai-suite/releases/download/fedaero-latest/{ZIP_NAME}"
# Device state and developer files that must never ship.
FORBIDDEN = (
    r"(^|/)tests/",
    r"(^|/)\.env$",
    r"/ssl/",
    r"/resources/venv/",
    r"/resources/models/",
    r"/resources/ov_models/",
    r"(^|/)__pycache__/",
    r"\.pyc$",
    r"(^|/)\.pytest_cache/",
    r"(^|/)\.ruff_cache/",
    r"(^|/)\.coverage$",
    r"(^|/)\.git/",
    r"/reports/",
    r"/\.model_download_logs/",
    r"/benchmark/results/",
)


def _need(tool):
    if shutil.which(tool) is None:
        pytest.skip(f"{tool} is not installed")


def _build(dist):
    out = subprocess.run(["make", "uav-mission-apps", f"DIST_DIR={dist}"], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stdout[-1500:] + out.stderr[-1500:]
    return dist / ZIP_NAME


def _unzip(archive, target):
    _need("unzip")
    target.mkdir(parents=True, exist_ok=True)
    out = subprocess.run(["unzip", "-q", str(archive)], cwd=target, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr
    return target


def _make_init(app_dir):
    """`make init` as a user runs it, without a terminal to answer its questions."""
    return subprocess.run(["make", "init"], cwd=app_dir, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)


@pytest.fixture(scope="session")
def built_zip(tmp_path_factory):
    """The package, built once per run into a folder that does not exist yet."""
    _need("make"), _need("zip")
    if not (ROOT / "Makefile").is_file():
        pytest.skip("no top-level Makefile (not a repository checkout)")
    zip_path = _build(tmp_path_factory.mktemp("dist") / "nested" / "dist")
    assert zip_path.is_file(), f"make did not produce {zip_path}"
    return zip_path


@pytest.fixture(scope="session")
def names(built_zip):
    with zipfile.ZipFile(built_zip) as z:
        return z.namelist()


@pytest.fixture(scope="session")
def unzipped(built_zip, tmp_path_factory):
    return _unzip(built_zip, tmp_path_factory.mktemp("user home") / "install dir")  # spaces in the path on purpose


# --- the documented download -------------------------------------------------------------------------------------


def _doc_urls():
    found = {}
    for comp in repo.COMPONENTS.values():
        for md in repo.files(comp, "*.md"):
            for url in URL_RE.findall(md.read_text(errors="replace")):
                found.setdefault(url.rstrip(".,;"), set()).add(str(md.relative_to(ROOT)))
    return found


def test_the_guides_point_at_the_published_package():
    urls = _doc_urls()
    assert urls, "no guide shows how to download the package"
    assert set(urls) == {EXPECTED_URL}, f"unexpected package URLs in the guides: {sorted(set(urls) - {EXPECTED_URL})}"


def test_the_published_name_is_what_the_makefile_builds(built_zip):
    assert built_zip.name == EXPECTED_URL.rsplit("/", 1)[1]


# A proxy or the release storage answers 5xx now and then; curl retries those (not a 404) with these settings.
DOWNLOAD_ATTEMPTS = 5
RETRY_DELAY = 5


def _curl_first_bytes(url, count=4):
    """(HTTP status, first bytes) of a GET with a byte range. curl, like the guides, so the proxy and CA settings of the
    reader's machine apply; GET, not HEAD: GitHub redirects to a signed storage URL that only accepts GET."""
    _need("curl")
    out = subprocess.run(
        [
            "curl",
            "-sL",
            "-r",
            f"0-{count - 1}",
            "-o",
            "-",
            "-w",
            "\n%{http_code}",
            "--retry",
            str(DOWNLOAD_ATTEMPTS),
            "--retry-delay",
            str(RETRY_DELAY),
            "-m",
            "90",
            url,
        ],
        capture_output=True,
        timeout=600,
    )
    body, _, status = out.stdout.rpartition(b"\n")
    return int(status or 0), body


@pytest.mark.needs_network
def test_the_download_url_is_reachable():
    status, first = _curl_first_bytes(EXPECTED_URL)
    assert status in (200, 206), f"{EXPECTED_URL} -> HTTP {status}"
    assert first[:2] == b"PK", "the download is not a ZIP file"


@pytest.mark.needs_network
def test_a_wrong_release_name_is_not_found():
    """Negative: the check above is real, not a URL that answers 200 for anything."""
    status, _ = _curl_first_bytes(EXPECTED_URL.replace("fedaero-latest", "no-such-release-tag"))
    assert status == 404


GUIDES_WITH_DOWNLOAD = (
    "uav-vision-analytics/docs/user-guide/uav-vision-analytics/deploy/deploy-standalone.md",
    "uav-vision-analytics/docs/user-guide/uav-ground-station/get-started.md",
)


def _documented_install_commands(guide):
    """The shell lines of the guide's 'Download the ZIP' block, exactly as a reader copies them."""
    text = (ROOT / guide).read_text(encoding="utf-8")
    for fence in docs.fences(text):
        commands = docs.commands(fence.body)
        if any(c.startswith("curl -OjL") for c in commands):
            return commands
    return []


@pytest.mark.parametrize("guide", GUIDES_WITH_DOWNLOAD)
def test_each_guide_documents_the_download_and_the_unzip(guide):
    commands = _documented_install_commands(guide)
    assert commands[0] == f"curl -OjL {EXPECTED_URL}", commands
    assert f"unzip {ZIP_NAME}" in "\n".join(f.body for f in docs.fences((ROOT / guide).read_text(encoding="utf-8")))


@pytest.fixture(scope="session")
def run_download(tmp_path_factory):
    """Runs a documented download command in an empty folder and unzips the result; each distinct command runs once."""
    done = {}

    def run(command):
        if command not in done:
            _need("curl"), _need("unzip")
            folder = tmp_path_factory.mktemp("download")
            target = folder / ZIP_NAME
            # curl -OjL (as the guides write it) exits 0 on an HTTP error page too: retry until the body is the package.
            for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
                target.unlink(missing_ok=True)
                result = subprocess.run(command, shell=True, cwd=folder, capture_output=True, text=True, timeout=600)
                if result.returncode == 0 and zipfile.is_zipfile(target):
                    break
                time.sleep(RETRY_DELAY * attempt)
            assert result.returncode == 0, f"{command}: {result.stderr[-500:]}"
            assert zipfile.is_zipfile(target), f"{command} did not download a ZIP ({target.stat().st_size if target.exists() else 0} bytes)"
            assert target.stat().st_size > 1_000_000, "the downloaded file is too small to be the package"
            done[command] = _unzip(folder / ZIP_NAME, folder)
        return done[command]

    return run


@pytest.mark.needs_network
@pytest.mark.parametrize("guide", GUIDES_WITH_DOWNLOAD)
def test_the_documented_download_and_unzip_give_both_application_folders(guide, run_download):
    """Corner: runs the commands of the guide as written (curl -OjL, unzip) in an empty folder, with the network the reader has."""
    folder = run_download(_documented_install_commands(guide)[0])
    for app in APPS:
        assert (folder / app / "Makefile").is_file(), f"{app}/ is not in the downloaded package"


# --- what the package holds --------------------------------------------------------------------------------------


def test_the_package_is_a_valid_zip(built_zip):
    with zipfile.ZipFile(built_zip) as z:
        assert z.testzip() is None


def test_only_the_expected_top_level_folders(names):
    assert {n.split("/", 1)[0] for n in names} == TOP_LEVEL


@pytest.mark.parametrize("app", APPS)
def test_each_application_folder_is_there_and_not_empty(names, app):
    assert sum(n.startswith(app + "/") and not n.endswith("/") for n in names) > 20


@pytest.mark.parametrize("app", APPS)
@pytest.mark.parametrize("required", ["Makefile", ".env.example", "README.md"])
def test_files_a_guide_relies_on_are_in_the_package(names, app, required):
    assert any(n.startswith(f"{app}/{required}") for n in names), f"{app}/{required} is missing from the package"


def test_the_user_guides_are_in_the_package(names):
    """Both applications' guides live under uav-vision-analytics/docs/user-guide."""
    for guide in (
        "uav-vision-analytics/docs/user-guide/uav-vision-analytics/deploy/deploy-standalone.md",
        "uav-vision-analytics/docs/user-guide/uav-ground-station/get-started.md",
    ):
        assert guide in names, f"{guide} is missing from the package"


def test_the_ground_station_compose_files_are_in_the_package(names):
    for f in ("docker-compose.yml", "docker-compose-mediamtx.yml", "docker-compose-vss.yml"):
        assert f"uav-ground-station/{f}" in names


def test_the_vision_analytics_assets_are_in_the_package(names):
    for needed in (
        "uav-vision-analytics/configs/cameras-pymavlink.yaml",
        "uav-vision-analytics/scripts/mavlink_pipeline_manager.py",
        "uav-vision-analytics/docker-compose-pymavlink.yml",
        "uav-ground-station/docker-compose-mediamtx.yml",
        "uav-ground-station/backend/main.py",
        "uav-ground-station/configs/mediamtx.yml",
    ):
        assert needed in names, f"{needed} is missing from the package"


@pytest.mark.parametrize("pattern", FORBIDDEN)
def test_no_device_state_or_developer_files_in_the_package(names, pattern):
    leaked = [n for n in names if re.search(pattern, n)]
    assert not leaked, f"{pattern!r} must not ship: {leaked[:5]}"


def test_the_test_suite_stays_out_of_the_package(names):
    assert not [n for n in names if "/tests/" in n or n.endswith("pytest.ini") or n.endswith("conftest.py")]


def test_nothing_tracked_is_left_out_by_mistake(names):
    _need("git")
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--", *sorted(TOP_LEVEL)], capture_output=True)
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    tracked = {n for n in out.stdout.decode().split("\0") if n and not (ROOT / n).is_symlink()}
    tracked = {n for n in tracked if not re.search("|".join(FORBIDDEN), n)}
    missing = sorted(tracked - set(names))
    assert not missing, f"tracked files missing from the package: {missing[:10]}"


def test_a_stale_package_is_replaced_not_updated(built_zip, names, tmp_path):
    """Corner: an older package in dist/ (a re-run) is rebuilt from scratch; `zip` alone would keep its stale entries."""
    stale = tmp_path / ZIP_NAME
    shutil.copy(built_zip, stale)
    with zipfile.ZipFile(stale, "a") as z:
        z.writestr("uav-vision-analytics/stale-file-from-an-old-build.txt", "old")
    os.utime(stale, (0, 0))
    rebuilt = _build(tmp_path)
    assert sorted(zipfile.ZipFile(rebuilt).namelist()) == sorted(names)


def test_no_git_ignored_file_of_the_checkout_is_in_the_package(names):
    """Device state of a deployed checkout (.env, TLS keys, models, venv, caches, results) is git-ignored and never ships."""
    _need("git")
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "-o", "-i", "--exclude-standard", "--", *sorted(TOP_LEVEL)], capture_output=True)
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    ignored = {n for n in out.stdout.decode().split("\0") if n}
    leaked = sorted(ignored & set(names))
    assert not leaked, f"git-ignored files in the package: {leaked[:10]}"


def test_executable_scripts_stay_executable_in_the_package(built_zip):
    """make init and make pymav-up run ./scripts/*.sh directly: a lost exec bit breaks them after unzip."""
    _need("git")
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-s", "--", *sorted(TOP_LEVEL)], capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    executable = {line.split("\t", 1)[1] for line in out.stdout.splitlines() if line.startswith("100755 ")}
    with zipfile.ZipFile(built_zip) as z:
        modes = {i.filename: (i.external_attr >> 16) & 0o777 for i in z.infolist()}
    lost = sorted(n for n in executable if n in modes and not modes[n] & 0o100)
    assert executable & set(modes) and not lost, f"no exec bit in the package: {lost[:10]}"


# --- unzip and `make init`, as the guides tell a user -----------------------------------------------------------


@pytest.mark.parametrize("app", APPS)
def test_unzip_gives_the_application_folders(unzipped, app):
    assert (unzipped / app / "Makefile").is_file()


@pytest.mark.parametrize("app", APPS)
def test_documented_make_targets_resolve_in_the_unzipped_tree(unzipped, app):
    """`make -n` parses the Makefile and its includes without running anything."""
    wanted = ["init", "up"] if app == "uav-ground-station" else ["init", "pymav-up", "model"]
    for target in wanted:
        out = subprocess.run(["make", "-n", target], cwd=unzipped / app, capture_output=True, text=True, timeout=60)
        assert out.returncode == 0, f"make -n {target} in {app}: {out.stderr[-500:]}"


@pytest.mark.parametrize("app,key", [("uav-vision-analytics", "HOST_IP"), ("uav-ground-station", "VIZ_HOST_IP")])
def test_make_init_creates_the_env_file(unzipped, app, key):
    _need("make")
    app_dir = unzipped / app
    env = app_dir / ".env"
    env.unlink(missing_ok=True)
    out = _make_init(app_dir)
    assert out.returncode == 0, out.stdout[-800:] + out.stderr[-800:]
    assert env.is_file(), "make init did not create .env"
    values = dict(row.split("=", 1) for row in env.read_text().splitlines() if "=" in row and not row.lstrip().startswith("#"))
    assert re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", values.get(key, "")), f"{key} is not an IPv4 address: {values.get(key)!r}"
    example = app_dir / ".env.example"
    example_keys = {row.split("=", 1)[0] for row in example.read_text().splitlines() if "=" in row and not row.lstrip().startswith("#")}
    assert example_keys <= set(values), f"keys of .env.example missing from .env: {sorted(example_keys - set(values))[:5]}"


@pytest.mark.parametrize("app", APPS)
def test_make_init_keeps_an_existing_env(unzipped, app):
    """Corner: running it again (or after the user edited .env) must not overwrite the user's settings."""
    env = unzipped / app / ".env"
    if not env.is_file():
        _make_init(unzipped / app)
    env.write_text(env.read_text() + "\nUSER_MARKER=keep-me\n")
    out = _make_init(unzipped / app)
    assert out.returncode == 0, out.stderr[-500:]
    assert "USER_MARKER=keep-me" in env.read_text()


@pytest.mark.parametrize("app", APPS)
def test_make_init_maps_exactly_the_devices_the_host_has(unzipped, app):
    """A GPU or NPU node of the host is mapped; a host without one gets /dev/null, so compose starts on a CPU-only host."""
    env = unzipped / app / ".env"
    if not env.is_file():
        assert _make_init(unzipped / app).returncode == 0
    values = repo.env_keys(env)
    has_gpu = bool(glob.glob("/dev/dri/card*")) and bool(glob.glob("/dev/dri/renderD*"))
    has_npu = bool(glob.glob("/dev/accel/accel*"))
    for key, present, pattern in (
        ("GPU_DEVICE", has_gpu, "/dev/dri/card"),
        ("GPU_RENDER_DEVICE", has_gpu, "/dev/dri/renderD"),
        ("NPU_DEVICE", has_npu, "/dev/accel/accel"),
    ):
        value = values.get(key, "")
        if present:
            assert value.startswith(pattern) and os.path.exists(value), f"{key}={value!r} although the host has {pattern}*"
        else:
            assert value == "/dev/null", f"{key}={value!r} on a host without {pattern}*"


def test_the_unzipped_tree_needs_nothing_from_the_repository(unzipped):
    """The compose files of both applications only name folders that exist inside the package (build contexts, mounts)."""
    import yaml

    problems = []
    for app in APPS:
        for compose in (unzipped / app).glob("docker-compose*.yml"):
            for name, svc in (yaml.safe_load(compose.read_text()).get("services") or {}).items():
                build = svc.get("build")
                ctx = build if isinstance(build, str) else (build or {}).get("context")
                if ctx and not (compose.parent / ctx).resolve().exists():
                    problems.append(f"{app}/{compose.name}:{name} build context {ctx}")
    assert not problems, problems
