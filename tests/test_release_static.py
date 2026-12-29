"""ha-deploy's release mode, checked without Alpine, the deployer, or a network.

deploy/app.toml is the manifest, deploy/build.sh builds one release, and deploy/stubs.initd is the init script. The real
adopt, deploy, and rollback run in deploy/rehearse.sh (the CI `release` job); these tests keep the three files, the
installer, and /healthz in step."""
import base64
import io
import os
import re
import shutil
import sqlite3
import subprocess
import tarfile
import tomllib

import pytest

import app as stubs
import settings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHA = "0123456789abcdef0123456789abcdef01234567"
# In the installer's payload but not in a release: what the installer itself uses, and reading matter.
INSTALLER_ONLY = {"README.md", ".env.example", "ops", "deploy", "COMMIT"}


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


MANIFEST = tomllib.loads(_read("deploy/app.toml"))


def _files(top):
    return {os.path.relpath(os.path.join(d, f), top) for d, _, names in os.walk(top) for f in names
            if "__pycache__" not in d}


@pytest.fixture
def release(tmp_path):
    """One release, built as ha-deploy builds it: nothing in the environment but these four."""
    out = tmp_path / "out"
    out.mkdir()
    subprocess.run(["sh", "deploy/build.sh"], cwd=ROOT, check=True,
                   env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "HADEPLOY_OUT": str(out), "HADEPLOY_SHA": SHA})
    return out


# ---------------------------------------------------------------- the manifest
def test_manifest_meets_the_contract():
    """The rules of docs/contract.md that need no host; `ha-deploy manifest-check` runs in the rehearsal."""
    required = {"schema", "service_user", "services", "init_scripts", "data_dirs", "build"}
    optional = {"apk_packages", "snapshot_exclude", "migrate", "cron", "health_timeout_s", "ignore_paths"}
    assert required <= set(MANIFEST) <= required | optional
    assert MANIFEST["schema"] == 1 and type(MANIFEST["schema"]) is int
    assert set(MANIFEST["init_scripts"]) == set(MANIFEST["services"])
    assert 5 <= MANIFEST["health_timeout_s"] <= 600
    for path in [*MANIFEST["init_scripts"].values(), *MANIFEST["ignore_paths"], MANIFEST["build"][1]]:
        assert not path.startswith("/") and os.path.normpath(path) == path and ".." not in path.split("/"), path
        assert os.path.exists(os.path.join(ROOT, path)), path


def test_manifest_names_the_app_only():
    assert MANIFEST["service_user"] == "stubs" and MANIFEST["services"] == ["stubs"]  # stubs-mcp has its own user
    assert MANIFEST["init_scripts"] == {"stubs": "deploy/stubs.initd"}
    assert MANIFEST["data_dirs"] == ["/var/lib/stubs"]
    assert "snapshot_exclude" not in MANIFEST  # images/ is uploads: nothing can make them again
    assert MANIFEST["build"] == ["sh", "deploy/build.sh"]
    assert "migrate" not in MANIFEST           # the app migrates its schema at start
    assert "cron" not in MANIFEST              # both jobs need root


def test_manifest_packages_are_the_ones_the_installer_installs_for_the_app():
    line = next(x for x in _read("installer/setup-head.sh").splitlines() if x.startswith("apk add --no-cache "))
    assert MANIFEST["apk_packages"] == line.split(">", 1)[0].split()[3:]


def test_ignored_paths_are_not_in_a_release(release):
    shipped = set(os.listdir(release))
    for path in MANIFEST["ignore_paths"]:
        assert path.split("/")[0] not in shipped, path
    assert not {"deploy", "deploy/build.sh", "deploy/stubs.initd"} & set(MANIFEST["ignore_paths"])


