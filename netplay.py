import http.client
import json
import os
import queue
import re
import threading
import time
import urllib.parse

HUB_URL = os.environ.get("MORPH_HUB_URL", "https://morph-strike.xo.je/index.php").strip()
POLL_EVERY = 0.3
POLL_ACTIVE = 0.15
MAX_CLIENTS = 3
_COOKIE_FILE = os.path.join(os.path.expanduser("~"), ".ax_hub_cookie")
_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"


def _clean_room(room):
    value = "".join(ch for ch in str(room).lower() if ch.isalnum())[:32]
    if len(value) < 4:
        raise ValueError("Room code needs at least 4 letters or numbers.")
    return value


def _gmul(a, b):
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        hi = a & 0x80
        a = ((a << 1) & 0xff) ^ (0x1b if hi else 0)
        b >>= 1
    return r


def _gf_inv(x):
    if x == 0:
        return 0
    r = 1
    base = x
    e = 254
    while e:
        if e & 1:
            r = _gmul(r, base)
        base = _gmul(base, base)
        e >>= 1
    return r


def _sbox_byte(x):
    inv = _gf_inv(x)
    s = inv
    out = inv
    for _ in range(4):
        s = ((s << 1) | (s >> 7)) & 0xff
        out ^= s
    return (out ^ 0x63) & 0xff


_SBOX = [_sbox_byte(i) for i in range(256)]
_INV_SBOX = [0] * 256
for _i, _v in enumerate(_SBOX):
    _INV_SBOX[_v] = _i
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36]


