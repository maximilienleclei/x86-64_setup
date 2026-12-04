#!/usr/bin/env python3
"""Run Pi with local inference; Claude models are available in /model after per-session host approval."""
import argparse
import hashlib
import getpass
import importlib.util
import tarfile
import fcntl
import json
import os
from pathlib import Path
import secrets
import signal
import re
import shutil
import subprocess
import sys
import time
import urllib.request

ASSETS = Path(__file__).resolve().parent
ROOT = Path(os.environ.get('PI_HOME', '/home/max/app/Pi'))
PACKAGE = '@earendil-works/pi-coding-agent'
IMAGE = 'docker.io/searxng/searxng:latest'
CONTAINER = os.environ.get('PI_CONTAINER', 'pi-searxng')
SEARCH_PORT = int(os.environ.get('PI_SEARCH_PORT', '18088'))
UNIT = os.environ.get('PI_UNIT', 'pi-gateway')
UNIT_DIR = Path('/home/max/.config/systemd/user')
LLM_SCRIPT = Path(os.environ.get('PI_LLM', '/usr/local/lib/x86-64-setup-llm/llm.py'))
# Pi starts on this Claude model; --model PRESET starts on a local preset instead.
DEFAULT_MODEL = 'claude-opus-5-5'


def provider_config():
    spec = importlib.util.spec_from_file_location('pi_provider_config', ASSETS/'provider_config.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def llm_script():
    for path in (LLM_SCRIPT, ASSETS.parent/'llm/llm.py'):
        if path.is_file():
            return path
    return None


def llm_output(*arguments):
    script = llm_script()
    if script is None:
        return None
    result = subprocess.run([sys.executable, str(script), *arguments], capture_output=True, text=True, timeout=60)
    return result.stdout if result.returncode == 0 else None


def local_presets():
    """Every selectable local preset, as reported by the LLM controller."""
    try:
        return json.loads(llm_output('profiles', '--json') or '[]')
    except (ValueError, OSError, subprocess.SubprocessError):
        return []


def preset_entry(preset):
    speed = f' | ~{preset["tps"]:.0f} tok/s' if preset.get('tps') else ''
    context = preset['context']
    return {'id': preset['name'],
            'name': f'{preset["model"]} | {context // 1024}K | MTP{preset["mtp"]}{speed}',
            'reasoning': True, 'input': ['text'], 'contextWindow': context, 'maxTokens': min(8192, context // 4),
            'cost': {'input': 0, 'output': 0, 'cacheRead': 0, 'cacheWrite': 0},
            'compat': {'supportsDeveloperRole': False}}


def ensure_models():
    """Write Pi's model list; return the local preset names."""
    path = ROOT/'config/models.json'
    template = json.loads((ASSETS/'models.json').read_text())
    data = json.loads(path.read_text()) if path.exists() else template
    providers = data.setdefault('providers', {})
    for name in ('local', 'anthropic'):
        target = providers.setdefault(name, template['providers'][name].copy())
        old_key = target.get('apiKey', '')
        if name == 'anthropic' and isinstance(old_key, str) and old_key.startswith('sk-ant-') and not provider_config().key_path(ROOT).exists():
            provider_config().save_key(ROOT, old_key)
        for key in ('baseUrl', 'api', 'apiKey'):
            target[key] = template['providers'][name][key]
    presets = local_presets()
    if presets:
        providers['local']['models'] = [preset_entry(preset) for preset in presets]
        provider_config().configure_local_compaction(ROOT, {preset['name']: preset['context'] for preset in presets})
    write_json(path, data)
    return {preset['name'] for preset in presets}


def sync_runtime_assets():
    changed = False
    for name in ('gateway.py', 'provider_config.py', 'inside.sh', 'config/web.ts', 'config/llm.ts', 'config/remote.ts'):
        source, target = ASSETS/Path(name).name, ROOT/name
        if not target.exists() or source.read_bytes() != target.read_bytes():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            changed = True
    return changed


def run(args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, indent=2)+'\n');temp.replace(path)


def ensure_gateway_unit():
    unit = UNIT_DIR / (UNIT + '.service')
    content = (ASSETS/'gateway.service').read_text().replace('/home/max/app/Pi', str(ROOT)).replace(
        '[Service]', '[Service]\nEnvironment=PI_HOME='+str(ROOT)+' PI_SEARCH_PORT='+str(SEARCH_PORT))
    if not unit.exists() or unit.read_text() != content:
        unit.parent.mkdir(parents=True, exist_ok=True)
        unit.write_text(content)
        run(['systemctl', '--user', 'daemon-reload'])


def ensure_free_bridge_unit():
    unit=UNIT_DIR/(UNIT+'-bridge.service')
    content=(ASSETS/'gateway-bridge.service').read_text().replace('/home/max/app/Pi',str(ROOT))
    if not unit.exists() or unit.read_text()!=content:
        unit.parent.mkdir(parents=True,exist_ok=True);unit.write_text(content)
        run(['systemctl','--user','daemon-reload'])
    run(['systemctl','--user','start',UNIT+'-bridge.service'])


def dependencies():
    missing = [name for name in ('podman','bwrap','socat','zenity','rg','fd','git') if not shutil.which(name)]
    if missing:
        raise RuntimeError('Missing system packages: '+', '.join(missing)+'. Install the repository package configuration first.')
    for filename in ('/etc/subuid','/etc/subgid'):
        if not Path(filename).exists() or not any(line.startswith('max:') and int(line.split(':')[2]) >= 65536 for line in Path(filename).read_text().splitlines() if line and not line.startswith('#')):
            raise RuntimeError(f'{filename} needs a subordinate ID range for max before rootless Podman can run.')


def install_node(update=False):
    if (ROOT/'node/bin/node').exists() and not update:return
    print('Installing current Node.js LTS...',flush=True)
    with urllib.request.urlopen('https://nodejs.org/dist/index.json',timeout=30) as response:
        release=next(r for r in json.load(response) if r.get('lts') and 'linux-x64' in r['files'])
    version=release['version'];name=f'node-{version}-linux-x64.tar.xz';base=f'https://nodejs.org/dist/{version}/'
    with urllib.request.urlopen(base+'SHASUMS256.txt',timeout=30) as response:
        checksums=dict((line.split()[1],line.split()[0]) for line in response.read().decode().splitlines() if len(line.split())==2)
    archive=ROOT/name
    with urllib.request.urlopen(base+name,timeout=120) as response, archive.open('wb') as output:
        shutil.copyfileobj(response,output)
    with archive.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
    if digest!=checksums[name]:raise RuntimeError('Node archive checksum mismatch.')
    staging=ROOT/'node-extract';staging.mkdir(exist_ok=True)
    with tarfile.open(archive) as package:package.extractall(staging,filter='data')
    extracted=staging/name.removesuffix('.tar.xz')
    if (ROOT/'node').exists():(ROOT/'node').rename(ROOT/('node-previous-'+str(time.time_ns())))
    extracted.rename(ROOT/'node');archive.unlink();staging.rmdir()


def install(update=False):
    dependencies()
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT/'setup.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for folder in ('runtime','config','home','run','logs','searxng'):
            (ROOT/folder).mkdir(parents=True, exist_ok=True)
        install_pi(update)
        python = ROOT/'venv/bin/python'
        if not python.exists():run([sys.executable,'-m','venv',str(ROOT/'venv')])
        valid = subprocess.run([str(python),'-c','import aiohttp,bs4'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        if update or not valid:
            print('Installing gateway dependencies...', flush=True)
            run([str(python),'-m','pip','install','--upgrade','aiohttp','beautifulsoup4'])
        for name in ('gateway.py','provider_config.py','inside.sh'):
            shutil.copy2(ASSETS/name,ROOT/name)
        for name in ('web.ts','llm.ts','remote.ts','settings.json'):
            target=ROOT/'config'/name
            if name!='settings.json' or not target.exists():shutil.copy2(ASSETS/name,target)
        model_config=ROOT/'config/models.json'
        if not model_config.exists():shutil.copy2(ASSETS/'models.json',model_config)
        ensure_models()
        settings=ROOT/'searxng/settings.yml'
        if not settings.exists():settings.write_text((ASSETS/'searxng.yml').read_text().replace('GENERATE_ON_INSTALL',secrets.token_hex(32)))
        ensure_gateway_unit()
        if update or subprocess.run(['podman','image','exists',IMAGE]).returncode:
            print('Pulling current SearXNG image...',flush=True);run(['podman','pull',IMAGE])
        # Recreate our container after bootstrap: an old one can outlive a wiped home.
        ensure_container(recreate=True)
        version=json.loads((pi_release()/'node_modules'/PACKAGE/'package.json').read_text())['version']
        image=subprocess.check_output(['podman','image','inspect','--format','{{.Id}}',IMAGE],text=True).strip()
        write_json(ROOT/'installed.json',{'pi':version,'node':subprocess.check_output([str(ROOT/'node/bin/node'),'--version'],text=True).strip(),'searxng_image':image,'installed_at':time.time()})
        run(['systemctl','--user','try-restart',UNIT+'.service'])
        print(f'Pi {version} ready. Installed versions are recorded, not pinned.',flush=True)


def ensure_container(recreate=False):
    # A container keeps the settings folder it was created with: recreate it once
    # that folder moves (~/app/pi became ~/app/Pi) or disappears.
    settings=str(ROOT/'searxng')
    if subprocess.run(['podman','container','exists',CONTAINER]).returncode==0:
        if not recreate:
            mounts=subprocess.run(['podman','container','inspect','--format','{{range .Mounts}}{{.Source}}\n{{end}}',CONTAINER],
                                  capture_output=True,text=True).stdout.split()
            if settings in mounts:
                return
        run(['podman','rm','-f',CONTAINER])
    run(['podman','create','--name',CONTAINER,'--userns=keep-id:uid=977,gid=977',
         '--publish',f'127.0.0.1:{SEARCH_PORT}:8080','--volume',settings+':/etc/searxng:rw',IMAGE])


def pi_release():
    try:
        version=(ROOT/'runtime/install/current-version').read_text().strip()
    except FileNotFoundError:
        return None
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]*',version):
        raise RuntimeError('Invalid Pi managed release version.')
    return ROOT/'runtime/install/releases'/version


def install_pi(update=False):
    for folder in ('home','runtime'):
        (ROOT/folder).mkdir(parents=True,exist_ok=True)
    install_node(update)
    release=pi_release()
    if not update and (ROOT/'runtime/bin/pi').is_file() and release and (release/'node_modules/.bin/pi').is_file():
        return
    print('Installing Pi using https://pi.dev/install.sh ...',flush=True)
    env={**os.environ, 'HOME':str(ROOT/'home'),
         'PI_CODING_AGENT_DIR':str(ROOT/'runtime'),
         'PATH':str(ROOT/'node/bin')+':/usr/bin',
         'npm_config_fetch_timeout':'30000', 'npm_config_fetch_retries':'2'}
    for key in ('PI_MANAGED_INSTALL_ROOT','PI_LEGACY_INSTALL','PI_INSTALLER_API_BASE'):
        env.pop(key,None)
    run(['/bin/bash','-o','pipefail','-c',
         'curl -fsSL --connect-timeout 15 --max-time 120 https://pi.dev/install.sh | sh'],
        env=env,start_new_session=True)
    release=pi_release()
    if not release or not (release/'node_modules/.bin/pi').is_file():
        raise RuntimeError('Official Pi installer did not produce a managed executable.')


def runtime_ready():
    required = ('installed.json', 'node/bin/node', 'runtime/bin/pi',
                'venv/bin/python', 'gateway.py', 'inside.sh',
                'config/models.json', 'config/settings.json', 'config/web.ts',
                'searxng/settings.yml')
    release=pi_release()
    return bool(release and (release/'node_modules/.bin/pi').is_file()
                and all((ROOT/name).is_file() for name in required))


def sandbox_command(workspace, arguments, readonly=False, model=None, token=None, provider='anthropic'):
    # Host files retain their real paths and normal user permissions.
    command=['bwrap','--unshare-all','--die-with-parent','--new-session','--cap-drop','ALL','--clearenv',
        '--ro-bind' if readonly else '--bind','/','/',
        '--proc','/proc','--dev','/dev']
    if readonly:
        command += ['--bind',str(ROOT/'home'),str(ROOT/'home'),'--tmpfs','/tmp']
    command += ['--tmpfs',str(ROOT/'secrets'),'--tmpfs',str(ROOT/'run/provider-sessions')]
    command += ['--chdir',str(workspace),
        '--setenv','HOME','/home/max','--setenv','USER','max','--setenv','PATH','/usr/bin',
        '--setenv','PI_RUNTIME_DIR',str(ROOT),
        '--setenv','TERM',os.environ.get('TERM','xterm-256color'),'--setenv','LANG','C.UTF-8',
        '/bin/bash',str(ROOT/'inside.sh')]
    # Clipboard helpers need the graphical session even inside the sandbox.
    position=command.index('/bin/bash')
    desktop_env=[]
    for name in ('WAYLAND_DISPLAY','DISPLAY','XDG_RUNTIME_DIR','XAUTHORITY',
                 'DBUS_SESSION_BUS_ADDRESS','SSH_CONNECTION','SSH_CLIENT',
                 'MOSH_CONNECTION','PI_CLIPBOARD_OSC52'):
        if name in os.environ:desktop_env += ['--setenv',name,os.environ[name]]
    command[position:position]=desktop_env
    if token:
        position = command.index('/bin/bash')
        command[position:position] = ['--setenv', 'PI_GATEWAY_TOKEN', token,
            '--setenv', 'PI_SELECTED_PROVIDER', provider, '--setenv', 'PI_SELECTED_MODEL', model or DEFAULT_MODEL]
    return command+arguments


def free_command(workspace,arguments,model,token,provider='anthropic'):
    return ['/usr/bin/env','--chdir='+str(workspace),'PI_FREE=1',
            'PI_RUNTIME_DIR='+str(ROOT),'PI_GATEWAY_TOKEN='+token,
            'PI_SELECTED_PROVIDER='+provider,'PI_SELECTED_MODEL='+model,'/bin/bash',str(ROOT/'inside.sh'),*arguments]


def other_local_sessions(sessions):
    """Count live local pi sessions; a session holds a lock on its file while it runs."""
    alive=0
    for path in sessions.glob('*'):
        with path.open('a') as stream:
            try:fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:alive+=1;continue
        path.unlink(missing_ok=True)
    return alive


def stop_local_model():
    """The last session is gone: give back the models this machine used (the other machine may still use ours)."""
    script=llm_script()
    if script:
        print('Releasing the local models...',flush=True)
        subprocess.run([sys.executable,str(script),'release'])


def run_session(command):
    """Run the sandbox; when the last session ends, stop the model server it loaded."""
    sessions=ROOT/'run/local-sessions';sessions.mkdir(parents=True,exist_ok=True)
    marker=(sessions/str(os.getpid())).open('w');fcntl.flock(marker,fcntl.LOCK_EX)
    child=subprocess.Popen(command)
    signal.signal(signal.SIGINT,signal.SIG_IGN)  # the TUI handles Ctrl+C itself
    for number in (signal.SIGTERM,signal.SIGHUP):
        signal.signal(number,lambda n,_:child.send_signal(n))
    code=child.wait()
    marker.close();(sessions/str(os.getpid())).unlink(missing_ok=True)
    if not other_local_sessions(sessions):stop_local_model()
    sys.exit(code)


def launch(workspace, arguments, readonly=False, model=None, free=False):
    if free and readonly:raise RuntimeError('--free cannot be combined with --read-only.')
    workspace=Path(workspace).resolve()
    if not workspace.is_dir():
        raise RuntimeError('Choose an existing directory.')
    if not runtime_ready():install()
    for folder in ('home','run','logs'):
        (ROOT/folder).mkdir(parents=True,exist_ok=True)
    (ROOT/'secrets').mkdir(parents=True,exist_ok=True,mode=0o700)
    changed=sync_runtime_assets()
    local=ensure_models()
    model=model or DEFAULT_MODEL
    provider='local' if model in local else 'anthropic'
    # Import only GUI variables needed for host-side approval dialogs.
    keys=[key for key in ('DISPLAY','WAYLAND_DISPLAY','XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS') if key in os.environ]
    if keys:run(['systemctl','--user','import-environment',*keys])
    ensure_gateway_unit()
    if changed:run(['systemctl','--user','try-restart',UNIT+'.service'])
    run(['systemctl','--user','start',UNIT+'.service'])
    ensure_container()
    run(['podman','start',CONTAINER],stdout=subprocess.DEVNULL)
    for _ in range(50):
        if (ROOT/'run/gateway.sock').exists():break
        time.sleep(.1)
    else:raise RuntimeError('Gateway did not start. See journalctl --user -u pi-gateway.')
    # Pi Remote's hub names itself; its sessions' approvals then go to the phone.
    token=provider_config().create_session(ROOT,'free' if free else 'local',os.environ.get('PI_APPROVER') or None)
    if free:
        ensure_free_bridge_unit()
        run_session(free_command(workspace,arguments,model,token,provider))
    else:
        run_session(sandbox_command(workspace,arguments,readonly,model,token,provider))


def main():
    parser=argparse.ArgumentParser(prog='pi',description=__doc__,allow_abbrev=False)
    parser.add_argument('--install-runtime',action='store_true',help='Install Pi through its official installer (machine setup)')
    parser.add_argument('--setup',action='store_true',help='Install missing runtime components')
    parser.add_argument('--update',action='store_true',help='Explicitly fetch current upstream versions')
    parser.add_argument('--read-only',action='store_true',help='Make host files read-only, except Pi state and temporary files')
    parser.add_argument('--free',action='store_true',help='Run directly on the host with internet, project trust and no gateway approval prompts')
    parser.add_argument('--model',help='Starting model: a local preset or a Claude model (default: '+DEFAULT_MODEL+'). Switch to any local or Claude model in /model')
    parser.add_argument('--workspace',help='Working directory; defaults to the current directory')
    parser.add_argument('--set-anthropic-key',action='store_true',help='Securely save an API key from a hidden prompt or ANTHROPIC_API_KEY')
    parser.add_argument('--providers',action='store_true',help='Show provider choices without starting a session')
    args,extra=parser.parse_known_args()
    if args.free and args.read_only:parser.error('--free cannot be combined with --read-only.')
    if not args.free and ('--api-key' in extra or any(x.startswith('--api-key=') for x in extra)):
        parser.error('Use --set-anthropic-key instead of passing an API key in command-line arguments.')
    if args.set_anthropic_key:
        value=os.environ.get('ANTHROPIC_API_KEY')
        if not value:
            if not sys.stdin.isatty():raise RuntimeError('Use a terminal for the hidden key prompt, or set ANTHROPIC_API_KEY for this command.')
            value=getpass.getpass('Anthropic API key: ')
        try:provider_config().save_key(ROOT,value)
        except ValueError as error:raise RuntimeError(str(error)) from None
        print('Anthropic API key saved privately. Pick a Claude model in /model to use it.')
    elif args.providers:
        print('claude (default: '+DEFAULT_MODEL+'; host approval per session): '+('key configured' if provider_config().key_path(ROOT).exists() else 'run pi --set-anthropic-key'))
        print('local: choose a preset with /model; it loads then and stops when the last local session closes')
    elif args.install_runtime:install_pi()
    elif args.setup or args.update:install(args.update)
    else:
        workspace=args.workspace or os.getcwd()
        if not args.workspace and extra and not extra[0].startswith('-') and Path(extra[0]).is_dir():
            workspace=extra.pop(0)
        if args.free:launch(workspace,extra,args.read_only,args.model,free=True)
        else:launch(workspace,extra,args.read_only,args.model)


if __name__=='__main__':
    try:main()
    except (OSError,RuntimeError,subprocess.SubprocessError) as error:
        print(f'pi: {error}',file=sys.stderr);sys.exit(1)
