"""Livelux: chat de Twitch, YouTube y Kick con overlay, ruleta y voz."""
import asyncio, base64, collections, concurrent.futures, subprocess, webbrowser, ctypes, hashlib, io, http.server, json, math, os, queue, random, re, secrets, socket, ssl
import sys, tempfile, threading, time, urllib.parse, urllib.request
import tkinter as tk

APP, AUTHOR, PORT = 'Livelux', 'Luciano-D14', 8720
VERSION, REPO = '1.2', 'Luciano-D14/Livelux'      # subir VERSION en cada publicación
BASE = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(os.environ.get('APPDATA', os.path.expanduser('~')), APP)
AGENT = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130.0 Safari/537.36',
         'Accept-Language': 'en-US,en;q=0.9', 'Cookie': 'SOCS=CAI'}
BOTS = {'nightbot', 'streamelements', 'streamlabs', 'moobot', 'fossabot', 'botrix', 'kickbot'}
LAYOUT = dict(cx=2, cy=40, cw=28, ch=56, cf=30, cb=100, co=1, wx=50, wy=50, ws=60, wm=0, hd=1, cd=0, px=50, py=4)


local = threading.local()      # canal que sigue cada hilo
EMOTES7 = {}                    # 7TV: nombre -> imagen
SKIP = threading.Event()
SYMBOL = {'moderator': '⚔', 'broadcaster': '🎙', 'subscriber': '★', 'vip': '♛', 'verified': '✔', 'og': 'OG'}


def load_7tv(path):
    try:
        data = json.loads(web('https://7tv.io/v3/' + path))
        for e in (data.get('emote_set') or data).get('emotes') or []:
            EMOTES7[e['name']] = f"https:{e['data']['host']['url']}/1x.webp"
    except Exception:
        pass                    # el canal puede no tener 7TV


def add_7tv(parts):
    out = []
    for kind, value in parts:
        if kind != 't':
            out.append([kind, value])
            continue
        text = ''
        for word in re.split(r'(\s+)', value):
            if word in EMOTES7:
                out += [['t', text], ['i', EMOTES7[word]]]
                text = ''
            else:
                text += word
        out.append(['t', text])
    return [p for p in out if p[1]]


class State:
    def __init__(self):
        self.lock = threading.RLock()
        self.cfg = {'code': secrets.token_hex(4), 'channels': [], 'layout': dict(LAYOUT),
                    'admin': secrets.token_hex(8), 'theme': 'Oscuro', 'font': 'Segoe UI', 'names': 'Color',
                    'update': 'Preguntar', 'keys': {k: 'Ctrl+Alt+' + k for k in 'RUSLC'},
                    'muted': [], 'bots': 1, 'cmd': 1, 'words': '', 'voice': 0}
        try:
            with open(os.path.join(DATA, 'config.json'), encoding='utf-8') as f:
                self.cfg.update(json.load(f))
        except (OSError, ValueError):
            pass
        self.messages, self.last, self.people = [], 0, {}
        self.pinned, self.avatars, self.tunnel, self.public = None, {}, None, ''
        self.pool = concurrent.futures.ThreadPoolExecutor(2)
        self.spin = {'id': 0, 'winner': -1, 'names': [], 'at': 0}
        self.screen, self.speech = queue.Queue(), queue.Queue(maxsize=4)

    def save(self):
        with self.lock:
            os.makedirs(DATA, exist_ok=True)
            with open(os.path.join(DATA, 'config.json'), 'w', encoding='utf-8') as f:
                json.dump(self.cfg, f, ensure_ascii=False, indent=1)

    def push(self, item):
        with self.lock:
            self.last += 1
            item = dict(item, n=self.last)
            self.messages = (self.messages + [item])[-60:]
            return item

    def message(self, platform, user, text, color='#b491ff', mid='', uid='', parts=None, badges=(), photo=''):
        key = f'{platform}:{user}'
        words = [w.strip().lower() for w in self.cfg['words'].split(',') if w.strip()]
        if ((self.cfg['cmd'] and text.startswith('!')) or (self.cfg['bots'] and user.lower() in BOTS)
                or any(w in text.lower() for w in words)):
            return
        self.people[key] = time.time()
        item = dict(p=platform, u=user, c=color, id=mid, uid=uid, b=list(badges),
                    s=add_7tv(parts or [['t', text]]), a=photo or self.avatar(platform, user))
        item = self.push(item)
        self.screen.put(dict(item, channel=getattr(local, 'channel', '')))
        if self.cfg['voice'] and key not in self.cfg['muted']:
            if self.speech.full():
                self.speech.get_nowait()
            self.speech.put((key, f'{user} dice: {re.sub(r"https?://[^ ]+", "enlace", text)[:250]}'))

    def avatar(self, platform, user):
        """Foto de Twitch o Kick: se busca aparte y aparece desde el mensaje siguiente."""
        key = f'{platform}:{user}'.lower()
        if platform in ('TW', 'KICK') and key not in self.avatars:
            self.avatars[key] = ''
            self.pool.submit(self.lookup, platform, user.lower(), key)
        return self.avatars.get(key, '')

    def lookup(self, platform, user, key):
        try:
            if platform == 'TW':
                url = web(f'https://decapi.me/twitch/avatar/{urllib.parse.quote(user)}').strip()
            else:
                from curl_cffi import requests
                url = requests.get(f'https://kick.com/api/v2/channels/{user}', impersonate='chrome',
                                   timeout=10).json()['user']['profile_pic']
            if url and url.startswith('https://'):
                self.avatars[key] = url
        except Exception:
            pass

    def pin(self, item):
        self.pinned = item and {k: item[k] for k in ('p', 'u', 'c', 's')}
        self.screen.put(('pin', self.pinned))

    def remove(self, platform, mid='', uid=''):
        with self.lock:
            self.messages = [m for m in self.messages if not (
                m.get('p') == platform and (m.get('id') == mid if mid else m.get('uid') == uid if uid else True))]
        self.push({'del': 1, 'p': platform, 'id': mid, 'uid': uid})

    def roll(self):
        with self.lock:
            since = time.time() - 600
            keys = [k for k, t in self.people.items() if t > since and k not in self.cfg['muted']]
            keys = random.sample(keys, min(36, len(keys)))
            winner = random.randrange(len(keys)) if keys else -1
            self.spin = {'id': self.spin['id'] + 1, 'winner': winner, 'at': time.time(),
                         'names': [k.split(':', 1)[1] for k in keys]}
            if keys:
                threading.Timer(5, self.mute, [keys[winner]]).start()

    def mute(self, key):
        with self.lock:
            self.cfg['muted'].append(key)
            self.save()