# ---------------------------------------------------------------- the build
def test_release_holds_the_app_and_nothing_the_deployer_writes(release):
    modules = {f for f in os.listdir(ROOT) if f.endswith(".py")}
    assert set(os.listdir(release)) == modules | {"static", "requirements-mcp.txt"}  # so no COMMIT, .ha-deploy or venv
    assert not [p for p in release.rglob("*") if p.is_symlink()]


def test_build_needs_an_output_directory(tmp_path):
    r = subprocess.run(["sh", "deploy/build.sh"], cwd=ROOT, capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    assert r.returncode != 0 and "HADEPLOY_OUT" in r.stderr


def _git(tree, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
                   cwd=tree, check=True, capture_output=True)


@pytest.fixture
def checkout(tmp_path):
    """A committed copy of what the installer is built from, with one more module than the repo has."""
    tree = tmp_path / "checkout"
    tree.mkdir()
    for name in os.listdir(ROOT):
        if name.endswith(".py") or name in {"README.md", ".env.example", ".gitignore", "requirements-mcp.txt"}:
            shutil.copy(os.path.join(ROOT, name), tree)
    for name in ("static", "ops", "installer", "deploy"):
        shutil.copytree(os.path.join(ROOT, name), tree / name)
    (tree / "brandnew.py").write_text("NEW = True\n")
    _git(tree, "init", "-q")
    _git(tree, "remote", "add", "origin", "https://token" + "@github.com/example/stubs.git")
    _git(tree, "add", "-A")
    _git(tree, "commit", "-q", "-m", "fixture")
    return tree


def _payload(tree):
    """(the unpacked payload's file names, its COMMIT or None, what the build said on stderr)"""
    r = subprocess.run(["sh", "installer/build.sh"], cwd=tree, check=True, capture_output=True, text=True)
    raw = base64.b64decode((tree / "dist" / "setup-stubs.sh").read_text().split("\n__PAYLOAD_BELOW__\n", 1)[1])
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        names = {m.name.removeprefix("stubs/") for m in tar.getmembers() if m.isfile()}
        commit = tar.extractfile("stubs/COMMIT").read().decode() if "COMMIT" in names else None
    return names, commit, r.stderr


def test_a_new_module_reaches_both_install_paths(checkout, tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    subprocess.run(["sh", "deploy/build.sh"], cwd=checkout, check=True, env={**os.environ, "HADEPLOY_OUT": str(out)})
    names, _, _ = _payload(checkout)
    released = _files(out)
    assert "brandnew.py" in released and "static/js/main.js" in released
    assert {n for n in names if n.split("/")[0] not in INSTALLER_ONLY} == released
    assert {"deploy/stubs.initd", "ops/stubs-backup", "ops/stubs-watch"} <= names


def test_installer_payload_names_its_commit(checkout):
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=checkout, check=True, capture_output=True, text=True).stdout
    _, commit, err = _payload(checkout)
    assert commit == f"{head}example/stubs\n"  # two lines, and nothing else of the remote's URL
    assert "warning" not in err


def test_installer_payload_from_changed_files_names_no_commit(checkout):
    (checkout / "untracked.py").write_text("")  # it ships, so the payload is not the commit
    names, commit, err = _payload(checkout)
    assert "untracked.py" in names and commit is None and "uncommitted" in err


def test_installer_payload_outside_its_own_git_checkout_names_no_commit(checkout, tmp_path):
    shutil.rmtree(checkout / ".git")
    assert _payload(checkout)[1] is None
    _git(tmp_path, "init", "-q")  # an unpacked archive inside some other repository
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "another repository")
    assert _payload(checkout)[1] is None


# ---------------------------------------------------------------- both layouts
def _dir_rule(script, app_dir):
    """What the script's `if [ -e /opt/stubs/current ]` block picks when /opt/stubs is app_dir."""
    block = re.search(r"^if \[ -e /opt/stubs/current \]; then\n.*?^fi$", script, re.S | re.M).group(0)
    return subprocess.run(["sh", "-c", block.replace("/opt/stubs", str(app_dir)) + '\nprintf %s "$stubs_dir"'],
                          check=True, capture_output=True, text=True).stdout


