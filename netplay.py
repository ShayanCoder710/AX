import json
import os
import queue
import threading
import time
import urllib.parse
import urllib.request

HUB_URL = os.environ.get("MORPH_HUB_URL", "https://morph-strike.xo.je/index.php").strip()
POLL_EVERY = 0.3
MAX_CLIENTS = 3


def _clean_room(room):
    value = "".join(ch for ch in str(room).lower() if ch.isalnum())[:32]
    if len(value) < 4:
        raise ValueError("Room code needs at least 4 letters or numbers.")
    return value


def _post(params, timeout=8.0):
    body = urllib.parse.urlencode(params).encode("utf-8")
    req = urllib.request.Request(HUB_URL, data=body)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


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
                    r = _post({"action": "poll", "room": self.room, "peer": self.peer,
                               "last_seq": self._last_seq}, timeout=6.0)
                    delay = POLL_EVERY
                    if r.get("error") == "slow_down":
                        delay = 1.0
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
        try:
            _post({"action": "send", "room": self.room, "peer": self.peer, "to": to, "data": payload}, timeout=6.0)
        except Exception:
            pass

    def _leave(self):
        if self.peer is not None:
            try:
                _post({"action": "leave", "room": self.room, "peer": self.peer}, timeout=3.0)
            except Exception:
                pass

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