def _expand_key128(key):
    w = [list(key[4 * i:4 * i + 4]) for i in range(4)]
    for i in range(4, 44):
        t = w[i - 1]
        if i % 4 == 0:
            rot = [t[1], t[2], t[3], t[0]]
            t = [_SBOX[rot[0]] ^ _RCON[i // 4 - 1], _SBOX[rot[1]], _SBOX[rot[2]], _SBOX[rot[3]]]
        w.append([w[i - 4][j] ^ t[j] for j in range(4)])
    return w


def _roundkeys(w):
    rk = []
    for R in range(11):
        row = []
        for c in range(4):
            for r in range(4):
                row.append(w[4 * R + c][r])
        rk.append(row)
    return rk


def _inv_shift_rows(s):
    t = [0] * 16
    for r in range(4):
        for c in range(4):
            t[r + 4 * c] = s[r + 4 * ((c - r) % 4)]
    return t


def _inv_mix_columns(s):
    m = [0] * 16
    for c in range(4):
        col = s[4 * c:4 * c + 4]
        m[4 * c + 0] = _gmul(col[0], 14) ^ _gmul(col[1], 11) ^ _gmul(col[2], 13) ^ _gmul(col[3], 9)
        m[4 * c + 1] = _gmul(col[0], 9) ^ _gmul(col[1], 14) ^ _gmul(col[2], 11) ^ _gmul(col[3], 13)
        m[4 * c + 2] = _gmul(col[0], 13) ^ _gmul(col[1], 9) ^ _gmul(col[2], 14) ^ _gmul(col[3], 11)
        m[4 * c + 3] = _gmul(col[0], 11) ^ _gmul(col[1], 13) ^ _gmul(col[2], 9) ^ _gmul(col[3], 14)
    return m


def _aes128_ecb_decrypt_block(block16, key16):
    w = _expand_key128(list(key16))
    rk = _roundkeys(w)
    s = list(block16)
    s = [a ^ b for a, b in zip(s, rk[10])]
    for rnd in range(9, 0, -1):
        s = [_INV_SBOX[x] for x in s]
        s = _inv_shift_rows(s)
        s = [a ^ b for a, b in zip(s, rk[rnd])]
        s = _inv_mix_columns(s)
    s = [_INV_SBOX[x] for x in s]
    s = _inv_shift_rows(s)
    s = [a ^ b for a, b in zip(s, rk[0])]
    return bytes(s)


def _waf_aes_cbc(data, key16, iv16):
    out = bytearray()
    prev = list(iv16)
    for i in range(0, len(data), 16):
        dec = _aes128_ecb_decrypt_block(list(data[i:i + 16]), key16)
        out += bytes(a ^ b for a, b in zip(dec, prev))
        prev = list(data[i:i + 16])
    return bytes(out)


def _load_cookie():
    try:
        raw = json.load(open(_COOKIE_FILE, "r"))
        if time.time() - float(raw.get("ts", 0)) < 5 * 3600 and raw.get("c"):
            return raw["c"]
    except (OSError, ValueError, TypeError):
        pass
    return None


def _save_cookie(cookie):
    try:
        with open(_COOKIE_FILE, "w") as fh:
            json.dump({"c": cookie, "ts": time.time()}, fh)
    except OSError:
        pass


def _solve_waf():
    text = _http(None, None, 20.0)
    hexes = re.findall(r'toNumbers\("([0-9a-f]+)"\)', text)
    if len(hexes) < 3:
        return None
    try:
        cookie = _waf_aes_cbc(bytes.fromhex(hexes[2]), bytes.fromhex(hexes[0]), bytes.fromhex(hexes[1])).hex()
    except (ValueError, IndexError):
        return None
    _save_cookie(cookie)
    return cookie


class _Session:
    def __init__(self):
        u = urllib.parse.urlsplit(HUB_URL)
        self.host = u.netloc
        self.path = u.path or "/"
        self.port = u.port or 443
        self._lock = threading.Lock()
        self._conn = None
        self.rtt_ms = 0

    def raw(self, body, cookie, timeout):
        headers = {"User-Agent": _UA, "Accept": "application/json, text/plain, */*"}
        if body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if cookie:
            headers["Cookie"] = "__test=" + cookie
        method = "POST" if body is not None else "GET"
        last = None
        for _ in range(2):
            with self._lock:
                try:
                    if self._conn is None:
                        self._conn = http.client.HTTPSConnection(self.host, self.port, timeout=timeout)
                    self._conn.request(method, self.path, body=body, headers=headers)
                    t0 = time.time()
                    data = self._conn.getresponse().read()
                    self.rtt_ms = int((time.time() - t0) * 1000)
                    return data.decode("utf-8", "replace")
                except Exception as exc:
                    last = exc
                    self._conn = None
        raise RuntimeError("relay unreachable: %s" % last)


_SESSION = _Session()


def _http(body, cookie, timeout):
    return _SESSION.raw(body, cookie, timeout)


def _post(params, timeout=8.0):
    body = urllib.parse.urlencode(params).encode("utf-8")
    cookie = _load_cookie()
    for _ in range(3):
        text = _http(body, cookie, timeout)
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            solved = _solve_waf()
            if not solved:
                raise RuntimeError("relay unreachable")
            cookie = solved
    raise RuntimeError("relay unreachable")


class _Hub:
    def __init__(self, role, name):
        self.role = role
        self.name = name
        self.room = ""
        self.peer = None
        self.host_peer = None
        self.pid = None
        self.peer_map = {}
        self.role_map = {}
        self._next_pid = 1
        self._last_seq = 0
        self._stop = threading.Event()
        self._thread = None
        self.q = queue.Queue()
        self._out = queue.Queue()
        self.rtt_ms = 0

    def _join(self, timeout):
        deadline = time.time() + timeout
        last = "unknown"
        while not self._stop.is_set():
            try:
                r = _post({"action": "join", "room": self.room, "name": self.name, "role": self.role})
            except Exception as exc:
                r = {"error": "network: %s" % exc.__class__.__name__}
            if "peer" in r:
                self.peer = r["peer"]
                return
            last = r.get("error", "unknown")
            if self.role == "host" and last in ("host_taken", "full"):
                raise RuntimeError("Room is already hosted. Press H again for a new code.")
            if self.role == "client" and last == "full":
                raise RuntimeError("Room is full.")
            if time.time() >= deadline:
                if last == "no_host":
                    raise TimeoutError("No host in that room. Double-check the room code.")
                raise TimeoutError("Relay unreachable. Check your connection.")
            time.sleep(1.0)

    def _start_polling(self):
        def loop():
            delay = POLL_EVERY
            while not self._stop.is_set():
                try:
                    while True:
                        p = self._out.get_nowait()
                        try:
                            _post(p, timeout=6.0)
                        except Exception:
                            pass
                except queue.Empty:
                    pass
                try:
                    r = _post({"action": "poll", "room": self.room, "peer": self.peer,
                               "last_seq": self._last_seq}, timeout=6.0)
                    self.rtt_ms = _SESSION.rtt_ms
                    if r.get("error") == "slow_down":
                        delay = 1.0
                    elif r.get("msgs"):
                        delay = POLL_ACTIVE
                    else:
                        delay = POLL_EVERY
                    self._last_seq = max(self._last_seq, int(r.get("seq", 0)))
                    for m in r.get("msgs", []):
                        self._route(m)
                except Exception:
                    delay = min(delay + 0.5, 2.0)
                self._stop.wait(delay)
        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def _route(self, m):
        src = m.get("from")
        try:
            obj = json.loads(m.get("data", ""))
        except (TypeError, ValueError):
            return
        if not isinstance(obj, dict):
            return
        if src == "hub":
            if obj.get("t") == "_joined":
                self._on_joined(obj)
            elif obj.get("t") == "_left":
                self._on_left(obj)
            return
        self._on_peer_msg(src, obj)

    def _on_joined(self, obj):
        pass

    def _on_left(self, obj):
        pass

    def _on_peer_msg(self, src, obj):
        pass

    def _send_to(self, to, obj):
        if self.peer is None:
            return
        payload = json.dumps(obj, separators=(",", ":"))
        self._out.put({"action": "send", "room": self.room, "peer": self.peer, "to": to, "data": payload})

    def _leave(self):
        if self.peer is not None:
            self._out.put({"action": "leave", "room": self.room, "peer": self.peer})

    def _stop_thread(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None


class Host(_Hub):
    def __init__(self, name="Host"):
        super().__init__("host", name[:16])

    def start(self, room, timeout=25.0):
        self.room = _clean_room(room)
        self._join(timeout)
        self._start_polling()
        return self

    def _on_joined(self, obj):
        if obj.get("role") != "client":
            return
        peer = obj.get("peer")
        pid = self._next_pid
        if pid > MAX_CLIENTS:
            self._send_to(peer, {"t": "bye", "why": "full"})
            return
        self._next_pid += 1
        self.peer_map[pid] = peer
        self.role_map[peer] = pid
        self._send_to(peer, {"t": "welcome", "id": pid, "host": self.name})
        self.q.put((pid, {"t": "joined", "name": obj.get("name", "Player%d" % pid)}))

    def _on_left(self, obj):
        peer = obj.get("peer")
        pid = self.role_map.pop(peer, None)
        if pid is not None:
            self.peer_map.pop(pid, None)
            self.q.put((pid, {"t": "left"}))

    def _on_peer_msg(self, src, obj):
        pid = self.role_map.get(src)
        if pid is not None:
            self.q.put((pid, obj))

    def poll(self):
        out = []
        while True:
            try:
                out.append(self.q.get_nowait())
            except queue.Empty:
                return out

    def broadcast(self, obj, only=None):
        if only is not None:
            peer = self.peer_map.get(only)
            if peer:
                self._send_to(peer, obj)
            return
        if self.peer_map:
            for peer in list(self.peer_map.values()):
                self._send_to(peer, obj)
        else:
            self._send_to("all", obj)

    def stop(self):
        self._leave()
        self._stop_thread()


class Client(_Hub):
    def __init__(self):
        super().__init__("client", "Player")
        self.connected = False

    def connect(self, room, name="Player", timeout=30.0):
        self.name = (name or "Player")[:16]
        self.room = _clean_room(room)
        self._join(timeout)
        self.connected = True
        self._start_polling()
        deadline = time.time() + 15.0
        while self.pid is None and time.time() < deadline:
            if not self.connected:
                raise TimeoutError("Host left the room before the handshake finished.")
            time.sleep(0.05)
        if self.pid is None:
            self.close()
            raise TimeoutError("Host is not responding. Try joining again.")
        return self

    def _on_joined(self, obj):
        if obj.get("role") == "host":
            self.host_peer = obj.get("peer")

    def _on_left(self, obj):
        if obj.get("role") == "host" or obj.get("peer") == self.host_peer:
            self.host_peer = None
            self.connected = False
            self.q.put({"t": "bye", "why": "host_left"})

    def _on_peer_msg(self, src, obj):
        if obj.get("t") == "welcome" and self.pid is None:
            try:
                self.pid = int(obj.get("id", 0))
            except (TypeError, ValueError):
                self.pid = 0
        self.q.put(obj)

    def poll(self):
        out = []
        while True:
            try:
                out.append(self.q.get_nowait())
            except queue.Empty:
                return out

    def send(self, obj):
        if not self.connected or self.host_peer is None or self.pid is None:
            return False
        self._send_to(self.host_peer, obj)
        return True

    def close(self):
        self.connected = False
        self._leave()
        self._stop_thread()
