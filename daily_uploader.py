"""
Sube un archivo por dia desde una carpeta local a un repositorio de GitHub.

La carpeta de origen (source_directory) se convierte directamente en el repo
git: los archivos NO se mueven ni se copian a otro lado, se suben tal como
estan, uno por dia, en el orden alfabetico de sus nombres.

Toda la informacion sensible (ruta local, URL del repo, usuario y token de
GitHub) vive en config.local.json, que NO se sube al repositorio (ver
.gitignore). config.example.json muestra la forma que debe tener ese archivo.

Uso:
    python daily_uploader.py

Pensado para ejecutarse una vez por dia (ver setup_task_scheduler.ps1), pero
es seguro correrlo varias veces el mismo dia: si ya se subio el archivo de
hoy, no hace nada.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path
from urllib.parse import quote, urlparse, urlunparse

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.local.json"
CONFIG_EXAMPLE_PATH = BASE_DIR / "config.example.json"
STATE_DIR = BASE_DIR / "state"
STATE_PATH = STATE_DIR / "upload_state.json"
LOG_DIR = BASE_DIR / "logs"

REQUIRED_FIELDS = [
    "source_directory",
    "repo_remote_url",
    "github_username",
    "github_token",
    "github_branch",
]

log = logging.getLogger("daily_uploader")


class ConfigError(Exception):
    pass


class GitError(Exception):
    pass


def setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log.setLevel(logging.DEBUG)

    file_handler = logging.handlers.TimedRotatingFileHandler(
        LOG_DIR / "uploader.log",
        when="midnight",
        backupCount=180,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    )
    file_handler.setFormatter(formatter)
    console_handler.setFormatter(formatter)

    log.addHandler(file_handler)
    log.addHandler(console_handler)


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        raise ConfigError(
            f"No existe {CONFIG_PATH.name}. Copia {CONFIG_EXAMPLE_PATH.name} a "
            f"{CONFIG_PATH.name} y completa tus datos antes de ejecutar el programa."
        )

    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{CONFIG_PATH.name} no es un JSON valido: {exc}") from exc

    missing = [f for f in REQUIRED_FIELDS if not str(config.get(f, "")).strip()]
    if missing:
        raise ConfigError(
            f"Faltan campos obligatorios en {CONFIG_PATH.name}: {', '.join(missing)}"
        )

    placeholders = [
        f for f in REQUIRED_FIELDS if "RELLENAR" in str(config.get(f, "")).upper()
    ]
    if placeholders:
        raise ConfigError(
            f"Todavia hay valores de ejemplo sin completar en {CONFIG_PATH.name}: "
            f"{', '.join(placeholders)}. Editalo con tus datos reales."
        )

    remote_url = str(config["repo_remote_url"])
    if not (remote_url.startswith("https://") or remote_url.startswith("http://")):
        raise ConfigError(
            f"'repo_remote_url' en {CONFIG_PATH.name} debe ser una URL http(s) de "
            f"GitHub, ej. https://github.com/usuario/repo.git (valor actual: {remote_url!r})"
        )

    config.setdefault("target_subfolder", "")
    config.setdefault("commit_message_template", "Subida diaria: {filename}")
    config.setdefault("max_retries_per_file", 5)
    return config


def load_state() -> dict:
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log.warning("El archivo de estado esta corrupto, se reinicia desde cero.")
    return {"last_upload_date": None, "uploaded": {}, "failed_attempts": {}, "skipped": []}


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def list_source_files(source_dir: Path) -> list[str]:
    if not source_dir.is_dir():
        raise ConfigError(f"La carpeta de origen no existe: {source_dir}")
    files = [p.name for p in source_dir.iterdir() if p.is_file()]
    return sorted(files)


def run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    log.debug("git %s (cwd=%s)", " ".join(a if "@" not in a else "<url-oculta>" for a in args), cwd)
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    return result


def build_auth_url(remote_url: str, username: str, token: str) -> str:
    parsed = urlparse(remote_url)
    netloc = f"{quote(username, safe='')}:{quote(token, safe='')}@{parsed.netloc}"
    return urlunparse(parsed._replace(netloc=netloc))


def get_origin_url(repo_dir: Path) -> str | None:
    result = run_git(["remote", "get-url", "origin"], cwd=repo_dir)
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def ensure_repo_in_place(source_dir: Path, remote_url: str, branch: str, auth_url: str) -> None:
    """Convierte source_dir en el repo git (in-place). No mueve ni copia archivos."""
    is_new_repo = not (source_dir / ".git").is_dir()

    if is_new_repo:
        log.info("Inicializando repositorio git en '%s' (no se mueve ningun archivo)", source_dir)
        result = run_git(["init"], cwd=source_dir)
        if result.returncode != 0:
            raise GitError(f"Fallo 'git init': {result.stderr.strip()}")

        result = run_git(["checkout", "-B", branch], cwd=source_dir)
        if result.returncode != 0:
            raise GitError(f"No se pudo preparar la rama '{branch}': {result.stderr.strip()}")

        result = run_git(["remote", "add", "origin", remote_url], cwd=source_dir)
        if result.returncode != 0:
            raise GitError(f"No se pudo agregar el remoto 'origin': {result.stderr.strip()}")
    else:
        existing_origin = get_origin_url(source_dir)
        if existing_origin is None:
            result = run_git(["remote", "add", "origin", remote_url], cwd=source_dir)
            if result.returncode != 0:
                raise GitError(f"No se pudo agregar el remoto 'origin': {result.stderr.strip()}")
        elif existing_origin != remote_url:
            raise GitError(
                f"La carpeta de origen ya es un repo git con un remoto 'origin' distinto "
                f"al configurado ({existing_origin!r} != {remote_url!r}). Por seguridad no "
                f"se toca: revisa 'source_directory' en config.local.json o el remoto de esa "
                f"carpeta a mano antes de continuar."
            )

    log.info("Sincronizando con el remoto (rama '%s')", branch)
    result = run_git(["fetch", auth_url, branch], cwd=source_dir)
    if result.returncode != 0:
        if "couldn't find remote ref" in result.stderr.lower():
            # El remoto todavia no tiene esa rama (repo vacio, o un push anterior
            # nunca llego a completarse). No hay nada que sincronizar todavia:
            # seguimos con el contenido local, que se subira en el proximo push.
            log.warning(
                "El remoto todavia no tiene la rama '%s' (probablemente esta vacio "
                "o un push anterior no se completo). Se continua con el estado local.",
                branch,
            )
            run_git(["checkout", "-B", branch], cwd=source_dir)
            return
        raise GitError(f"Fallo el fetch: {result.stderr.strip()}")

    result = run_git(["checkout", "-B", branch, "FETCH_HEAD"], cwd=source_dir)
    if result.returncode != 0:
        raise GitError(f"No se pudo sincronizar la rama '{branch}': {result.stderr.strip()}")


def upload_one_file(config: dict, filename: str) -> None:
    source_dir = Path(config["source_directory"])
    branch = config["github_branch"]
    remote_url = config["repo_remote_url"]
    auth_url = build_auth_url(remote_url, config["github_username"], config["github_token"])

    ensure_repo_in_place(source_dir, remote_url, branch, auth_url)

    subfolder = config.get("target_subfolder") or ""
    if subfolder:
        # Caso avanzado: el archivo se copia (no se mueve) a una subcarpeta del
        # repo. El original en source_dir se mantiene intacto.
        dest_dir = source_dir / subfolder
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / filename
        log.info("Copiando '%s' a la subcarpeta '%s' del repo", filename, subfolder)
        shutil.copy2(source_dir / filename, dest_path)
        rel_path = dest_path.relative_to(source_dir).as_posix()
    else:
        rel_path = filename

    result = run_git(["add", rel_path], cwd=source_dir)
    if result.returncode != 0:
        raise GitError(f"Fallo 'git add': {result.stderr.strip()}")

    commit_message = config["commit_message_template"].format(filename=filename)
    result = run_git(["commit", "-m", commit_message], cwd=source_dir)
    if result.returncode != 0:
        combined = (result.stdout + result.stderr).lower()
        if "nothing to commit" in combined:
            log.warning("No habia cambios para commitear (el archivo ya estaba igual en el repo).")
        else:
            raise GitError(f"Fallo 'git commit': {result.stderr.strip()}")

    result = run_git(["push", auth_url, f"HEAD:{branch}"], cwd=source_dir)
    if result.returncode != 0:
        raise GitError(f"Fallo 'git push': {result.stderr.strip()}")

    log.info("Subida OK: '%s' -> %s (%s)", filename, remote_url, branch)


def main() -> int:
    setup_logging()
    log.info("=== Inicio de ejecucion ===")

    try:
        config = load_config()
    except ConfigError as exc:
        log.error("Error de configuracion: %s", exc)
        return 1

    try:
        source_files = list_source_files(Path(config["source_directory"]))
    except ConfigError as exc:
        log.error("Error de configuracion: %s", exc)
        return 1

    state = load_state()
    today = date.today().isoformat()

    if state.get("last_upload_date") == today:
        log.info("Ya se subio el archivo correspondiente a hoy (%s). No se hace nada.", today)
        return 0

    uploaded = state.setdefault("uploaded", {})
    failed_attempts = state.setdefault("failed_attempts", {})
    skipped = state.setdefault("skipped", [])

    pending = [f for f in source_files if f not in uploaded and f not in skipped]

    if not pending:
        log.info("No quedan archivos pendientes por subir. Todo al dia.")
        return 0

    next_file = pending[0]
    log.info("Archivo elegido para hoy: '%s' (%d pendientes en total)", next_file, len(pending))

    try:
        upload_one_file(config, next_file)
    except Exception as exc:  # noqa: BLE001 - queremos loguear cualquier fallo y seguir vivo
        log.exception("Fallo al subir '%s': %s", next_file, exc)
        attempts = failed_attempts.get(next_file, 0) + 1
        failed_attempts[next_file] = attempts
        max_retries = int(config.get("max_retries_per_file", 5))
        if attempts >= max_retries:
            skipped.append(next_file)
            log.error(
                "'%s' fallo %d veces y se marca como OMITIDO. Revisalo a mano "
                "(por ejemplo un archivo corrupto o con nombre invalido) y luego "
                "quitalo de 'skipped' en %s si queres reintentarlo.",
                next_file,
                attempts,
                STATE_PATH.name,
            )
        save_state(state)
        return 1

    uploaded[next_file] = {"date": today}
    state["last_upload_date"] = today
    failed_attempts.pop(next_file, None)
    save_state(state)

    log.info("=== Fin de ejecucion OK ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
