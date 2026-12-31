"""Validated live configuration, version history and endpoint-bound credentials."""
import base64
import ctypes
import hashlib
import json
import os
import re
import time
from pathlib import Path

from .common import read_json, write_json
from .config import Workflow, default_config


class Conflict(ValueError):
    pass


def protect(data, *, decrypt=False):
    """Use Windows DPAPI under the current OS user. No cleartext fallback."""
    if os.name != "nt":
        raise ValueError("仅 Windows 支持记住密钥。其他平台请使用环境变量或临时密钥。")
    from ctypes import wintypes as wt

    class Blob(ctypes.Structure):
        _fields_ = [("size", wt.DWORD), ("ptr", ctypes.c_void_p)]

    buf = ctypes.create_string_buffer(data)
    source, result = Blob(len(data), ctypes.addressof(buf)), Blob()
    api = ctypes.windll.crypt32
    call = api.CryptUnprotectData if decrypt else api.CryptProtectData
    if not call(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ValueError("无法访问 Windows 密钥，请重新输入。")
    try:
        return ctypes.string_at(result.ptr, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.ptr))


def endpoint(p):
    return [p.get("kind", "openai"), p.get("url", "").rstrip("/")]


class Workspace:
    def __init__(self, profile, config=None):
        self.managed = config is None
        self.path = Path(config).expanduser().resolve() if config else profile / "config.json"
        self.root = self.path.parent
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        (self.root / "skills").mkdir(exist_ok=True)
        self.versions = self.root / ("versions" if self.managed else "." + self.path.name + "-versions")
        self.versions.mkdir(exist_ok=True)
        self.library = self.root / "architectures"
        self.library.mkdir(exist_ok=True)
        self.secrets = {}
        self.current = None
        self.offline_fallback = False
        self.revision = ""
        self.warning = ""
        self.last = self.versions / "last-good.json"
        if not self.path.exists() and not self.last.exists():
            write_json(self.path, default_config())
        self.reload()

    def validate(self, config):
        if not isinstance(config, dict):
            raise ValueError("配置必须是 JSON 对象。")
        try:
            json.dumps(config, allow_nan=False)
            return Workflow(self.path, config, managed=self.managed)
        except (TypeError, AttributeError, KeyError, RecursionError) as e:
            raise ValueError("配置字段类型或格式有误。") from e

    def history(self):
        return sorted((p.stem for p in self.versions.glob("*.json") if p.stem.isdecimal()), reverse=True)

    def library_names(self):
        return sorted(p.stem for p in self.library.glob("*.json") if p.is_file() and not p.is_symlink())

    def design_path(self, name):
        if (not re.fullmatch(r"[\w\-][\w \-]{0,47}", name) or name.endswith(" ")
                or re.fullmatch(r"CON|PRN|AUX|NUL|COM\d|LPT\d", name, re.I)):
            raise ValueError("架构名请使用 1～48 个字母、数字、汉字、短横线、下划线或内部空格。")
        path = self.library / (name + ".json")
        if path.is_symlink() or self.library.is_symlink():
            raise ValueError("架构库路径无效。")
        return path

    def store_design(self, name, config, overwrite):
        path = self.design_path(name)
        if path.exists() and not overwrite:
            raise Conflict("架构名称已存在，请更换名称或确认覆盖。")
        wf = self.validate(config)
        write_json(path, {k: wf.data[k] for k in
                          ("workflow", "nodes", "outputs", "roles", "positions", "memory_role")
                          if k in wf.data})
        return self.library_names()

    def load_design(self, name, config):
        path = self.design_path(name)
        if not path.is_file():
            raise ValueError("架构不存在。")
        return self.apply_design(read_json(path), config)

    def apply_design(self, data, config):
        if not isinstance(data, dict) or not isinstance(data.get("workflow"), dict):
            raise ValueError("架构文件缺少 workflow。")
        if set(data) - {"workflow", "nodes", "outputs", "positions", "roles", "memory_role"}:
            raise ValueError("只可导入独立架构文件。完整配置请从工作台设置导入。")
        base = self.validate(config).data
        for k in ("workflow", "nodes", "outputs", "positions", "roles", "memory_role"):
            if k in data:
                base[k] = data[k]
            elif k in ("nodes", "outputs", "positions"):
                base.pop(k, None)
        return self.validate(base).data

    def read_version(self, version):
        if version not in self.history():
            raise ValueError("找不到这个历史版本。")
        return read_json(self.versions / (version + ".json"))

    def _archive(self, wf):
        if self.last.exists():
            try:
                prev = read_json(self.last)
            except (OSError, ValueError):
                prev = None
            if prev == wf.data:
                return
            if prev:
                write_json(self.versions / (str(time.time_ns()) + ".json"), prev)
                for stamp in self.history()[30:]:
                    (self.versions / (stamp + ".json")).unlink(missing_ok=True)
        write_json(self.last, wf.data)

    def reload(self):
        try:
            raw = self.path.read_bytes() if self.path.is_file() else b""
            self.revision = hashlib.sha256(raw).hexdigest()
            wf = self.validate(json.loads(raw.decode("utf-8-sig")))
        except (ValueError, OSError, RecursionError) as exc:
            if not self.current:
                try:
                    self.current = self.validate(read_json(self.last))
                except (ValueError, OSError, RecursionError):
                    # A deleted skill can invalidate both files on restart. Keep
                    # them intact until the user restores the dependency.
                    self.current = self.validate(default_config())
                    self.offline_fallback = True
            mode = "临时使用离线演示，原文件未改动" if self.offline_fallback else "继续使用有效版本"
            self.warning = f"配置未生效，{mode}。{exc}"
        else:
            if self.current is None or wf.data != self.current.data:
                self._archive(wf)
            self.current, self.warning, self.offline_fallback = wf, "", False
        return self.current

    def save(self, config, revision, secrets=None):
        self.reload()
        if self.revision != revision:
            raise Conflict("配置已在其他位置更改，请重新载入后再保存。")
        wf = self.validate(config)
        pending = dict(self.secrets)
        vault = self.vault()
        providers = wf.data["providers"]
        for values in (pending, vault):
            for name in list(values):
                if name not in providers or values[name][0] != endpoint(providers[name]):
                    del values[name]
        for name, spec in (secrets or {}).items():
            if name not in providers:
                raise ValueError("连接不存在")
            dest = endpoint(providers[name])
            key = spec["key"].strip()
            if not key.isascii() or any(c.isspace() for c in key):
                raise ValueError("密钥仅支持无空白字符的 ASCII 文本。")
            pending.pop(name, None)
            vault.pop(name, None)
            if key and spec.get("remember"):
                vault[name] = [dest, base64.b64encode(protect(key.encode())).decode()]
            elif key:
                pending[name] = [dest, key]
        if vault != self.vault():
            write_json(self.root / "vault.json", vault)
        write_json(self.path, wf.data)
        self.secrets = pending
        return self.reload()

    def vault(self):
        path = self.root / "vault.json"
        return read_json(path) if self.managed and path.exists() else {}

    def key(self, name, provider):
        dest = endpoint(provider)
        if name in self.secrets and self.secrets[name][0] == dest:
            return self.secrets[name][1], "临时"
        vault = self.vault()
        if name in vault and vault[name][0] == dest:
            try:
                return protect(base64.b64decode(vault[name][1]), decrypt=True).decode(), "已记住"
            except ValueError:
                return "", "需重填"
        env = provider.get("key_env")
        if env:
            # Web edits cannot send an arbitrary server environment value to a new URL.
            bindings = self.root / "env.json"
            if self.managed and (not bindings.exists() or read_json(bindings).get(env) != dest[1]):
                return "", "未绑定"
            value = os.environ.get(env, "")
            return value, "环境变量" if value else "未设置"
        return "", "未填写"

    def keys(self, wf):
        return {name: self.key(name, p)[0] for name, p in wf.data["providers"].items()}

    def info(self):
        wf = self.reload()
        return {"config": wf.data, "revision": self.revision, "warning": self.warning,
                "versions": self.history(), "path": str(self.path), "skills": wf.skills.names(),
                "remember": os.name == "nt",
                "keys": {name: self.key(name, p)[1] for name, p in wf.data["providers"].items()}}

