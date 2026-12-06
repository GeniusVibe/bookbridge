#!/usr/bin/env python3
import json, os, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
try:
    cfg = json.loads((ROOT / "config.json").read_text())["integrations"]["google_cli"]
    node, entry_rel, state_rel = cfg["node"], cfg["entry"], cfg["state_directory"]
    if not node or not entry_rel: raise KeyError("node/entry")
    npath, epath, spath = ROOT/node, (ROOT/entry_rel).resolve(), (ROOT/state_rel).resolve()
    if not epath.is_relative_to(ROOT) or not spath.is_relative_to(ROOT): raise ValueError("path escape")
    if not npath.is_file() or not os.access(npath, os.X_OK): raise FileNotFoundError("node")
    if not epath.is_file(): raise FileNotFoundError("entry")
    spath.mkdir(mode=0o700, parents=True, exist_ok=True); spath.chmod(0o700)
    pol = spath/"tools_policy.toml"
    pol.write_text('[[rule]]\ntoolName = "*"\ndecision = "deny"\npriority = 999\n')
    env = {k: os.environ[k] for k in ("HOME","PATH","TMPDIR","LANG","LC_ALL","TERM","USER","SHELL") if k in os.environ}
    env["GEMINI_CLI_HOME"] = str(spath)
    print("Запустится официальный CLI. Выберите «Sign in with Google» вручную.")
    print("Внимание: вход в CLI пока не подтверждает интеграцию перевода документов BookBridge.")
    with tempfile.TemporaryDirectory(prefix="bb_google_", dir=spath) as ws:
        Path(ws).chmod(0o700)
        rc = subprocess.call([str(npath), str(epath), "--admin-policy", str(pol)], cwd=ws, env=env, shell=False)
    if rc != 0: raise RuntimeError("CLI exit")
except Exception as e:
    try: input(f"Ошибка: {e.__class__.__name__}. Нажмите Enter.")
    except EOFError: pass
    sys.exit(1)
