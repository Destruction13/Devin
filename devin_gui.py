from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib import error as urlerror
from urllib import request as urlrequest

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText


APP_TITLE = "Devin -> OmniRoute"
BASE_DIR = Path(__file__).resolve().parent
PROFILES_DIR = BASE_DIR / "profiles"
SETTINGS_PATH = BASE_DIR / "settings.json"
TMP_DIR = BASE_DIR / "tmp"
LEGACY_PROFILES_DIR = Path(
    os.environ.get("DEVIN_GUI_LEGACY_PROFILES_DIR", str(BASE_DIR / "_legacy_profiles"))
)
DEFAULT_SETTINGS = {
    "remote_host": "",
    "remote_user": "",
    "remote_password": "",
    "remote_dir": "/root/.config/devin",
    "omniroute_url": "http://127.0.0.1:32028/dashboard/providers/devin",
    "project_dir": str(BASE_DIR.parent),
}


def ensure_directories() -> None:
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)


def ensure_settings_file() -> None:
    ensure_directories()
    if not SETTINGS_PATH.exists():
        SETTINGS_PATH.write_text(json.dumps(DEFAULT_SETTINGS, indent=2, ensure_ascii=False), encoding="utf-8")


def load_settings() -> dict[str, str]:
    ensure_settings_file()
    try:
        raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except Exception:
        raw = {}
    merged = {**DEFAULT_SETTINGS, **{k: str(v) for k, v in raw.items() if v is not None}}
    return merged


def save_settings(settings: dict[str, str]) -> None:
    SETTINGS_PATH.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")


def live_devin_root() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "devin"
    return Path.home() / "AppData" / "Roaming" / "devin"


def live_credentials_path() -> Path:
    return live_devin_root() / "credentials.toml"


def live_config_path() -> Path:
    return live_devin_root() / "config.json"


def resolve_git_bash_exe() -> Path:
    candidates = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Programs" / "Git" / "git-bash.exe")
    program_files = os.environ.get("ProgramFiles")
    if program_files:
        candidates.append(Path(program_files) / "Git" / "git-bash.exe")
    candidates.append(Path(r"C:\Program Files\Git\git-bash.exe"))

    for candidate in candidates:
        if candidate.exists():
            return candidate

    where_result = subprocess.run(["where", "git-bash.exe"], capture_output=True, text=True, shell=False)
    if where_result.returncode == 0:
        for line in where_result.stdout.splitlines():
            path = Path(line.strip())
            if path.exists():
                return path

    raise FileNotFoundError("Git Bash not found. Install Git for Windows, then try opening Devin again.")


def to_git_bash_path(path: Path | str) -> str:
    raw = str(path).replace("\\", "/")
    if len(raw) >= 2 and raw[1] == ":":
        return f"/{raw[0].lower()}{raw[2:]}"
    return raw


def bash_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


def resolve_devin_exe() -> Path:
    candidates = []
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "devin" / "cli" / "bin" / "devin.exe")
    candidates.append(Path(r"C:\AI\Bots\SuperCodex\.codex-omniroute-home\AppData\Local\devin\cli\bin\devin.exe"))

    for candidate in candidates:
        if candidate.exists():
            return candidate

    where_result = subprocess.run(["where", "devin.exe"], capture_output=True, text=True, shell=False)
    if where_result.returncode == 0:
        for line in where_result.stdout.splitlines():
            path = Path(line.strip())
            if path.exists():
                return path

    raise FileNotFoundError("Devin CLI не найден. Сначала установи Devin CLI на этом компьютере.")


def parse_windsurf_token(credentials_path: Path) -> str:
    raw = credentials_path.read_text(encoding="utf-8")
    match = re.search(r'windsurf_api_key\s*=\s*"([^"]+)"', raw)
    if not match:
        raise RuntimeError(f"Не удалось найти windsurf_api_key в {credentials_path}")
    return match.group(1)


def fetch_self_info(token: str) -> dict[str, Any]:
    req = urlrequest.Request("https://api.devin.ai/v3/self")
    req.add_header("Authorization", f"Bearer {token}")
    try:
        with urlrequest.urlopen(req, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urlerror.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"Devin /v3/self вернул HTTP {exc.code}: {body}") from exc
    except Exception as exc:
        raise RuntimeError(f"Не удалось получить данные профиля Devin: {exc}") from exc


def load_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return {}
    data = json.loads(raw)
    return data if isinstance(data, dict) else {}


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def normalize_profile_org_id(profile_dir: Path) -> dict[str, Any]:
    credentials_path = profile_dir / "credentials.toml"
    config_path = profile_dir / "config.json"
    token = parse_windsurf_token(credentials_path)
    self_info = fetch_self_info(token)

    config = load_json(config_path)
    devin_block = config.get("devin")
    if not isinstance(devin_block, dict):
        devin_block = {}
        config["devin"] = devin_block
    devin_block["org_id"] = self_info.get("org_id")
    write_json(config_path, config)
    write_json(profile_dir / "self.json", self_info)
    return self_info


