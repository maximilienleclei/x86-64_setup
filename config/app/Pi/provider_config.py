"""Host-side provider credentials and per-launch gateway capabilities."""
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time


def local_compaction(context):
    """Keep Pi's local-model history/output budgets inside a window of this size."""
    output=min(8192,context//4)
    reserve=min(16384,output+max(1024,context//8))
    recent=min(20000,context//(8 if context<=32768 else 4))
    return {'reserveTokens':reserve,'keepRecentTokens':recent}


def configure_local_compaction(root,contexts):
    """Write compaction budgets for each local preset; contexts maps model ID to window."""
    root=Path(root)
    for path in (root/'config/settings.json',root/'home/.pi-agent/settings.json',root/'home/.pi-agent-sandbox/settings.json'):
        if not path.exists():continue
        data=json.loads(path.read_text())
        overrides=data.setdefault('compaction',{}).setdefault('modelOverrides',{})
        for stale in [key for key in overrides if key.startswith('local/')]:del overrides[stale]
        for model,context in contexts.items():
            overrides['local/'+model]=local_compaction(context)
        temporary=path.with_suffix('.tmp')
        temporary.write_text(json.dumps(data,indent=2)+'\n');temporary.replace(path)


def key_path(root):
    return Path(root) / 'secrets/anthropic-api-key'


def validate_key(value):
    if not isinstance(value, str) or not 16 <= len(value) <= 4096 or not value.isascii() or any(not 33 <= ord(c) <= 126 for c in value):
        raise ValueError('Enter a nonempty Anthropic API key without whitespace.')
    return value


def save_key(root, value):
    value = validate_key(value)
    path = key_path(root)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.parent.chmod(0o700)
    temporary = path.with_name('.anthropic-' + secrets.token_hex(12))
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as stream:
            stream.write(value + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def read_key(root):
    path = key_path(root)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        raise ValueError('Anthropic key is not configured. Run pi --set-anthropic-key.') from None
    with os.fdopen(fd) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError('Anthropic key must be a private file owned by this user (mode 600).')
        return validate_key(stream.read(4098).strip())


def process_start(pid):
    return (Path('/proc') / str(pid) / 'stat').read_text().rsplit(')', 1)[1].split()[19]


APPROVER = re.compile(r'remote:[0-9a-f]{8}')


def approvals_socket(root):
    """Where Pi Remote's hub answers the gateway's approval questions: inside
    run/provider-sessions, which the sandbox hides, so Pi can't reach it."""
    return Path(root) / 'run/provider-sessions/remote-approvals.sock'


def mirror_socket(root):
    """Where the gateway relays desktop sessions (remote.ts) to Pi Remote's hub."""
    return Path(root) / 'run/provider-sessions/remote-mirror.sock'


def create_session(root, provider, approver=None):
    """A gateway capability for one launcher process. APPROVER, set by the
    launcher only (outside the sandbox), sends this session's approval
    questions to Pi Remote's hub ('remote:<hub session id>') instead of the
    desktop's dialog."""
    if provider not in ('local', 'anthropic', 'free'):
        raise ValueError('Choose local, anthropic or free.')
    if approver is not None and not APPROVER.fullmatch(approver):
        raise ValueError('Unknown approver.')
    folder = Path(root) / 'run/provider-sessions'
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder.chmod(0o700)
    # Retire capabilities whose launcher process has exited.
    for path in folder.glob('*.json'):
        try:
            data = json.loads(path.read_text())
            alive = process_start(data['pid']) == data['process_start']
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            alive = False
        if not alive:
            path.unlink(missing_ok=True)
    token = secrets.token_urlsafe(32)
    pid = os.getpid()
    fd = os.open(folder / (token + '.json'), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as stream:
        record = {'provider': provider, 'pid': pid, 'process_start': process_start(pid), 'created_at': time.time()}
        if approver:
            record['approver'] = approver
        json.dump(record, stream)
    return token


def session_provider(root, token):
    return session_info(root, token)['provider']


def session_info(root, token):
    """The live session's record (provider, and approver when the hub started it)."""
    if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{40,80}', token):
        raise ValueError('Start Pi through its launcher to obtain a gateway session.')
    path = Path(root) / 'run/provider-sessions' / (token + '.json')
    try:
        data = json.loads(path.read_text())
        if data['provider'] not in ('local', 'anthropic', 'free') or process_start(data['pid']) != data['process_start']:
            raise ValueError()
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        raise ValueError('Gateway session is no longer active. Start a new Pi session.') from None
    return data
