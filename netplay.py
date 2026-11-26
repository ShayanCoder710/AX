"""
netplay.py - tiny host/client networking layer for MORPH STRIKE co-op.

Model: ONE HOST runs the whole game (host-authoritative).  Up to 3 friends
join as clients.  Clients send their inputs; the host simulates everything and
sends back snapshots.  Pure stdlib (socket + threading + json), no pygame.

Protocol: newline-delimited JSON over TCP (port 50505).
  client -> host : {"t":"hello","name":"Ali"}
                   {"t":"input","keys":[...],"aim":1.2,"seq":17}
  host -> client : {"t":"welcome","id":1}
                   {"t":"state", ...snapshot...}
                   {"t":"bye","why":"full"}
LAN discovery: UDP 50506, client broadcasts b"MORPH?", host replies with JSON.

Usage:
  host = Host(name="Shayan");  host.start()
  for pid, msg in host.poll(): ...        # every frame
  host.broadcast({"t":"state", ...})

  cl = Client();  cl.connect("192.168.1.20", name="Ali")
  for msg in cl.poll(): ...
  cl.send({"t":"input", ...})
"""
import json
import socket
import threading
import queue

PORT = 50505
DISCO_PORT = 50506
MAX_CLIENTS = 3          # + host = 4 players
MAX_LINE = 1 << 20       # drop anyone sending absurd lines


def _kill(sock):
    """shutdown first so a reader thread blocked in recv() wakes up and the peer sees EOF."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


def _send_line(sock, obj):
    sock.sendall((json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8"))


class _Reader(threading.Thread):
    """Reads newline-delimited JSON from a socket into a queue."""

    def __init__(self, sock, out, tag):
        super().__init__(daemon=True)
        self.sock, self.out, self.tag = sock, out, tag

    def run(self):
        buf = b""
        try:
            while True:
                chunk = self.sock.recv(65536)
                if not chunk:
                    break
                buf += chunk
                if len(buf) > MAX_LINE:
                    break
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line.strip():
                        try:
                            self.out.put((self.tag, json.loads(line.decode("utf-8"))))
                        except ValueError:
                            pass
        except OSError:
            pass
        self.out.put((self.tag, {"t": "_closed"}))


class Host:
    def __init__(self, name="Host", port=PORT):
        self.name, self.port = name, port
        self.q = queue.Queue()
        self.clients = {}            # id -> socket
        self.names = {0: name}
        self.lock = threading.Lock()
        self.srv = None
        self.running = False

    # ---- lifecycle
    def start(self):
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("", self.port))
        self.srv.listen(8)
        self.running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()
        threading.Thread(target=self._disco_loop, daemon=True).start()

    def stop(self):
        self.running = False
        with self.lock:
            for s in self.clients.values():
                _kill(s)
            self.clients.clear()
        try:
            self.srv.close()
        except OSError:
            pass

    def _accept_loop(self):
        while self.running:
            try:
                s, _ = self.srv.accept()
            except OSError:
                return
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            with self.lock:
                free = [i for i in range(1, MAX_CLIENTS + 1) if i not in self.clients]
                if not free:
                    try:
                        _send_line(s, {"t": "bye", "why": "full"})
                        s.close()
                    except OSError:
                        pass
                    continue
                pid = free[0]
                self.clients[pid] = s
            _Reader(s, self.q, pid).start()
            try:
                _send_line(s, {"t": "welcome", "id": pid, "host": self.name})
            except OSError:
                self._drop(pid)

    def _disco_loop(self):
        try:
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            u.bind(("", DISCO_PORT))
            u.settimeout(0.5)
        except OSError:
            return
        while self.running:
            try:
                data, addr = u.recvfrom(64)
            except socket.timeout:
                continue
            except OSError:
                return
            if data.strip() == b"MORPH?":
                info = {"name": self.name, "port": self.port, "players": 1 + len(self.clients),
                        "max": 1 + MAX_CLIENTS}
                try:
                    u.sendto(json.dumps(info).encode(), addr)
                except OSError:
                    pass
        u.close()

    def _drop(self, pid):
        with self.lock:
            s = self.clients.pop(pid, None)
        self.names.pop(pid, None)
        if s:
            _kill(s)

    # ---- per-frame API
    def poll(self):
        """-> list of (player_id, msg).  Includes {'t':'joined'} / {'t':'left'}."""
        out = []
        while True:
            try:
                pid, msg = self.q.get_nowait()
            except queue.Empty:
                return out
            t = msg.get("t")
            if t == "_closed":
                if pid in self.clients:
                    self._drop(pid)
                    out.append((pid, {"t": "left"}))
            elif t == "hello":
                self.names[pid] = str(msg.get("name", "Player%d" % pid))[:16]
                out.append((pid, {"t": "joined", "name": self.names[pid]}))
            else:
                out.append((pid, msg))

    def broadcast(self, obj, only=None):
        with self.lock:
            targets = list(self.clients.items())
        for pid, s in targets:
            if only is not None and pid != only:
                continue
            try:
                _send_line(s, obj)
            except OSError:
                self._drop(pid)
                self.q.put((pid, {"t": "_closed"}))

    def player_ids(self):
        return [0] + sorted(self.clients)


class Client:
    def __init__(self):
        self.q = queue.Queue()
        self.sock = None
        self.pid = None
        self.connected = False

    def connect(self, host, name="Player", port=PORT, timeout=5.0):
        s = socket.create_connection((host, port), timeout=timeout)
        s.settimeout(None)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock = s
        self.connected = True
        _Reader(s, self.q, "host").start()
        _send_line(s, {"t": "hello", "name": name})

    def poll(self):
        out = []
        while True:
            try:
                _, msg = self.q.get_nowait()
            except queue.Empty:
                return out
            if msg.get("t") == "welcome":
                self.pid = msg["id"]
            if msg.get("t") in ("_closed", "bye"):
                self.connected = False
            out.append(msg)

    def send(self, obj):
        if not self.connected:
            return False
        try:
            _send_line(self.sock, obj)
            return True
        except OSError:
            self.connected = False
            return False

    def close(self):
        self.connected = False
        if self.sock:
            _kill(self.sock)


def discover(timeout=1.2):
    """Find hosts on the local network.  -> list of (ip, info dict)."""
    found = {}
    u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    u.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    u.settimeout(0.25)
    try:
        u.sendto(b"MORPH?", ("<broadcast>", DISCO_PORT))
        u.sendto(b"MORPH?", ("127.0.0.1", DISCO_PORT))
    except OSError:
        pass
    import time
    end = time.time() + timeout
    while time.time() < end:
        try:
            data, addr = u.recvfrom(512)
            found[addr[0]] = json.loads(data.decode())
        except (socket.timeout, ValueError):
            continue
        except OSError:
            break
    u.close()
    return list(found.items())


def local_ip():
    """Best-effort LAN IP to show on the host screen ('tell friends to join this')."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()