def test_both_init_scripts_run_the_current_release_when_there_is_one(tmp_path):
    head = _read("installer/setup-head.sh")
    mcp = re.search(r"cat > \"\$MCP_INITD\" <<'EOF'\n(.*?)\nEOF\n", head, re.S).group(1)
    app = _read("deploy/stubs.initd")
    assert "--chdir ${stubs_dir} " in app
    assert 'command_args="${stubs_dir}/mcp_http.py"' in mcp and 'directory="${stubs_dir}"' in mcp
    for script in (app, mcp):
        assert _dir_rule(script, tmp_path) == str(tmp_path)
    (tmp_path / "releases" / SHA).mkdir(parents=True)
    (tmp_path / "current").symlink_to(f"releases/{SHA}")
    for script in (app, mcp):
        assert _dir_rule(script, tmp_path) == f"{tmp_path}/current"


def test_the_cron_jobs_do_not_need_the_app_directory():
    for job in ("ops/stubs-backup", "ops/stubs-watch"):
        assert "/opt/stubs" not in _read(job), job


def test_ci_runs_the_rehearsal():
    job = _read(".github/workflows/ci.yml").split("\n  release:\n", 1)[1]
    assert 'docker run --rm -v "$PWD:/src:ro" alpine:3.24 sh /src/deploy/rehearse.sh' in job
    assert "fetch-depth: 0" in job
    rehearse = _read("deploy/rehearse.sh")
    assert re.search(r"^HA_DEPLOY_SHA=[0-9a-f]{40}$", rehearse, re.M)
    assert rehearse.rstrip().endswith("printf '\\nALL OK\\n'")


# ---------------------------------------------------------------- /healthz
def test_healthz_without_a_commit_file(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "APP_DIR", tmp_path)
    r = client.get("/healthz")
    assert r.status_code == 200 and r.get_json() == {"ok": True, "status": "ok"}


def test_healthz_reads_the_commit_on_every_request(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "APP_DIR", tmp_path)
    for sha in (SHA, SHA[::-1]):
        (tmp_path / "COMMIT").write_text(f"{sha}\nexample/stubs\n")
        assert client.get("/healthz").get_json() == {"ok": True, "status": "ok", "commit": sha}
    (tmp_path / "COMMIT").unlink()
    assert "commit" not in client.get("/healthz").get_json()


@pytest.mark.parametrize("body", [
    b"", b"\n" + SHA.encode() + b"\n", SHA[:7].encode() + b"\n", SHA.upper().encode() + b"\n", SHA.encode() + b"0\n",
    b" " + SHA.encode() + b"\n", SHA.encode() + b" dirty\n", SHA.encode() + b"\r\n", b"\xff" * 40 + b"\n", b"a" * 100000,
    "\u0660".encode() * 40,
])
def test_healthz_leaves_out_a_malformed_commit(client, monkeypatch, tmp_path, body):
    monkeypatch.setattr(settings, "APP_DIR", tmp_path)
    (tmp_path / "COMMIT").write_bytes(body)
    r = client.get("/healthz")
    assert r.status_code == 200 and r.get_json() == {"ok": True, "status": "ok"}


def test_healthz_with_a_failing_database_is_no_healthy_answer(client, monkeypatch, tmp_path):
    """There is no 503: ha-deploy takes one with the right commit as deployed. A 500 rolls back."""
    monkeypatch.setattr(settings, "APP_DIR", tmp_path)
    (tmp_path / "COMMIT").write_text(f"{SHA}\nexample/stubs\n")

    def broken():
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr(stubs, "db", broken)
    monkeypatch.setitem(stubs.app.config, "PROPAGATE_EXCEPTIONS", False)
    r = client.get("/healthz")
    assert r.status_code == 500 and "commit" not in r.get_json()