def capture_auth_status(devin_exe: Path) -> str:
    result = subprocess.run(
        [str(devin_exe), "auth", "status"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.stdout.strip():
        return result.stdout.strip()
    if result.stderr.strip():
        return result.stderr.strip()
    return f"Exit code: {result.returncode}"


def save_profile_from_live(profile_name: str) -> dict[str, Any]:
    profile_name = profile_name.strip()
    if not profile_name:
        raise RuntimeError("Имя профиля пустое.")

    credentials_path = live_credentials_path()
    config_path = live_config_path()
    if not credentials_path.exists() or not config_path.exists():
        raise RuntimeError("Живая Devin-сессия не найдена. Сначала нужно пройти логин.")

    devin_exe = resolve_devin_exe()
    profile_dir = PROFILES_DIR / profile_name
    profile_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(credentials_path, profile_dir / "credentials.toml")
    shutil.copy2(config_path, profile_dir / "config.json")
    self_info = normalize_profile_org_id(profile_dir)
    status_text = capture_auth_status(devin_exe)
    (profile_dir / "auth-status.txt").write_text(status_text, encoding="utf-8")
    return self_info


def activate_profile_to_live(profile_name: str) -> dict[str, Any]:
    profile_dir = PROFILES_DIR / profile_name
    if not profile_dir.exists():
        raise RuntimeError(f"Profile '{profile_name}' was not found.")

    credentials_source = profile_dir / "credentials.toml"
    config_source = profile_dir / "config.json"
    if not credentials_source.exists() or not config_source.exists():
        raise RuntimeError(f"Profile '{profile_name}' is incomplete.")

    live_root = live_devin_root()
    live_root.mkdir(parents=True, exist_ok=True)
    shutil.copy2(credentials_source, live_root / "credentials.toml")
    shutil.copy2(config_source, live_root / "config.json")
    return normalize_profile_org_id(profile_dir)


def list_profiles() -> list[dict[str, Any]]:
    ensure_directories()
    profiles: list[dict[str, Any]] = []
    for profile_dir in sorted(PROFILES_DIR.iterdir() if PROFILES_DIR.exists() else [], key=lambda p: p.name.lower()):
        if not profile_dir.is_dir():
            continue

        config = load_json(profile_dir / "config.json")
        self_info = load_json(profile_dir / "self.json")
        status_text = (profile_dir / "auth-status.txt").read_text(encoding="utf-8") if (profile_dir / "auth-status.txt").exists() else ""
        email_match = re.search(r"Email:\s+(.+)", status_text)
        user_id_match = re.search(r"User ID:\s+(.+)", status_text)

        profiles.append(
            {
                "name": profile_dir.name,
                "dir": str(profile_dir),
                "account_name": self_info.get("user_name") or profile_dir.name,
                "email": email_match.group(1).strip() if email_match else "",
                "user_id": self_info.get("user_id") or (user_id_match.group(1).strip() if user_id_match else ""),
                "org_id": ((config.get("devin") or {}).get("org_id") if isinstance(config.get("devin"), dict) else "") or self_info.get("org_id") or "",
                "model": ((config.get("agent") or {}).get("model") if isinstance(config.get("agent"), dict) else "") or "",
                "principal_type": self_info.get("principal_type") or "",
                "status_text": status_text,
            }
        )
    return profiles


def next_profile_name(existing: list[dict[str, Any]]) -> str:
    used = {item["name"] for item in existing}
    index = 1
    while f"account-{index}" in used:
        index += 1
    return f"account-{index}"


def migrate_legacy_profiles() -> int:
    if not LEGACY_PROFILES_DIR.exists():
        return 0
    ensure_directories()
    copied = 0
    for child in LEGACY_PROFILES_DIR.iterdir():
        if not child.is_dir():
            continue
        target = PROFILES_DIR / child.name
        if target.exists():
            continue
        shutil.copytree(child, target)
        copied += 1
    return copied


def build_login_cmd(devin_exe: Path) -> Path:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    script_path = TMP_DIR / "devin_manual_login.cmd"
    lines = [
        "@echo off",
        "setlocal",
        "title Devin Manual Login",
        "echo Existing Devin live session detected. Logging it out if needed...",
        "if exist \"%APPDATA%\\devin\\credentials.toml\" (",
        f"  \"{devin_exe}\" auth logout",
        ")",
        "echo.",
        "echo Starting Devin manual token login...",
        "echo Paste your code into the Devin terminal when it asks for it.",
        f"\"{devin_exe}\" auth login --force-manual-token-flow",
        "exit /b %ERRORLEVEL%",
    ]
    script_path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return script_path


def build_launch_devin_bash_command(devin_exe: Path, profile_name: str, account_label: str, project_dir: Path) -> str:
    workdir = to_git_bash_path(project_dir)
    devin_path = to_git_bash_path(devin_exe)
    lines = [
        f"cd {bash_quote(workdir)}",
        f"printf '%s\\n' {bash_quote(f'Devin is starting with profile: {profile_name}')}",
        f"printf '%s\\n' {bash_quote(f'Account: {account_label}')}",
        f"printf '%s\\n' {bash_quote(f'Windows project folder: {project_dir}')}",
        f"printf '%s\\n' {bash_quote(f'Git Bash project folder: {workdir}')}",
        "printf '%s\\n' 'Shell commands in this window should use forward slashes (for example C:/path or /c/path).'",
        "printf '\\n'",
        f"{bash_quote(devin_path)}",
        "status=$?",
        "printf '\\n%s\\n' 'Devin session finished.'",
        "printf '%s' 'Press Enter to close this window...'",
        "read -r _",
        "exit $status",
    ]
    return "; ".join(lines)


def run_devin_print_prompt(devin_exe: Path, profile_name: str, project_dir: Path, prompt: str, timeout_seconds: int = 900) -> str:
    prompt = prompt.strip()
    if not prompt:
        raise RuntimeError("Enter a prompt first.")

    activate_profile_to_live(profile_name)
    ensure_directories()

    prompt_file: Path | None = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, dir=TMP_DIR, suffix=".txt") as handle:
            handle.write(prompt)
            prompt_file = Path(handle.name)

        result = subprocess.run(
            [str(devin_exe), "--prompt-file", str(prompt_file), "-p"],
            cwd=str(project_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Timed out after {timeout_seconds} seconds while waiting for Devin.") from exc
    finally:
        if prompt_file is not None and prompt_file.exists():
            prompt_file.unlink(missing_ok=True)

    stdout = result.stdout.strip()
    stderr = result.stderr.strip()
    if result.returncode != 0:
        raise RuntimeError(stderr or stdout or f"Devin exited with code {result.returncode}.")
    return stdout or stderr or "Devin finished without any text output."


def upload_profile_to_server(profile_name: str, host: str, user: str, password: str, remote_dir: str) -> str:
    try:
        import paramiko
    except Exception as exc:
        raise RuntimeError("Для загрузки на сервер нужен установленный Python-модуль paramiko.") from exc

    profile_dir = PROFILES_DIR / profile_name
    if not profile_dir.exists():
        raise RuntimeError(f"Профиль '{profile_name}' не найден.")

    self_info = normalize_profile_org_id(profile_dir)
    credentials_path = profile_dir / "credentials.toml"
    config_path = profile_dir / "config.json"

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(host, username=user, password=password, timeout=20)
    backup_messages: list[str] = []
    try:
        sftp = client.open_sftp()

        def ensure_remote_dir(path: str) -> None:
            parts: list[str] = []
            current = path
            while current not in ("", "/"):
                parts.append(current)
                current = current.rsplit("/", 1)[0] if "/" in current else ""
            for segment in reversed(parts):
                try:
                    sftp.stat(segment)
                except FileNotFoundError:
                    sftp.mkdir(segment)

        def backup_if_exists(remote_path: str) -> None:
            try:
                sftp.stat(remote_path)
            except FileNotFoundError:
                return
            stamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
            backup_path = f"{remote_path}.bak-{stamp}"
            sftp.rename(remote_path, backup_path)
            backup_messages.append(f"Backup: {backup_path}")

        ensure_remote_dir(remote_dir)
        remote_credentials = f"{remote_dir.rstrip('/')}/credentials.toml"
        remote_config = f"{remote_dir.rstrip('/')}/config.json"

        backup_if_exists(remote_credentials)
        backup_if_exists(remote_config)
        sftp.put(str(credentials_path), remote_credentials)
        sftp.put(str(config_path), remote_config)
        sftp.chmod(remote_credentials, 0o600)
        sftp.chmod(remote_config, 0o600)
        sftp.close()
    finally:
        client.close()

    lines = [
        f"Профиль '{profile_name}' загружен на {user}@{host}:{remote_dir}",
        f"Аккаунт: {self_info.get('user_name', '')}",
        f"Org ID: {self_info.get('org_id', '')}",
    ]
    lines.extend(backup_messages)
    lines.append("Теперь в OmniRoute нажми: Retry -> Import Local Session")
    return "\n".join(lines)


class DevinGui(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        ensure_directories()
        migrated = migrate_legacy_profiles()
        self.title(APP_TITLE)
        self.geometry("1100x760")
        self.minsize(980, 680)
        self.configure(bg="#101418")

        self.settings = load_settings()
        self.profiles: list[dict[str, Any]] = []
        self.selected_profile_name: str | None = None
        self.background_queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self.auth_process: subprocess.Popen[str] | None = None
        self.auth_profile_name: str | None = None
        self.prompt_busy = False

        self.profile_name_var = tk.StringVar()
        self.host_var = tk.StringVar(value=self.settings.get("remote_host", ""))
        self.user_var = tk.StringVar(value=self.settings.get("remote_user", ""))
        self.password_var = tk.StringVar(value=self.settings.get("remote_password", ""))
        self.remote_dir_var = tk.StringVar(value=self.settings.get("remote_dir", ""))
        self.omniroute_url_var = tk.StringVar(value=self.settings.get("omniroute_url", ""))
        self.project_dir_var = tk.StringVar(value=self.settings.get("project_dir", str(BASE_DIR.parent)))
        self.status_var = tk.StringVar(value="Готово")

        self._build_ui()
        self.refresh_profiles()
        if migrated:
            self.log(f"Подтянул старые профили из предыдущей папки: {migrated} шт.")
        self.after(300, self._drain_queue)

    def _build_ui(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background="#101418")
        style.configure("TLabelframe", background="#101418", foreground="#f4f7fb")
        style.configure("TLabelframe.Label", background="#101418", foreground="#f4f7fb")
        style.configure("TLabel", background="#101418", foreground="#d9e2ec")
        style.configure("TButton", padding=8)

        root = ttk.Frame(self, padding=16)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(2, weight=1)
        root.rowconfigure(3, weight=1)
        root.rowconfigure(4, weight=1)

        title = ttk.Label(root, text="Devin + OmniRoute", font=("Segoe UI", 22, "bold"))
        title.grid(row=0, column=0, sticky="w")
        subtitle = ttk.Label(
            root,
            text="1) Авторизуй новый аккаунт  2) Выбери профиль  3) Загрузи его в OmniRoute  4) В браузере нажми Retry -> Import Local Session",
            font=("Segoe UI", 10),
            foreground="#9fb3c8",
        )
        subtitle.grid(row=1, column=0, sticky="we", pady=(4, 14))

        top = ttk.Frame(root)
        top.grid(row=2, column=0, sticky="nsew")
        top.columnconfigure(0, weight=1)
        top.columnconfigure(1, weight=1)
        top.rowconfigure(1, weight=1)

        auth_frame = ttk.LabelFrame(top, text="Шаг 1. Авторизовать новый аккаунт", padding=14)
        auth_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        auth_frame.columnconfigure(1, weight=1)

        ttk.Label(auth_frame, text="Имя профиля").grid(row=0, column=0, sticky="w")
        ttk.Entry(auth_frame, textvariable=self.profile_name_var, width=32).grid(row=0, column=1, sticky="we", padx=(10, 10))
        ttk.Button(auth_frame, text="Авторизовать новый аккаунт", command=self.start_auth_flow).grid(row=0, column=2, sticky="e")

        hint = ttk.Label(
            auth_frame,
            text="После нажатия откроется отдельное окно Devin. Вставь туда код, дождись конца логина, и профиль сохранится сам.",
            foreground="#9fb3c8",
            wraplength=430,
        )
        hint.grid(row=1, column=0, columnspan=3, sticky="w", pady=(10, 0))

        server_frame = ttk.LabelFrame(top, text="Шаг 2. Загрузить выбранный профиль в OmniRoute", padding=14)
        server_frame.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        server_frame.columnconfigure(1, weight=1)

        rows = [
            ("Хост", self.host_var),
            ("Пользователь", self.user_var),
            ("Пароль", self.password_var),
            ("Папка на сервере", self.remote_dir_var),
            ("Ссылка OmniRoute", self.omniroute_url_var),
        ]
        for idx, (label, var) in enumerate(rows):
            ttk.Label(server_frame, text=label).grid(row=idx, column=0, sticky="w", pady=3)
            entry = ttk.Entry(server_frame, textvariable=var, show="*" if label == "Пароль" else "")
            entry.grid(row=idx, column=1, sticky="we", padx=(10, 0), pady=3)

        buttons = ttk.Frame(server_frame)
        buttons.grid(row=len(rows), column=0, columnspan=2, sticky="we", pady=(10, 0))
        buttons.columnconfigure(0, weight=1)
        buttons.columnconfigure(1, weight=1)
        ttk.Button(buttons, text="Загрузить выбранный профиль в OmniRoute", command=self.upload_selected_profile).grid(row=0, column=0, sticky="we", padx=(0, 6))
        ttk.Button(buttons, text="Открыть OmniRoute", command=self.open_omniroute).grid(row=0, column=1, sticky="we", padx=(6, 0))

        middle = ttk.Frame(top)
        middle.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(16, 0))
        middle.columnconfigure(0, weight=1)
        middle.columnconfigure(1, weight=1)
        middle.rowconfigure(0, weight=1)

        profiles_frame = ttk.LabelFrame(middle, text="Сохранённые профили", padding=14)
        profiles_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        profiles_frame.columnconfigure(0, weight=1)
        profiles_frame.rowconfigure(1, weight=1)

        toolbar = ttk.Frame(profiles_frame)
        toolbar.grid(row=0, column=0, sticky="we", pady=(0, 10))
        toolbar.columnconfigure(0, weight=1)
        ttk.Button(toolbar, text="Обновить список", command=self.refresh_profiles).grid(row=0, column=0, sticky="w")
        ttk.Button(toolbar, text="Открыть папку профиля", command=self.open_selected_profile_folder).grid(row=0, column=1, sticky="e")

        self.profile_listbox = tk.Listbox(
            profiles_frame,
            bg="#161c22",
            fg="#f4f7fb",
            selectbackground="#e05263",
            selectforeground="#ffffff",
            activestyle="none",
            relief="flat",
            borderwidth=0,
            font=("Segoe UI", 11),
        )
        self.profile_listbox.grid(row=1, column=0, sticky="nsew")
        self.profile_listbox.bind("<<ListboxSelect>>", self.on_profile_selected)

        ttk.Label(profiles_frame, text="Project folder").grid(row=2, column=0, sticky="w", pady=(12, 4))

        project_controls = ttk.Frame(profiles_frame)
        project_controls.grid(row=3, column=0, sticky="we")
        project_controls.columnconfigure(0, weight=1)
        ttk.Entry(project_controls, textvariable=self.project_dir_var).grid(row=0, column=0, sticky="we")
        ttk.Button(project_controls, text="Choose Folder", command=self.choose_project_folder).grid(row=0, column=1, sticky="e", padx=(8, 0))
        ttk.Button(project_controls, text="Open Folder", command=self.open_project_folder).grid(row=0, column=2, sticky="e", padx=(8, 0))

        ttk.Button(
            profiles_frame,
            text="Open Devin With Selected Profile",
            command=self.launch_selected_profile_in_devin,
        ).grid(row=4, column=0, sticky="we", pady=(10, 0))

        details_frame = ttk.LabelFrame(middle, text="Детали выбранного профиля", padding=14)
        details_frame.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        details_frame.columnconfigure(1, weight=1)

        self.detail_vars = {
            "Профиль": tk.StringVar(value="-"),
            "Аккаунт": tk.StringVar(value="-"),
            "Email": tk.StringVar(value="-"),
            "User ID": tk.StringVar(value="-"),
            "Org ID": tk.StringVar(value="-"),
            "Модель": tk.StringVar(value="-"),
            "Тип сессии": tk.StringVar(value="-"),
            "Папка": tk.StringVar(value="-"),
        }
        for idx, (label, var) in enumerate(self.detail_vars.items()):
            ttk.Label(details_frame, text=label).grid(row=idx, column=0, sticky="nw", pady=4)
            ttk.Label(details_frame, textvariable=var, wraplength=360, justify="left").grid(row=idx, column=1, sticky="w", padx=(10, 0), pady=4)

        auth_status_label = ttk.Label(details_frame, text="Сохранённый auth status")
        auth_status_label.grid(row=len(self.detail_vars), column=0, sticky="nw", pady=(10, 4))
        self.auth_status_text = ScrolledText(details_frame, height=10, wrap="word", bg="#161c22", fg="#e7edf3", insertbackground="#ffffff")
        self.auth_status_text.grid(row=len(self.detail_vars), column=1, sticky="nsew", padx=(10, 0), pady=(10, 0))
        details_frame.rowconfigure(len(self.detail_vars), weight=1)

        prompt_frame = ttk.LabelFrame(root, text="Devin Prompt", padding=14)
        prompt_frame.grid(row=3, column=0, sticky="nsew", pady=(16, 0))
        prompt_frame.columnconfigure(0, weight=1)
        prompt_frame.columnconfigure(1, weight=1)
        prompt_frame.rowconfigure(3, weight=1)

        prompt_hint = ttk.Label(
            prompt_frame,
            text="Sends a prompt through the selected Devin profile inside the selected project folder and shows the reply here.",
            foreground="#9fb3c8",
            wraplength=900,
        )
        prompt_hint.grid(row=0, column=0, columnspan=2, sticky="we")

        prompt_toolbar = ttk.Frame(prompt_frame)
        prompt_toolbar.grid(row=1, column=0, columnspan=2, sticky="we", pady=(10, 10))
        prompt_toolbar.columnconfigure(0, weight=1)
        self.send_prompt_button = ttk.Button(prompt_toolbar, text="Send Prompt To Devin", command=self.send_prompt_to_devin)
        self.send_prompt_button.grid(row=0, column=1, sticky="e")
        ttk.Button(prompt_toolbar, text="Clear Prompt", command=self.clear_prompt).grid(row=0, column=2, sticky="e", padx=(8, 0))
        ttk.Button(prompt_toolbar, text="Clear Response", command=self.clear_prompt_output).grid(row=0, column=3, sticky="e", padx=(8, 0))

        ttk.Label(prompt_frame, text="Prompt").grid(row=2, column=0, sticky="w", pady=(0, 4))
        ttk.Label(prompt_frame, text="Response").grid(row=2, column=1, sticky="w", pady=(0, 4), padx=(12, 0))

        self.prompt_text = ScrolledText(prompt_frame, height=9, wrap="word", bg="#0b0f13", fg="#d7e0e8", insertbackground="#ffffff")
        self.prompt_text.grid(row=3, column=0, sticky="nsew")
        self.prompt_output_text = ScrolledText(prompt_frame, height=9, wrap="word", bg="#161c22", fg="#e7edf3", insertbackground="#ffffff")
        self.prompt_output_text.grid(row=3, column=1, sticky="nsew", padx=(12, 0))

        bottom = ttk.LabelFrame(root, text="Журнал", padding=14)
        bottom.grid(row=4, column=0, sticky="nsew", pady=(16, 0))
        bottom.columnconfigure(0, weight=1)
        bottom.rowconfigure(0, weight=1)

        self.log_text = ScrolledText(bottom, height=11, wrap="word", bg="#0b0f13", fg="#d7e0e8", insertbackground="#ffffff")
        self.log_text.grid(row=0, column=0, sticky="nsew")

        status_bar = ttk.Frame(root)
        status_bar.grid(row=5, column=0, sticky="we", pady=(12, 0))
        ttk.Label(status_bar, textvariable=self.status_var, foreground="#8fb5ff").pack(anchor="w")

    def log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_text.insert("end", f"[{stamp}] {message}\n")
        self.log_text.see("end")

    def refresh_profiles(self) -> None:
        try:
            self.profiles = list_profiles()
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return

        self.profile_listbox.delete(0, "end")
        for profile in self.profiles:
            label = profile["name"]
            if profile.get("account_name"):
                label += f"  |  {profile['account_name']}"
            if profile.get("email"):
                label += f"  |  {profile['email']}"
            self.profile_listbox.insert("end", label)

        if self.profiles:
            if self.selected_profile_name:
                index = next((i for i, p in enumerate(self.profiles) if p["name"] == self.selected_profile_name), 0)
            else:
                index = 0
            self.profile_listbox.selection_set(index)
            self.profile_listbox.activate(index)
            self.apply_profile_details(self.profiles[index])
        else:
            self.clear_profile_details()

        self.profile_name_var.set(next_profile_name(self.profiles))
        self.status_var.set(f"Профилей: {len(self.profiles)}")

    def clear_profile_details(self) -> None:
        self.selected_profile_name = None
        for var in self.detail_vars.values():
            var.set("-")
        self.auth_status_text.delete("1.0", "end")

    def apply_profile_details(self, profile: dict[str, Any]) -> None:
        self.selected_profile_name = profile["name"]
        values = {
            "Профиль": profile.get("name") or "-",
            "Аккаунт": profile.get("account_name") or "-",
            "Email": profile.get("email") or "-",
            "User ID": profile.get("user_id") or "-",
            "Org ID": profile.get("org_id") or "-",
            "Модель": profile.get("model") or "-",
            "Тип сессии": profile.get("principal_type") or "-",
            "Папка": profile.get("dir") or "-",
        }
        for key, value in values.items():
            self.detail_vars[key].set(value)
        self.auth_status_text.delete("1.0", "end")
        self.auth_status_text.insert("1.0", profile.get("status_text") or "Нет сохранённого auth status.")

    def on_profile_selected(self, _event: Any = None) -> None:
        selection = self.profile_listbox.curselection()
        if not selection:
            return
        self.apply_profile_details(self.profiles[selection[0]])

    def open_selected_profile_folder(self) -> None:
        if not self.selected_profile_name:
            messagebox.showinfo(APP_TITLE, "Сначала выбери профиль слева.")
            return
        profile_dir = PROFILES_DIR / self.selected_profile_name
        if profile_dir.exists():
            os.startfile(profile_dir)

    def resolve_project_dir(self) -> Path:
        raw = self.project_dir_var.get().strip().strip('"')
        if not raw:
            raise RuntimeError("Choose a project folder first. Devin will open inside that folder.")

        project_dir = Path(raw).expanduser()
        if not project_dir.exists():
            raise RuntimeError(f"Project folder was not found: {project_dir}")
        if not project_dir.is_dir():
            raise RuntimeError(f"Project path is not a folder: {project_dir}")
        return project_dir.resolve()

    def choose_project_folder(self) -> None:
        current_raw = self.project_dir_var.get().strip()
        initial_dir = Path(current_raw) if current_raw else BASE_DIR.parent
        if not initial_dir.exists() or not initial_dir.is_dir():
            initial_dir = BASE_DIR.parent

        selected_dir = filedialog.askdirectory(
            parent=self,
            title="Choose Project Folder For Devin",
            initialdir=str(initial_dir),
            mustexist=True,
        )
        if not selected_dir:
            return

        self.project_dir_var.set(selected_dir)
        self._save_form_settings()
        self.status_var.set(f"Project folder: {selected_dir}")
        self.log(f"Selected Devin project folder: {selected_dir}")

    def open_project_folder(self) -> None:
        try:
            project_dir = self.resolve_project_dir()
        except Exception as exc:
            messagebox.showinfo(APP_TITLE, str(exc))
            return
        os.startfile(project_dir)

    def clear_prompt(self) -> None:
        self.prompt_text.delete("1.0", "end")

    def clear_prompt_output(self) -> None:
        self.prompt_output_text.delete("1.0", "end")

    def set_prompt_output(self, message: str) -> None:
        self.prompt_output_text.delete("1.0", "end")
        self.prompt_output_text.insert("1.0", message)
        self.prompt_output_text.see("1.0")

    def set_prompt_busy(self, is_busy: bool) -> None:
        self.prompt_busy = is_busy
        self.send_prompt_button.configure(state="disabled" if is_busy else "normal")

    def send_prompt_to_devin(self) -> None:
        if self.prompt_busy:
            messagebox.showinfo(APP_TITLE, "A Devin prompt is already running.")
            return
        if not self.selected_profile_name:
            messagebox.showinfo(APP_TITLE, "Select a profile first.")
            return

        prompt = self.prompt_text.get("1.0", "end").strip()
        if not prompt:
            messagebox.showinfo(APP_TITLE, "Enter a prompt first.")
            return

        try:
            devin_exe = resolve_devin_exe()
            project_dir = self.resolve_project_dir()
            self._save_form_settings()
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return

        profile_name = self.selected_profile_name
        self.set_prompt_busy(True)
        self.status_var.set(f"Running Devin prompt for {profile_name}...")
        self.set_prompt_output(
            f"Sending prompt to Devin...\n\nProfile: {profile_name}\nProject folder: {project_dir}\n"
        )
        self.log(f"Sending GUI prompt to Devin with profile '{profile_name}' in {project_dir}.")

        def worker() -> None:
            try:
                response = run_devin_print_prompt(devin_exe, profile_name, project_dir, prompt)
                self.background_queue.put(("prompt_ok", response))
            except Exception as exc:
                self.background_queue.put(("prompt_error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def launch_selected_profile_in_devin(self) -> None:
        if not self.selected_profile_name:
            messagebox.showinfo(APP_TITLE, "Select a profile first.")
            return

        profile = next((item for item in self.profiles if item["name"] == self.selected_profile_name), None)
        if profile is None:
            messagebox.showerror(APP_TITLE, "Selected profile was not found.")
            return

        try:
            devin_exe = resolve_devin_exe()
            git_bash_exe = resolve_git_bash_exe()
            project_dir = self.resolve_project_dir()
            self._save_form_settings()
            self_info = activate_profile_to_live(self.selected_profile_name)
            launch_command = build_launch_devin_bash_command(
                devin_exe,
                self.selected_profile_name,
                self_info.get("user_name") or profile.get("account_name") or self.selected_profile_name,
                project_dir,
            )
            subprocess.Popen(
                [str(git_bash_exe), "-c", launch_command],
                cwd=str(project_dir),
            )
            account_name = self_info.get("user_name") or profile.get("account_name") or self.selected_profile_name
            self.log(f"Opened Devin in Git Bash with profile '{self.selected_profile_name}' ({account_name}) in {project_dir}.")
            self.status_var.set(f"Devin opened in Git Bash on profile {self.selected_profile_name} in {project_dir}")
            self.refresh_profiles()
        except Exception as exc:
            self.log(f"Failed to open Devin on profile '{self.selected_profile_name}': {exc}")
            messagebox.showerror(APP_TITLE, str(exc))

    def start_auth_flow(self) -> None:
        profile_name = self.profile_name_var.get().strip()
        if not profile_name:
            messagebox.showinfo(APP_TITLE, "Введи имя профиля, например account-3.")
            return
        if self.auth_process is not None:
            messagebox.showinfo(APP_TITLE, "Сейчас уже открыт один процесс авторизации. Дождись его окончания.")
            return

        try:
            devin_exe = resolve_devin_exe()
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc))
            return

        login_cmd = build_login_cmd(devin_exe)
        self.log(f"Открываю окно Devin login для профиля '{profile_name}'.")
        self.status_var.set(f"Идёт авторизация профиля {profile_name}...")

        self.auth_profile_name = profile_name
        self.auth_process = subprocess.Popen(
            ["cmd.exe", "/c", str(login_cmd)],
            creationflags=subprocess.CREATE_NEW_CONSOLE,
            cwd=str(BASE_DIR),
        )
        self.after(1000, self._poll_auth_process)

    def _poll_auth_process(self) -> None:
        if self.auth_process is None:
            return
        return_code = self.auth_process.poll()
        if return_code is None:
            self.after(1000, self._poll_auth_process)
            return

        profile_name = self.auth_profile_name or ""
        self.auth_process = None
        self.auth_profile_name = None

        if return_code != 0:
            self.log(f"Авторизация профиля '{profile_name}' завершилась с кодом {return_code}.")
            self.status_var.set("Авторизация не завершилась успешно")
            messagebox.showwarning(APP_TITLE, "Окно Devin закрылось без успешного логина. Попробуй ещё раз.")
            return

        try:
            self_info = save_profile_from_live(profile_name)
        except Exception as exc:
            self.log(f"Логин прошёл, но профиль не сохранился: {exc}")
            self.status_var.set("Логин прошёл, но профиль не сохранился")
            messagebox.showerror(APP_TITLE, f"Логин завершился, но профиль не сохранился:\n{exc}")
            return

        self.log(f"Профиль '{profile_name}' сохранён. Аккаунт: {self_info.get('user_name', '-')}, Org: {self_info.get('org_id', '-')}")
        self.status_var.set(f"Профиль {profile_name} сохранён")
        self.refresh_profiles()
        messagebox.showinfo(APP_TITLE, f"Новый аккаунт сохранён как '{profile_name}'.")

    def _save_form_settings(self) -> None:
        self.settings.update(
            {
                "remote_host": self.host_var.get().strip(),
                "remote_user": self.user_var.get().strip(),
                "remote_password": self.password_var.get(),
                "remote_dir": self.remote_dir_var.get().strip(),
                "omniroute_url": self.omniroute_url_var.get().strip(),
                "project_dir": self.project_dir_var.get().strip(),
            }
        )
        save_settings(self.settings)

    def upload_selected_profile(self) -> None:
        if not self.selected_profile_name:
            messagebox.showinfo(APP_TITLE, "Сначала выбери профиль в списке слева.")
            return

        host = self.host_var.get().strip()
        user = self.user_var.get().strip()
        password = self.password_var.get()
        remote_dir = self.remote_dir_var.get().strip()
        if not host or not user or not password or not remote_dir:
            messagebox.showinfo(APP_TITLE, "Заполни хост, пользователя, пароль и папку на сервере.")
            return

        self._save_form_settings()
        profile_name = self.selected_profile_name
        self.status_var.set(f"Загружаю профиль {profile_name} в OmniRoute...")
        self.log(f"Начинаю загрузку профиля '{profile_name}' на сервер {user}@{host}...")

        def worker() -> None:
            try:
                message = upload_profile_to_server(profile_name, host, user, password, remote_dir)
                self.background_queue.put(("ok", message))
            except Exception as exc:
                self.background_queue.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def open_omniroute(self) -> None:
        self._save_form_settings()
        url = self.omniroute_url_var.get().strip()
        if not url:
            messagebox.showinfo(APP_TITLE, "Заполни ссылку OmniRoute.")
            return
        webbrowser.open(url)

    def _drain_queue(self) -> None:
        while True:
            try:
                kind, payload = self.background_queue.get_nowait()
            except queue.Empty:
                break
            if kind == "ok":
                self.log(payload)
                self.status_var.set("Профиль загружен в OmniRoute")
                self.refresh_profiles()
                messagebox.showinfo(APP_TITLE, payload)
            elif kind == "prompt_ok":
                self.set_prompt_busy(False)
                self.set_prompt_output(payload)
                self.log("Devin prompt completed successfully.")
                self.status_var.set("Devin prompt completed")
            elif kind == "prompt_error":
                self.set_prompt_busy(False)
                self.set_prompt_output(f"Error:\n{payload}")
                self.log(f"Devin prompt failed: {payload}")
                self.status_var.set("Devin prompt failed")
            else:
                self.log(f"Ошибка: {payload}")
                self.status_var.set("Ошибка загрузки в OmniRoute")
                messagebox.showerror(APP_TITLE, payload)
        self.after(300, self._drain_queue)


def main() -> None:
    app = DevinGui()
    app.mainloop()


if __name__ == "__main__":
    main()
