"""配置模板和可写题库的安装与定位。"""
import json
import os
from pathlib import Path
import shutil
import tempfile
import time


def seed_file(source, target):
    if target.is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=target.parent)
    os.close(fd)
    try:
        shutil.copyfile(source, name)
        try:
            if os.name == 'nt':
                os.rename(name, target)
            else:
                os.link(name, target)
        except FileExistsError:
            pass
    finally:
        Path(name).unlink(missing_ok=True)


def write_config(path, data):
    data = dict(data)
    path = Path(path)
    if path.is_file():
        backup = path.with_name(path.name + '.bak_' + time.strftime('%Y%m%d_%H%M%S'))
        shutil.copy2(path, backup)
    fd, name = tempfile.mkstemp(dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def setup_config(cfg, runtime, resources, frozen):
    runtime, resources = Path(runtime), Path(resources)
    cfg = dict(cfg)
    external = Path(cfg.get('exam_project_dir') or '../extract')
    if not external.is_absolute():
        external = runtime / external
    if not frozen or (Path(cfg.get('exam_project_dir') or '').is_absolute()
                      and (external / 'exam.py').is_file()):
        cfg['exam_project_dir'] = os.fspath(external.resolve())
        return cfg
    bundled = resources / 'extract_defaults'
    editable = runtime / 'extract'
    for source in bundled.rglob('*'):
        if source.is_file():
            seed_file(source, editable / source.relative_to(bundled))
    cfg['exam_project_dir'] = os.fspath(editable)
    return cfg


def ai_key(config):
    name = config.get('api_key_env') or 'DEEPSEEK_API_KEY'
    return (config.get('api_key') or os.environ.get(name, '')).strip()
