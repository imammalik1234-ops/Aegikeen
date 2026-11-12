import json
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest
from alembic.config import Config

BACKEND = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("directory", ["root", "backend"])
@pytest.mark.parametrize("environment_override", [False, True])
def test_settings_in_fresh_process(
    tmp_path: Path, directory: str, environment_override: bool
) -> None:
    root = tmp_path / "project with spaces"
    backend = root / "backend"
    core = backend / "app/core"
    core.mkdir(parents=True)
    (backend / "app/__init__.py").touch()
    (core / "__init__.py").touch()
    shutil.copy2(BACKEND / "app/core/config.py", core / "config.py")
    canonical_url = "postgresql+psycopg://user:password@localhost/canonical"
    override_url = "postgresql+psycopg://user:password@localhost/override"
    (root / ".env").write_text(
        f"DATABASE_URL={canonical_url}\nAPP_NAME=Sentinel café\nOUTBOX_MAX_ATTEMPTS=7\n",
        encoding="utf-8",
    )
    (backend / ".env").write_text("DATABASE_URL=wrong-directory\n", encoding="utf-8")
    environment = {
        key: value
        for key, value in os.environ.items()
        if key.upper() not in {"DATABASE_URL", "APP_NAME", "ENVIRONMENT", "OUTBOX_MAX_ATTEMPTS"}
    }
    if environment_override:
        environment["DATABASE_URL"] = override_url
        environment["OUTBOX_MAX_ATTEMPTS"] = "9"
    code = """
import json, sys
sys.path.insert(0, sys.argv[1])
from app.core.config import DOTENV_PATH, settings
print(json.dumps([str(DOTENV_PATH), settings.database_url, settings.app_name,
                  settings.outbox_max_attempts]))
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", code, str(backend)],
        cwd=root if directory == "root" else backend,
        env=environment,
        text=True,
        capture_output=True,
        check=True,
    )
    assert json.loads(result.stdout) == [
        str(root / ".env"),
        override_url if environment_override else canonical_url,
        "Sentinel café",
        9 if environment_override else 7,
    ]


@pytest.mark.parametrize("value", [None, "", "zero", "0", "-1", "1.5", "1.0", "true"])
def test_startup_rejects_missing_or_invalid_outbox_attempts(tmp_path: Path, value) -> None:
    # Isolated root with no dotenv fallback; prove configuration import fails
    # before a running API can accept requests or connect to any database.
    core = tmp_path / "backend/app/core"
    core.mkdir(parents=True)
    shutil.copy2(BACKEND / "app/core/config.py", core / "config.py")
    environment = {
        key: val for key, val in os.environ.items() if key.upper() != "OUTBOX_MAX_ATTEMPTS"
    }
    if value is not None:
        environment["OUTBOX_MAX_ATTEMPTS"] = value
    result = subprocess.run(
        [sys.executable, "-I", str(core / "config.py")],
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode != 0
    assert "outbox_max_attempts" in result.stderr


@pytest.mark.parametrize(
    "setting,ceiling",
    [
        ("INGESTION_MAX_EVENTS", 100),
        ("INGESTION_MAX_EVENT_BYTES", 256 * 1024),
        ("INGESTION_MAX_PAYLOAD_BYTES", 256 * 1024),
        ("INGESTION_MAX_BODY_BYTES", 1024 * 1024),
    ],
)
def test_startup_rejects_limits_above_v1_ceiling(
    tmp_path: Path, setting: str, ceiling: int
) -> None:
    core = tmp_path / "backend/app/core"
    core.mkdir(parents=True)
    shutil.copy2(BACKEND / "app/core/config.py", core / "config.py")
    environment = {
        key: val for key, val in os.environ.items() if not key.upper().startswith("INGESTION_MAX_")
    }
    environment.update(OUTBOX_MAX_ATTEMPTS="5", **{setting: str(ceiling + 1)})
    result = subprocess.run(
        [sys.executable, "-I", str(core / "config.py")],
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode != 0
    assert setting.lower() in result.stderr


@pytest.mark.parametrize(
    "setting,ceiling",
    [
        ("INGESTION_MAX_EVENTS", 100),
        ("INGESTION_MAX_EVENT_BYTES", 256 * 1024),
        ("INGESTION_MAX_PAYLOAD_BYTES", 256 * 1024),
        ("INGESTION_MAX_BODY_BYTES", 1024 * 1024),
    ],
)
def test_lower_v1_limits_load_and_are_used(tmp_path: Path, setting: str, ceiling: int) -> None:
    core = tmp_path / "backend/app/core"
    core.mkdir(parents=True)
    shutil.copy2(BACKEND / "app/core/config.py", core / "config.py")
    environment = {
        key: val for key, val in os.environ.items() if not key.upper().startswith("INGESTION_MAX_")
    }
    environment.update(OUTBOX_MAX_ATTEMPTS="5", **{setting: str(ceiling - 1)})
    code = (
        "import runpy; "
        f"print(runpy.run_path({str(core / 'config.py')!r})['settings'].{setting.lower()})"
    )
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            code,
        ],
        env=environment,
        text=True,
        capture_output=True,
        check=True,
    )
    assert int(result.stdout.strip()) == ceiling - 1


def test_windows_drive_and_spaces_in_alembic_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    config = Config()
    config.set_main_option("path_separator", "os")
    path = r"C:\Users\Example User\Sentinel\backend"
    config.set_main_option("prepend_sys_path", path)
    # Exercise Windows separator semantics even on the Linux CI runners.
    monkeypatch.setattr(os, "pathsep", ";")
    assert config.get_prepend_sys_paths_list() == [path]


def test_alembic_imports_without_editable_install(tmp_path: Path) -> None:
    backend = tmp_path / "project with spaces/backend"
    backend.mkdir(parents=True)
    shutil.copy2(BACKEND / "alembic.ini", backend / "alembic.ini")
    shutil.copytree(BACKEND / "app", backend / "app", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(
        BACKEND / "migrations", backend / "migrations", ignore=shutil.ignore_patterns("__pycache__")
    )
    # -S prevents site initialization and editable-install .pth hooks. Add only
    # dependency directories; Alembic must provide the application's import path.
    code = """
import importlib.util, sys
sys.path.extend(sys.argv[2:])
assert importlib.util.find_spec("app") is None
from alembic import command
from alembic.config import Config
config = Config(sys.argv[1])
command.upgrade(config, "head", sql=True)
from app.db.base import Base
from pathlib import Path
assert Path(sys.modules["app"].__file__).resolve().parent == Path(sys.argv[1]).parent / "app"
"""
    result = subprocess.run(
        [
            sys.executable,
            "-S",
            "-c",
            code,
            str(backend / "alembic.ini"),
            sysconfig.get_path("purelib"),
            sysconfig.get_path("platlib"),
        ],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=True,
    )
    assert "0001_baseline" in result.stdout