# ---------- Fuentes de chat ----------
def web(url, body=None):
    headers = dict(AGENT, **({'Content-Type': 'application/json'} if body else {}))
    request = urllib.request.Request(url, json.dumps(body).encode() if body else None, headers)
    with urllib.request.urlopen(request, timeout=20) as reply:
        return reply.read().decode('utf-8', 'replace')


def twitch(state, name, alive):
    raw = socket.create_connection(('irc.chat.twitch.tv', 6697), 15)
    with ssl.create_default_context().wrap_socket(raw, server_hostname='irc.chat.twitch.tv') as sock:
        sock.sendall(f'CAP REQ :twitch.tv/tags twitch.tv/commands\r\nNICK justinfan{random.randrange(10000, 99999)}\r\nJOIN #{name}\r\n'.encode())
        sock.settimeout(1)
        buffer, seen, room = b'', time.time(), ''
        while alive() and time.time() - seen < 360:
            try:
                data = sock.recv(4096)
            except socket.timeout:
                continue
            if not data:
                return
            buffer, seen = buffer + data, time.time()
            *lines, buffer = buffer.split(b'\r\n')
            for line in (l.decode('utf-8', 'replace') for l in lines):
                if line.startswith('PING'):
                    sock.sendall(('PONG' + line[4:] + '\r\n').encode())
                    continue
                m = re.match(r'@(\S+) :(\S+?)(?:!\S+)? (PRIVMSG|CLEARMSG|CLEARCHAT) #\S+(?: :(.*))?$', line)
                if not m:
                    continue
                tags = dict(t.partition('=')[::2] for t in m[1].split(';'))
                if m[3] == 'PRIVMSG':
                    if not room and tags.get('room-id'):
                        room = tags['room-id']
                        threading.Thread(target=load_7tv, args=(f'users/twitch/{room}',), daemon=True).start()
                    badges = [[k, int(v) if v.isdigit() else 0] for k, _, v in
                              (b.partition('/') for b in tags.get('badges', '').split(',')) if k in SYMBOL]
                    text = m[4].strip('\x01').removeprefix('ACTION ')
                    state.message('TW', tags.get('display-name') or m[2], text, tags.get('color') or '#b491ff',
                                  tags.get('id', ''), tags.get('user-id', ''), twitch_parts(text, tags.get('emotes', '')), badges)
                elif m[3] == 'CLEARMSG':
                    state.remove('TW', mid=tags.get('target-msg-id', ''))
                else:
                    state.remove('TW', uid=tags.get('target-user-id', ''))


def twitch_parts(text, tag):
    """Convierte la etiqueta 'id:desde-hasta,.../id:...' en texto e imágenes."""
    spots = []
    for group in filter(None, tag.split('/')):
        number, _, ranges = group.partition(':')
        spots += [(int(a), int(b), number) for a, _, b in (r.partition('-') for r in ranges.split(','))]
    parts, at = [], 0
    for first, last, number in sorted(spots):
        parts += [['t', text[at:first]], ['i', f'https://static-cdn.jtvnw.net/emoticons/v2/{number}/static/dark/1.0']]
        at = last + 1
    return parts + [['t', text[at:]]]


def find(node, key):
    """Busca todos los valores de una clave dentro de un JSON."""
    if isinstance(node, dict):
        if key in node:
            yield node[key]
        for value in node.values():
            yield from find(value, key)
    elif isinstance(node, list):
        for value in node:
            yield from find(value, key)


def youtube(state, target, alive):
    if target.startswith('@'):
        page = web(f'https://www.youtube.com/{urllib.parse.quote(target)}/live')
        found = re.search(r'rel="canonical" href="https://www\.youtube\.com/watch\?v=([\w-]{11})', page)
        if not found:
            return
        target = found[1]
    page = web(f'https://www.youtube.com/live_chat?is_popout=1&v={target}')
    key = re.search(r'"INNERTUBE_API_KEY":"([^"]+)', page)[1]
    version = re.search(r'"INNERTUBE_CLIENT_VERSION":"([^"]+)', page)[1]
    start = page.index('{', page.index('ytInitialData'))
    data, wait = json.JSONDecoder().raw_decode(page[start:])[0], 0
    del page
    while alive():
        for item in find(data, 'liveChatTextMessageRenderer'):
            parts = []
            for r in item.get('message', {}).get('runs', []):
                emoji = r.get('emoji', {})
                if emoji.get('isCustomEmoji'):
                    parts.append(['i', emoji['image']['thumbnails'][-1]['url']])
                else:
                    parts.append(['t', r.get('text') or emoji.get('emojiId', '')])
            text = ''.join(v for k, v in parts if k == 't') or 'emote'
            icons = {'OWNER': 'broadcaster', 'MODERATOR': 'moderator', 'VERIFIED': 'verified'}
            badges = [[icons[i], 0] for i in find(item.get('authorBadges', []), 'iconType') if i in icons]
            state.message('YT', item['authorName']['simpleText'], text, '#ff5c5c',
                          item.get('id', ''), item.get('authorExternalChannelId', ''), parts, badges,
                          item.get('authorPhoto', {}).get('thumbnails', [{}])[-1].get('url', ''))
        for banner in find(data, 'liveChatBannerRenderer'):
            for item in find(banner, 'liveChatTextMessageRenderer'):
                state.pin({'p': 'YT', 'u': item['authorName']['simpleText'], 'c': '#ff5c5c', 's': [['t',
                           ''.join(r.get('text', '') for r in item['message']['runs'])]]})
        for gone in find(data, 'markChatItemAsDeletedAction'):
            state.remove('YT', mid=gone.get('targetItemId', ''))
        following = next((c for c in find(data, 'continuation') if isinstance(c, str)), None)
        if not following:
            return
        time.sleep(wait)
        data, wait = json.loads(web(f'https://www.youtube.com/youtubei/v1/live_chat/get_live_chat?key={key}',
            {'context': {'client': {'clientName': 'WEB', 'clientVersion': version}}, 'continuation': following})), 3


def kick(state, target, alive):
    import websocket
    slug, _, room = target.partition(':')
    if not room:
        from curl_cffi import requests      # Kick rechaza las descargas comunes
        room = requests.get(f'https://kick.com/api/v2/channels/{slug}', impersonate='chrome', timeout=20).json()['chatroom']['id']
    ws = websocket.create_connection('wss://ws-us2.pusher.com/app/32cbd69e4b950bf97679?protocol=7&client=js&version=8.4.0', timeout=1)
    ws.send(json.dumps({'event': 'pusher:subscribe', 'data': {'channel': f'chatrooms.{room}.v2'}}))
    try:
        while alive():
            try:
                packet = json.loads(ws.recv())
            except websocket.WebSocketTimeoutException:
                continue
            event = packet.get('event', '')
            if event == 'pusher:ping':
                ws.send('{"event":"pusher:pong","data":{}}')
            elif event.endswith('PinnedMessageCreatedEvent'):
                m = json.loads(packet['data'])['message']
                state.pin({'p': 'KICK', 'u': m['sender']['username'], 'c': '#41d291',
                           's': [['t', re.sub(r'\[emote:\d+:([^\]]*)\]', r'\1', m['content'])]]})
            elif event.endswith('PinnedMessageDeletedEvent'):
                state.pin(None)
            elif event.endswith('ChatMessageEvent'):
                m = json.loads(packet['data'])
                text = re.sub(r'\[emote:\d+:([^\]]*)\]', r'\1', m['content'])
                parts = [['i', f'https://files.kick.com/emotes/{p}/fullsize'] if i % 2 else ['t', p]
                         for i, p in enumerate(re.split(r'\[emote:(\d+):[^\]]*\]', m['content']))]
                badges = [[b.get('type'), b.get('count', 0)] for b in m['sender'].get('identity', {}).get('badges', [])]
                if 'kick7' not in EMOTES7:
                    EMOTES7['kick7'] = ''
                    threading.Thread(target=load_7tv, args=(f"users/kick/{m['chatroom_id']}",), daemon=True).start()
                state.message('KICK', m['sender']['username'], text,
                              m['sender'].get('identity', {}).get('color') or '#41d291', m['id'], str(m['sender']['id']), parts, badges)
    finally:
        ws.close()


def parse_channel(text):
    """'twitch.tv/x', 'youtube.com/@x', link de directo o 'kick.com/x' -> 'tipo:nombre'."""
    text = re.sub(r'^(https?://)?(www\.)?', '', text.strip())
    if m := re.match(r'(?:twitch\.tv/|twitch:)(\w+)', text, re.I):
        return 'twitch:' + m[1].lower()
    if m := re.search(r'(?:youtu\.be/|[?&]v=|youtube\.com/live/)([\w-]{11})', text):
        return 'youtube:' + m[1]
    if m := re.match(r'(?:youtube\.com/|youtube:)?(@[\w.-]+)', text):
        return 'youtube:' + m[1]
    if m := re.match(r'(?:kick\.com/|kick:)(\w+(?::\d+)?)', text, re.I):
        return 'kick:' + m[1]
    return None


def follow(state, channel):
    kind, name = channel.split(':', 1)
    local.channel = channel
    alive = lambda: channel in state.cfg['channels']
    while alive():
        try:
            {'twitch': twitch, 'youtube': youtube, 'kick': kick}[kind](state, name, alive)
        except Exception as error:
            state.screen.put(f'{channel}: {type(error).__name__}: {error}')
        for _ in range(100):
            if not alive():
                return
            time.sleep(0.1)


# ---------- Overlay para OBS y celu ----------
def serve(state):
    with open(os.path.join(BASE, 'overlay.html'), 'rb') as f:
        page = f.read()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body=b'ok', kind='text/plain'):
            self.send_response(status)
            self.send_header('Content-Type', kind + '; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def query(self):
            url = urllib.parse.urlsplit(self.path)
            q = dict(urllib.parse.parse_qsl(url.query))
            code, internet = q.get('code'), 'Cf-Connecting-IP' in self.headers
            admin = code == state.cfg['admin'] and url.path in ('/admin', '/state', '/pin', '/unpin', '/clear', '/spin')
            return url.path, q, admin or (code == state.cfg['code'] and not internet)

        def do_GET(self):
            path, q, ok = self.query()
            if not ok:
                return self.reply(403)
            if path in ('/overlay', '/mover'):
                return self.reply(200, page, 'text/html')
            if path == '/admin':
                return self.reply(200, ADMIN, 'text/html')
            with state.lock:
                c, after = state.cfg, int(q.get('after') or 0)
                after = 0 if after > state.last else after
                data = {'pin': state.pinned, 'style': {k: c[k] for k in ('theme', 'font', 'names')},
                        'layout': c['layout'], 'muted': c['muted'], 'last': state.last,
                        'filters': {k: c[k] for k in ('bots', 'cmd', 'words')},
                        'messages': [m for m in state.messages if m['n'] > after],
                        'spin': dict(state.spin, age=int((time.time() - state.spin['at']) * 1000))}
                body = json.dumps(data).encode()
            self.reply(200, body, 'application/json')

        def do_POST(self):
            path, _, ok = self.query()
            size = int(self.headers.get('Content-Length') or 0)
            if not ok or size > 4096:
                return self.reply(403)
            body = self.rfile.read(size).decode('utf-8', 'replace')
            form = dict(urllib.parse.parse_qsl(body, keep_blank_values=True))
            with state.lock:
                c = state.cfg
                if path == '/layout':
                    c['layout'].update({k: max(0, min(180, int(v))) for k, v in form.items() if k in LAYOUT and v.isdigit()})
                elif path == '/filters':
                    c.update(bots=int(form.get('bots') == '1'), cmd=int(form.get('cmd') == '1'), words=form.get('words', '')[:500])
                elif path == '/reset':
                    c['muted'] = []
                elif path == '/unmute':
                    c['muted'] = [k for k in c['muted'] if k != urllib.parse.unquote(body)]
                elif path == '/pin':
                    state.pin(next((m for m in state.messages if str(m['n']) == body and 'u' in m), None))
                elif path == '/unpin':
                    state.pin(None)
                elif path == '/spin':
                    state.roll()
                elif path == '/clear':
                    state.messages = []
                    state.push({'wipe': 1})
                elif path == '/demo':
                    state.push(dict(p='TW', u='Prueba', c='#b491ff', b=[], s=[['t', 'así se ve el chat']]))
                    state.spin = {'id': state.spin['id'] + 1, 'winner': 1, 'at': time.time(), 'names': ['Ana', 'Beto', 'Caro', 'Dani']}
                state.save()
            self.reply(200)

    class Server(http.server.ThreadingHTTPServer):
        allow_reuse_address = os.name != 'nt'

    server = Server(('0.0.0.0', PORT), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ---------- Voz ----------
def speak(state):
    while True:
        key, text = state.speech.get()
        if key in state.cfg['muted'] or not state.cfg['voice']:
            continue
        path = os.path.join(tempfile.gettempdir(), f'livelux_{os.getpid()}.mp3')
        try:
            import edge_tts
            asyncio.run(asyncio.wait_for(edge_tts.Communicate(text, state.cfg.get('speaker', 'es-AR-ElenaNeural')).save(path), 20))
            mci = ctypes.windll.winmm.mciSendStringW
            mci(f'open "{path}" type mpegvideo alias voz', None, 0, None)
            mci('play voz', None, 0, None)
            SKIP.clear()
            mode = ctypes.create_unicode_buffer(32)
            while not SKIP.wait(0.1) and not mci('status voz mode', mode, 32, None) and mode.value == 'playing':
                pass
            mci('close voz', None, 0, None)
        except Exception as error:
            state.screen.put(f'Voz: {error}')


def lan_ip():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(('8.8.8.8', 53))
            return s.getsockname()[0]
        except OSError:
            return '127.0.0.1'


KEY = '#ff00ff'
THEMES = {'Oscuro': ('#121417', '#1c1e22', '#181a1e', '#5ae285', '#ecedf0'),
          'Claro': ('#ffffff', '#f1f3f5', '#e9ecef', '#0f9d58', '#1f2328'),
          'Violeta': ('#171226', '#241b3d', '#1e1733', '#b491ff', '#f1ecff'),
          'Neón': ('#050a12', '#0c1626', '#09111d', '#00e5ff', '#e6fbff')}
FONTS = ['Segoe UI', 'Consolas', 'Georgia', 'Comic Sans MS', 'Trebuchet MS']
CHIP = {'TW': ('TW', '#9146ff'), 'YT': ('▶', '#ff0033'), 'KICK': ('K', '#2bb741')}
ADMIN = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width"><title>Admin</title>
<style>body{margin:0;background:#121417;color:#eee;font:15px system-ui}header{position:sticky;top:0;background:#1c1e22;padding:8px}
button{padding:7px 12px;margin:2px;border:0;border-radius:8px;background:#2b3631;color:#eee}div.m{padding:6px 10px;border-bottom:1px solid #222}</style>
<header><button data-a=unpin>Quitar fijado</button><button data-a=clear>Limpiar chat</button><button data-a=spin>Girar ruleta</button></header><main></main>
<script>const code=new URLSearchParams(location.search).get("code"),box=document.querySelector("main");let last=0;
const send=(a,body)=>fetch(`/${a}?code=${code}`,{method:"POST",body});
document.querySelectorAll("[data-a]").forEach(b=>b.onclick=()=>send(b.dataset.a));
async function poll(){try{const s=await(await fetch(`/state?code=${code}&after=${last}`)).json();if(s.last<last)box.textContent="";last=s.last;
for(const m of s.messages){if(m.wipe){box.textContent="";continue}if(!m.u)continue;const d=document.createElement("div");d.className="m";
const b=document.createElement("button");b.textContent="📌";b.onclick=()=>send("pin",String(m.n));
d.append(b,`[${m.p}] ${m.u}: `+m.s.filter(p=>p[0]=="t").map(p=>p[1]).join(""));box.prepend(d)}
while(box.children.length>80)box.lastChild.remove()}catch(e){}setTimeout(poll,1000)}poll()</script>""".encode()


def apply_theme(name):
    global BG, PANEL, SIDE, GREEN, TEXT
    BG, PANEL, SIDE, GREEN, TEXT = THEMES.get(name, THEMES['Oscuro'])


apply_theme('Oscuro')


def share(state):
    """Publica SOLO la página de admins en internet con un túnel de Cloudflare."""
    exe = os.path.join(DATA, 'cloudflared.exe' if os.name == 'nt' else 'cloudflared')
    try:
        if not os.path.exists(exe):
            urllib.request.urlretrieve('https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe', exe + '.part')
            os.replace(exe + '.part', exe)
        state.tunnel = subprocess.Popen([exe, 'tunnel', '--url', f'http://127.0.0.1:{PORT}'], stderr=subprocess.PIPE,
                                        stdout=subprocess.DEVNULL, text=True,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        for line in state.tunnel.stderr:    # hay que seguir leyendo para que no se trabe
            if found := re.search(r'https://[\w-]+\.trycloudflare\.com', line):
                state.public = found[0]
                state.screen.put('Link para admins listo: abrí Overlay y copialo.')
    except OSError as error:
        state.screen.put(f'No se pudo compartir: {error}')
    state.tunnel, state.public = None, ''
VOICES = ['es-AR-ElenaNeural', 'es-AR-TomasNeural', 'es-MX-DaliaNeural', 'es-MX-JorgeNeural',
          'es-ES-ElviraNeural', 'es-ES-AlvaroNeural']


def button(parent, text, command, bg=None, fg=None):
    bg, fg = bg or PANEL, fg or TEXT         # los colores del tema actual
    return tk.Button(parent, text=text, command=command, bg=bg, fg=fg, relief='flat', bd=0,
                     activebackground=GREEN, padx=10, pady=4, cursor='hand2')


KEYS = {'R': 'Girar ruleta', 'U': 'Devolver voz a todos', 'S': 'Saltar mensaje',
        'L': 'Prender/apagar voz', 'C': 'Limpiar chat'}


HOTKEY_THREAD = [0]
KEY_NAMES = [chr(c) for c in range(65, 91)] + [str(n) for n in range(10)] + [f'F{n}' for n in range(1, 13)]


def parse_keys(combo):
    """'Ctrl+Alt+R' -> (modificadores, tecla virtual), o None si está apagado."""
    *mods, key = combo.split('+')
    if key not in KEY_NAMES or (not {'Ctrl', 'Alt'} & set(mods) and len(key) == 1):
        return None             # una letra sola se la quitaría a todos los programas
    bits = 0x4000 | sum({'Alt': 1, 'Ctrl': 2, 'Shift': 4}.get(m, 0) for m in set(mods))
    return bits, (0x6F + int(key[1:])) if len(key) > 1 else ord(key)


def hotkeys(state, action):
    """Atajos globales (solo Windows). El mensaje 0x8000 los vuelve a registrar."""
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    HOTKEY_THREAD[0] = ctypes.windll.kernel32.GetCurrentThreadId()
    msg = wintypes.MSG()
    order = list(KEYS)

    def register():
        for number, name in enumerate(order, 1):
            user32.UnregisterHotKey(None, number)
            wanted = parse_keys(state.cfg['keys'].get(name, ''))
            if wanted and not user32.RegisterHotKey(None, number, *wanted):
                state.screen.put(f'El atajo de "{KEYS[name]}" ya lo usa otro programa.')
    register()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == 0x8000:
            register()
        elif msg.message == 0x0312:
            action(order[msg.wParam - 1])


def startup(enable=None):
    """Lee o cambia 'abrir con Windows'."""
    if os.name != 'nt':
        return False
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Run') as key:
        if enable is None:
            try:
                return bool(winreg.QueryValueEx(key, APP))
            except OSError:
                return False
        if enable:
            exe = sys.executable.replace('python.exe', 'pythonw.exe')
            script = '' if getattr(sys, 'frozen', False) else f' "{os.path.abspath(__file__)}"'
            winreg.SetValueEx(key, APP, 0, winreg.REG_SZ, f'"{exe}"{script} --bandeja')
        else:
            try:
                winreg.DeleteValue(key, APP)
            except OSError:
                pass


def number(version):
    return [int(n) for n in re.findall(r'\d+', version)]


def latest():
    """(versión, datos del .exe) de la última release, si es más nueva que esta."""
    try:
        release = json.loads(web(f'https://api.github.com/repos/{REPO}/releases/latest'))
    except OSError:
        return None             # sin internet o todavía sin releases
    asset = next((a for a in release.get('assets', []) if a['name'] == f'{APP}.exe'), None)
    if asset and number(release['tag_name']) > number(VERSION):
        return release['tag_name'], asset


def install(asset):
    """Baja el .exe nuevo, comprueba que esté entero y lo cambia por el actual."""
    with urllib.request.urlopen(urllib.request.Request(asset['browser_download_url'], headers=AGENT), timeout=60) as reply:
        data = reply.read()
    digest = asset.get('digest') or ''
    if len(data) != asset['size'] or (digest.startswith('sha256:') and hashlib.sha256(data).hexdigest() != digest[7:]):
        raise ValueError('la descarga llegó incompleta o dañada')
    exe = sys.executable
    with open(exe + '.new', 'wb') as f:
        f.write(data)
    os.replace(exe, exe + '.old')           # Windows deja renombrar un .exe abierto
    os.replace(exe + '.new', exe)


def check_update(state, root, manual=False):
    mode = state.cfg['update']
    if mode == 'Nunca' and not manual:
        return
    found = latest()

    def act():
        from tkinter import messagebox
        if not found:
            if manual:
                messagebox.showinfo(APP, f'No hay una versión más nueva que la {VERSION} (o no hay conexión).')
            return
        tag, asset = found
        if not getattr(sys, 'frozen', False):
            return messagebox.showinfo(APP, f'Hay una versión nueva ({tag}) en github.com/{REPO}/releases')
        if mode == 'Automática' or messagebox.askyesno(APP, f'Hay una versión nueva ({tag}). ¿Actualizar ahora?'):
            try:
                install(asset)
            except (OSError, ValueError) as error:
                return messagebox.showerror(APP, f'No se pudo actualizar: {error}')
            root.restart = True
            root.destroy()
    state.screen.put(('do', act))


class Window:
    def __init__(self, root, state):
        self.root, self.state, self.view, self.history = root, state, '', []
        self.images, self.wanted, self.plain = collections.OrderedDict(), queue.Queue(), False
        self.windows = {}
        threading.Thread(target=self.download, daemon=True).start()
        self.build()

    def build(self):
        root, state = self.root, self.state
        apply_theme(state.cfg['theme'])
        for child in root.winfo_children():
            if not isinstance(child, tk.Toplevel):
                child.destroy()
        root.configure(bg=BG)
        self.plain = False
        self.side = tk.Frame(root, bg=SIDE, width=150)
        self.side.pack(side='left', fill='y'); self.side.pack_propagate(False)
        main = tk.Frame(root, bg=BG); main.pack(side='left', fill='both', expand=True)
        self.head = tk.Frame(main, bg=PANEL)
        self.title = tk.Label(self.head, bg=PANEL, fg=GREEN, font=('Segoe UI', 11, 'bold'))
        self.title.pack(anchor='w', padx=12, pady=(8, 0))
        row = tk.Frame(self.head, bg=PANEL); row.pack(anchor='e', padx=8, pady=6)
        button(row, '+ Agregar canal', self.add, GREEN, BG).pack(side='left', padx=4)
        button(row, 'Ruleta', self.wheel, SIDE).pack(side='left', padx=4)
        button(row, 'Ajustes', self.settings, SIDE).pack(side='left')
        button(row, 'Overlay', self.overlay, SIDE).pack(side='left', padx=4)
        self.head.pack(fill='x')
        self.banner = tk.Label(main, bg=SIDE, fg=TEXT, anchor='w', padx=12, pady=6, wraplength=520, justify='left')
        self.banner.bind('<Button-1>', lambda e: state.pin(None))
        self.log = tk.Text(main, bg=BG, fg=TEXT, wrap='word', bd=0, padx=14, font=(state.cfg['font'], state.cfg.get('size', 11)),
                           highlightthickness=0, state='disabled')
        self.log.pack(fill='both', expand=True)
        root.bind('<F8>', lambda e: self.chat_only())
        root.bind('<F9>', lambda e: self.transparent())
        root.bind('<Control-plus>', lambda e: self.resize(2))
        root.bind('<Control-minus>', lambda e: self.resize(-2))
        root.bind('<F7>', lambda e: self.wheel())
        self.log.bind('<Button-3>', self.menu)
        self.tabs()
        self.show_pin(state.pinned)

    def show_pin(self, pin):
        if pin:
            text = ''.join(v for k, v in pin['s'] if k == 't')
            self.banner.config(text=f"📌 {pin['u']}: {text}   (clic para quitar)")
            self.banner.pack(fill='x', before=self.log)
        else:
            self.banner.pack_forget()

    def single(self, name, title, **options):
        """Crea la ventana una sola vez; si ya está abierta, la trae al frente."""
        box = self.windows.get(name)
        if box and box.winfo_exists():
            box.deiconify(); box.lift(); box.focus_force()
            return None
        box = self.windows[name] = tk.Toplevel(self.root, bg=BG, **options)
        box.title(title)
        return box

    def overlay(self):
        box = self.single('overlay', 'Overlay', padx=16, pady=12)
        if not box:
            return
        code, admin = self.state.cfg['code'], self.state.cfg['admin']

        def row(label, url):
            tk.Label(box, text=label, bg=BG, fg=TEXT).pack(anchor='w')
            line = tk.Frame(box, bg=BG); line.pack(fill='x', pady=(0, 8))
            entry = tk.Entry(line, width=52); entry.insert(0, url); entry.config(state='readonly'); entry.pack(side='left')

            def copy():
                self.root.clipboard_clear(); self.root.clipboard_append(url)
            button(line, 'Copiar', copy).pack(side='left', padx=4)

        row('OBS (fuente Navegador, 1920 x 1080)', f'http://127.0.0.1:{PORT}/overlay?code={code}')
        row('Acomodar desde el celu (mismo Wi-Fi)', f'http://{lan_ip()}:{PORT}/mover?code={code}')
        row('Admins en tu casa', f'http://{lan_ip()}:{PORT}/admin?code={admin}')
        if self.state.public:
            row('Admins por internet (compartí solo con ellos)', f'{self.state.public}/admin?code={admin}')

        def online():
            from tkinter import messagebox
            if not self.state.tunnel and messagebox.askyesno(APP, 'Se publica la página de admins en internet usando '
                    'Cloudflare (la primera vez descarga cloudflared, de su GitHub oficial). ¿Seguir?', parent=box):
                threading.Thread(target=share, args=(self.state,), daemon=True).start()
                box.destroy()
        button(box, 'Compartir con admins por internet', online, GREEN, BG).pack(fill='x', pady=2)
        button(box, 'Abrir el editor', lambda: webbrowser.open(f'http://127.0.0.1:{PORT}/mover?code={code}')).pack(fill='x')

    def pin_here(self, event):
        for tag in self.log.tag_names(f'@{event.x},{event.y}'):
            if tag.startswith('n') and tag[1:].isdigit():
                self.state.pin(next((i for i in self.history if isinstance(i, dict) and i['n'] == int(tag[1:])), None))

    def transparent(self):
        self.log.config(bg=KEY if self.log['bg'] == BG else BG)

    def resize(self, step):
        size = max(9, min(28, self.state.cfg.get('size', 11) + step))
        self.state.cfg['size'] = size; self.state.save()
        self.log.config(font=(self.state.cfg['font'], size)); self.images.clear(); self.show(self.view)

    def action(self, key):
        state, cfg = self.state, self.state.cfg
        if key == 'R':
            state.roll()
        elif key == 'U':
            cfg['muted'] = []
        elif key == 'S':
            SKIP.set()
        elif key == 'L':
            cfg['voice'] = 1 - cfg['voice']
        elif key == 'C':
            with state.lock:
                state.messages = []; state.push({'wipe': 1})
            self.history = []; self.show(self.view)
        state.save()

    def copy(self, path, host):
        self.root.clipboard_clear()
        self.root.clipboard_append(f'http://{host}:{PORT}{path}?code={self.state.cfg["code"]}')

    def menu(self, event):
        m = tk.Menu(self.root, tearoff=0, bg=PANEL, fg=TEXT, activebackground=GREEN, activeforeground=BG)
        for label, command in (('Solo chat  (F8)', self.chat_only), ('Fondo magenta  (F9)', self.transparent),
                               ('Letra más grande  (Ctrl +)', lambda: self.resize(2)),
                               ('Letra más chica  (Ctrl -)', lambda: self.resize(-2)), (None, None),
                               ('Ver ruleta  (F7)', self.wheel), ('Copiar link OBS', lambda: self.copy('/overlay', '127.0.0.1')),
                               ('Copiar link celu', lambda: self.copy('/mover', lan_ip())), (None, None)):
            m.add_command(label=label, command=command) if label else m.add_separator()
        m.add_command(label='📌 Fijar este mensaje', command=lambda: self.pin_here(event))
        m.add_separator()
        for key, label in KEYS.items():
            m.add_command(label=f"{label}  ({self.state.cfg['keys'].get(key) or 'sin atajo'})",
                          command=lambda k=key: self.action(k))
        m.tk_popup(event.x_root, event.y_root)

    def wheel(self):
        box = self.single('wheel', 'Ruleta')
        if not box:
            return
        canvas = tk.Canvas(box, width=420, height=440, bg=BG, highlightthickness=0); canvas.pack()
        button(box, 'Girar', self.state.roll, GREEN, BG).pack(pady=8)
        colors = ['#9146ff', '#dc3c3c', '#28a05a', '#2878d2', '#cd821e']

        drawn = [None]

        def draw():
            if not canvas.winfo_exists():
                return
            spin = self.state.spin
            names, t = spin['names'], min(1, (time.time() - spin['at']) / 5)
            if (spin['id'], t) == drawn[0]:
                return box.after(150, draw)
            drawn[0] = (spin['id'], t)
            canvas.delete('all')
            if not names:
                canvas.create_text(210, 220, text='Girá cuando alguien haya escrito', fill=TEXT)
            else:
                sweep = 360 / len(names)
                # Tk mide los ángulos al revés que el reloj; la flecha está en 90°.
                turn = ((spin['winner'] + .5) * sweep + 90) % 360 + 1800
                angle = turn * (1 - (1 - t) ** 3)
                for i, name in enumerate(names):
                    start = angle - (i + 1) * sweep
                    middle = math.radians(start + sweep / 2)
                    canvas.create_arc(20, 30, 400, 410, start=start, extent=min(sweep, 359.9),
                                      fill=colors[i % 5], outline=BG)
                    canvas.create_text(210 + 130 * math.cos(middle), 220 - 130 * math.sin(middle),
                                       text=name[:14], fill='white', font=('Segoe UI', 9, 'bold'))
                if t >= 1:
                    canvas.create_rectangle(70, 195, 350, 245, fill=PANEL, outline=GREEN)
                    canvas.create_text(210, 220, text=f"¡Le tocó a {names[spin['winner']]}!", fill=TEXT,
                                       font=('Segoe UI', 13, 'bold'))
            canvas.create_polygon(196, 8, 224, 8, 210, 44, fill='white', outline='black')
            box.after(30, draw)
        draw()

    def tabs(self):
        for child in self.side.winfo_children():
            child.destroy()
        for channel in [''] + self.state.cfg['channels']:
            row = tk.Frame(self.side, bg=SIDE); row.pack(fill='x', padx=4, pady=2)
            kind, _, name = channel.partition(':')
            label = {'twitch': 'TW ', 'youtube': 'YT ', 'kick': ''}.get(kind, '') + name.split(':')[0] or 'TODOS'
            chosen = channel == self.view
            button(row, label[:14], lambda c=channel: self.show(c), BG if chosen else SIDE,
                   GREEN if chosen else TEXT).pack(side='left', fill='x', expand=True)
            if channel:
                button(row, 'x', lambda c=channel: self.drop(c), SIDE).pack(side='right')
        self.title.config(text='CHAT   /   ' + (self.view.split(':', 1)[-1] or 'TODOS'))

    def show(self, channel):
        self.view = channel
        self.log.config(state='normal'); self.log.delete('1.0', 'end'); self.log.config(state='disabled')
        for item in self.history:
            self.write(item)
        self.tabs()

    def add(self):
        from tkinter import simpledialog
        text = simpledialog.askstring(APP, 'twitch.tv/nombre, youtube.com/@canal o kick.com/nombre',
                                      parent=self.root)
        channel = parse_channel(text or '')
        if channel and channel not in self.state.cfg['channels']:
            self.state.cfg['channels'].append(channel); self.state.save()
            self.start(channel); self.show('')

    def start(self, channel):
        threading.Thread(target=follow, args=(self.state, channel), daemon=True).start()

    def drop(self, channel):
        self.state.cfg['channels'].remove(channel); self.state.save()
        self.history = [i for i in self.history if not isinstance(i, dict) or i['channel'] != channel]
        self.show('')

    def chat_only(self):
        self.plain = not self.plain
        if self.plain:
            self.side.pack_forget(); self.head.pack_forget()
        else:
            self.side.pack(side='left', fill='y', before=self.log.master)
            self.head.pack(fill='x', before=self.log)

    def download(self):
        while True:
            url = self.wanted.get()
            try:
                from PIL import Image
                with urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=10) as reply:
                    image = Image.open(io.BytesIO(reply.read())).convert('RGBA')
                size = self.state.cfg.get('size', 11) * 2 + 2
                image = image.resize((max(1, image.width * size // image.height), size))
                out = io.BytesIO(); image.save(out, 'PNG')
                self.state.screen.put(('image', url, base64.b64encode(out.getvalue())))
            except Exception:
                pass

    def picture(self, url):
        """Imagen compartida: se crea vacía y se llena cuando termina de bajar."""
        image = self.images.get(url)
        if image is None:
            image = self.images[url] = tk.PhotoImage()
            self.wanted.put(url)
            while len(self.images) > 120:
                self.images.popitem(last=False)
        self.images.move_to_end(url)
        return image

    def write(self, item):
        if isinstance(item, dict) and self.view and item['channel'] != self.view:
            return
        log = self.log
        log.config(state='normal')
        if isinstance(item, str):
            log.insert('end', item + '\n')
        else:
            cfg = self.state.cfg
            style, color, pill = cfg['names'], item['c'], cfg['names'] == 'Pastilla'
            name_tag, start = f'{style}{color}', log.index('end-1c')
            log.tag_config(name_tag, foreground='white' if pill else color, background=color if pill else BG,
                           font=(cfg['font'], cfg.get('size', 11), 'bold'), spacing1=6)
            chip, shade = CHIP[item['p']]
            log.tag_config(chip, foreground='white', background=shade, font=(cfg['font'], 8, 'bold'))
            if item.get('a'):
                log.image_create('end', image=self.picture(item['a'])); log.insert('end', ' ')
            log.insert('end', f' {chip} ', chip)
            log.insert('end', ' ')
            user = item['u'].upper() if style == 'Mayúsculas' else item['u']
            marks = ''.join(f" {SYMBOL[t]}{n or ''}" for t, n in item['b'] if t in SYMBOL)
            log.insert('end', user + marks, name_tag)
            log.insert('end', '\n')
            for kind, value in item['s']:
                if kind == 't':
                    log.insert('end', value)
                else:
                    log.image_create('end', image=self.picture(value))
            log.insert('end', '\n')
            log.tag_add(f"n{item['n']}", start, 'end-1c')
        if int(log.index('end-1c').split('.')[0]) > 200:
            log.delete('1.0', '50.0')
        log.config(state='disabled'); log.see('end')

    def refresh(self):
        while not self.state.screen.empty():
            item = self.state.screen.get()
            if isinstance(item, tuple) and item[0] == 'pin':
                self.show_pin(item[1])
                continue
            if isinstance(item, tuple) and item[0] == 'do':
                item[1]()
                continue
            if isinstance(item, tuple):
                try:
                    if item[1] in self.images:
                        self.images[item[1]].configure(data=item[2])
                        self.log.see('end')
                except tk.TclError:
                    pass
                continue
            self.history = (self.history + [item])[-150:]
            self.write(item)
        self.root.after(200, self.refresh)

    def settings(self):
        from tkinter import ttk
        cfg = self.state.cfg
        box = self.single('settings', 'Ajustes', padx=8, pady=8)
        if not box:
            return
        book = ttk.Notebook(box); book.pack(fill='both', expand=True)
        pages = {}
        for name in ('General', 'Visual', 'Atajos'):
            pages[name] = tk.Frame(book, bg=BG, padx=14, pady=10)
            book.add(pages[name], text=name)

        def label(page, text):
            tk.Label(pages[page], text=text, bg=BG, fg=TEXT).pack(anchor='w')

        def check(page, parent, text, value):
            var = tk.IntVar(value=value)
            tk.Checkbutton(parent or pages[page], text=text, variable=var, bg=BG, fg=TEXT,
                           selectcolor=PANEL).pack(anchor='w', side='left' if parent else 'top')
            return var

        def choice(page, text, values, value):
            label(page, text)
            combo = ttk.Combobox(pages[page], values=values, state='readonly', width=30)
            combo.set(value); combo.pack(anchor='w', pady=(0, 6))
            return combo

        flags = {k: check('General', None, t, cfg[k]) for k, t in (
            ('voice', 'Leer el chat en voz alta'), ('bots', 'Ocultar bots'), ('cmd', 'Ocultar comandos (!)'))}
        flags['tray'] = check('General', None, 'Al cerrar, quedar en la bandeja', cfg.get('tray', 1))
        auto = check('General', None, 'Abrir con Windows', startup())
        speaker = choice('General', 'Voz', VOICES, cfg.get('speaker', VOICES[0]))
        label('General', 'Palabras bloqueadas (con comas)')
        words = tk.Entry(pages['General'], width=34); words.insert(0, cfg['words']); words.pack(anchor='w', pady=(0, 6))
        update = choice('General', f'Actualizaciones (versión {VERSION})', ['Preguntar', 'Automática', 'Nunca'], cfg['update'])
        button(pages['General'], 'Buscar actualizaciones', lambda: threading.Thread(
            target=check_update, args=(self.state, self.root, True), daemon=True).start()).pack(anchor='w')

        looks = {'theme': choice('Visual', 'Tema (claro u oscuro)', list(THEMES), cfg['theme']),
                 'font': choice('Visual', 'Fuente', FONTS, cfg['font']),
                 'names': choice('Visual', 'Estilo de nombres', ['Color', 'Pastilla', 'Mayúsculas'], cfg['names'])}
        size = choice('Visual', 'Tamaño de letra', list(range(9, 29)), cfg.get('size', 11))

        combos = {}
        for key, text in KEYS.items():
            label('Atajos', text)
            row = tk.Frame(pages['Atajos'], bg=BG); row.pack(anchor='w', pady=(0, 6))
            *mods, main_key = (cfg['keys'].get(key) or '').split('+')
            boxes = {m: check('Atajos', row, m, int(m in mods)) for m in ('Ctrl', 'Alt', 'Shift')}
            combo = ttk.Combobox(row, values=['(apagado)'] + KEY_NAMES, state='readonly', width=10)
            combo.set(main_key or '(apagado)'); combo.pack(side='left', padx=6)
            combos[key] = boxes, combo

        def save():
            keys = {}
            for key, (boxes, combo) in combos.items():
                text = '' if combo.get() == '(apagado)' else '+'.join([m for m in boxes if boxes[m].get()] + [combo.get()])
                if text and not parse_keys(text):
                    from tkinter import messagebox
                    return messagebox.showwarning(APP, f'"{KEYS[key]}": una letra o número necesita Ctrl o Alt.', parent=box)
                keys[key] = text
            used = [k for k in keys.values() if k]
            if len(used) != len(set(used)):
                from tkinter import messagebox
                return messagebox.showwarning(APP, 'Hay dos acciones con el mismo atajo.', parent=box)
            cfg.update({k: v.get() for k, v in looks.items()})
            cfg.update({k: v.get() for k, v in flags.items()}, speaker=speaker.get(), words=words.get(),
                       update=update.get(), size=int(size.get()), keys=keys)
            startup(bool(auto.get()))
            self.state.save()
            if HOTKEY_THREAD[0]:
                ctypes.windll.user32.PostThreadMessageW(HOTKEY_THREAD[0], 0x8000, 0, 0)
            box.destroy()
            self.images.clear(); self.build(); self.show(self.view)
        button(box, 'Guardar', save, GREEN, BG).pack(fill='x', pady=(8, 0))


def main():
    if '--actualizado' in sys.argv:
        time.sleep(3)                       # que la versión vieja suelte el puerto
    if getattr(sys, 'frozen', False):
        try:
            os.remove(sys.executable + '.old')
        except OSError:
            pass
    state = State()
    root = tk.Tk()
    root.restart = False
    root.title(APP)
    root.geometry('720x560')
    root.configure(bg=BG)
    try:
        root.iconbitmap(default=os.path.join(BASE, 'icono.ico'))
    except tk.TclError:
        pass
    try:
        serve(state)
    except OSError:
        from tkinter import messagebox
        return messagebox.showerror(APP, f'El puerto {PORT} está ocupado. ¿Ya está abierto?')
    state.save()
    window = Window(root, state)
    for channel in state.cfg['channels']:
        window.start(channel)
    threading.Thread(target=speak, args=(state,), daemon=True).start()
    if os.name == 'nt':
        threading.Thread(target=hotkeys, daemon=True,
                         args=(state, lambda k: state.screen.put(('do', lambda: window.action(k))))).start()
    threading.Thread(target=load_7tv, args=('emote-sets/global',), daemon=True).start()
    try:                                    # ícono en la bandeja
        import pystray
        from PIL import Image
        later = lambda f: lambda *a: state.screen.put(('do', f))
        icon = pystray.Icon(APP, Image.open(os.path.join(BASE, 'icono.ico')), APP, pystray.Menu(
            pystray.MenuItem('Abrir', later(root.deiconify), default=True),
            pystray.MenuItem('Girar ruleta', later(state.roll)),
            pystray.MenuItem('Salir', later(root.destroy))))
        icon.run_detached()
        root.protocol('WM_DELETE_WINDOW',
                      lambda: root.withdraw() if state.cfg.get('tray', 1) else root.destroy())
        if '--bandeja' in sys.argv:
            root.withdraw()
    except Exception as error:
        icon = None
        state.screen.put(f'Sin bandeja: {error}')
    threading.Thread(target=check_update, args=(state, root), daemon=True).start()
    window.refresh()
    root.mainloop()
    if icon:
        icon.stop()
    if state.tunnel:
        state.tunnel.terminate()
    if root.restart:
        import subprocess
        subprocess.Popen([sys.executable, '--actualizado'], env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT='1'))


if __name__ == '__main__':
    main()
