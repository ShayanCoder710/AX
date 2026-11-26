<?php
header('Content-Type: application/json; charset=utf-8');
header('X-Content-Type-Options: nosniff');

const PEER_TTL = 30;
const MSG_TTL = 60;
const ROOM_TTL = 600;
const MAX_CLIENTS = 3;
const MAX_MSGS = 200;
const MAX_MSG_BYTES = 65536;
const RL_WINDOW = 5;
const RL_LIMIT = 65;

function data_file() {
    $d = __DIR__;
    if (is_writable($d)) {
        return $d . '/hub_data.json';
    }
    return sys_get_temp_dir() . '/morph_strike_hub.json';
}

function out($o) {
    echo json_encode($o, JSON_UNESCAPED_UNICODE | JSON_INVALID_UTF8_SUBSTITUTE);
    exit;
}

function clean_room($r) {
    $r = preg_replace('/[^a-z0-9]/', '', strtolower((string)$r));
    return substr($r, 0, 32);
}

function new_peer_id() {
    return 'p_' . bin2hex(random_bytes(8));
}

function load_state() {
    $file = data_file();
    $lock = $file . '.lock';
    $fh = fopen($lock, 'c');
    if ($fh === false) {
        return null;
    }
    flock($fh, LOCK_EX);
    $raw = file_get_contents($file);
    $d = json_decode($raw, true);
    if (!is_array($d) || !isset($d['rooms'])) {
        $d = ['rooms' => []];
    }
    return ['fh' => $fh, 'file' => $file, 'data' => $d];
}

function save_state($st) {
    file_put_contents($st['file'], json_encode($st['data'], JSON_INVALID_UTF8_SUBSTITUTE));
    flock($st['fh'], LOCK_UN);
    fclose($st['fh']);
}

function new_room() {
    return ['peers' => [], 'roles' => [], 'msgs' => [], 'seq' => 0, 'rl' => [], 'ts' => time()];
}

function prune_rooms(&$rooms) {
    foreach ($rooms as $rc => $rm) {
        if (time() - $rm['ts'] > ROOM_TTL) {
            unset($rooms[$rc]);
        }
    }
}

function prune_room(&$rm) {
    $now = time();
    $removed = [];
    foreach ($rm['peers'] as $pid => $pp) {
        if ($now - $pp['ts'] > PEER_TTL) {
            unset($rm['peers'][$pid]);
            $removed[] = $pid;
        }
    }
    $keep = [];
    foreach ($rm['msgs'] as $m) {
        if ($now - $m['ts'] <= MSG_TTL) {
            $keep[] = $m;
        }
    }
    $rm['msgs'] = array_slice($keep, -MAX_MSGS);
    return $removed;
}

function emit_sys(&$rm, $obj) {
    $rm['seq']++;
    $rm['msgs'][] = [
        'seq' => $rm['seq'],
        'from' => 'hub',
        'to' => 'all',
        'data' => json_encode($obj),
        'ts' => time(),
    ];
}

function rate_limit_ok($rm, $peer, $now) {
    $rl = isset($rm['rl'][$peer]) ? $rm['rl'][$peer] : [];
    $rl = array_values(array_filter($rl, function ($t) use ($now) {
        return $t > $now - RL_WINDOW;
    }));
    if (count($rl) >= RL_LIMIT) {
        return false;
    }
    $rl[] = $now;
    $rm['rl'][$peer] = array_slice($rl, -RL_LIMIT);
    return true;
}

$st = load_state();
if ($st === null) {
    out(['error' => 'storage_unavailable']);
}
$d = &$st['data'];
$rooms = &$d['rooms'];
prune_rooms($rooms);

$act = '';
$room = '';
$peer = '';
$name = '';
$role = '';
$to = '';
$data_payload = '';
$last_seq = 0;

if (isset($_POST['action'])) {
    $act = (string)$_POST['action'];
    $room = clean_room(isset($_POST['room']) ? $_POST['room'] : '');
    $peer = substr((string)(isset($_POST['peer']) ? $_POST['peer'] : ''), 0, 32);
    $name = substr((string)(isset($_POST['name']) ? $_POST['name'] : 'Player'), 0, 16);
    $role = (string)(isset($_POST['role']) ? $_POST['role'] : 'client');
    $to = (string)(isset($_POST['to']) ? $_POST['to'] : 'all');
    $data_payload = (string)(isset($_POST['data']) ? $_POST['data'] : '');
    $last_seq = (int)(isset($_POST['last_seq']) ? $_POST['last_seq'] : 0);
} else {
    $in = json_decode(file_get_contents('php://input'), true);
    if (is_array($in)) {
        $act = (string)(isset($in['action']) ? $in['action'] : '');
        $room = clean_room(isset($in['room']) ? $in['room'] : '');
        $peer = substr((string)(isset($in['peer']) ? $in['peer'] : ''), 0, 32);
        $name = substr((string)(isset($in['name']) ? $in['name'] : 'Player'), 0, 16);
        $role = (string)(isset($in['role']) ? $in['role'] : 'client');
        $to = (string)(isset($in['to']) ? $in['to'] : 'all');
        $data_payload = (string)(isset($in['data']) ? $in['data'] : '');
        $last_seq = (int)(isset($in['last_seq']) ? $in['last_seq'] : 0);
    }
}
if ($name === '') {
    $name = 'Player';
}

if ($act === 'ping') {
    out(['ok' => 1, 'service' => 'morph-strike-hub', 'ts' => time()]);
}

if (strlen($room) < 4 || strlen($room) > 32) {
    out(['error' => 'bad_room']);
}

if (!isset($rooms[$room])) {
    $rooms[$room] = new_room();
}
$rm = &$rooms[$room];
$removed = prune_room($rm);
foreach ($removed as $rp) {
    emit_sys($rm, ['t' => '_left', 'peer' => $rp, 'role' => isset($rm['roles'][$rp]) ? $rm['roles'][$rp] : 'client']);
}
$rm['ts'] = time();

if ($act === 'join') {
    $hosts = 0;
    $clients = 0;
    foreach ($rm['peers'] as $pid => $pp) {
        if ($rm['roles'][$pid] === 'host') {
            $hosts++;
        } else {
            $clients++;
        }
    }
    if ($role === 'host') {
        if ($hosts > 0) {
            save_state($st);
            out(['error' => 'host_taken']);
        }
        $peer = new_peer_id();
        $rm['peers'][$peer] = ['ts' => time()];
        $rm['roles'][$peer] = 'host';
        emit_sys($rm, ['t' => '_joined', 'peer' => $peer, 'name' => $name, 'role' => 'host']);
        save_state($st);
        out(['ok' => 1, 'peer' => $peer, 'room' => $room]);
    }
    if ($clients >= MAX_CLIENTS) {
        save_state($st);
        out(['error' => 'full']);
    }
    if ($hosts === 0) {
        save_state($st);
        out(['error' => 'no_host']);
    }
    $peer = new_peer_id();
    $rm['peers'][$peer] = ['ts' => time()];
    $rm['roles'][$peer] = 'client';
    emit_sys($rm, ['t' => '_joined', 'peer' => $peer, 'name' => $name, 'role' => 'client']);
    save_state($st);
    out(['ok' => 1, 'peer' => $peer, 'room' => $room]);
}

$alive = isset($rm['peers'][$peer]);
if (!$alive && $act !== 'ping' && $act !== 'leave') {
    save_state($st);
    out(['error' => 'not_joined']);
}
if (!rate_limit_ok($rm, $peer, time())) {
    save_state($st);
    out(['error' => 'slow_down']);
}
$rm['peers'][$peer]['ts'] = time();
$rm['ts'] = time();

if ($act === 'poll') {
    $msgs = [];
    $keep = [];
    foreach ($rm['msgs'] as $m) {
        $isMine = ($m['to'] === $peer);
        $isAll = ($m['to'] === 'all');
        if (($isMine || $isAll) && $m['seq'] > $last_seq) {
            $msgs[] = $m;
        }
        if ($isMine) {
            continue;
        }
        $keep[] = $m;
    }
    $rm['msgs'] = $keep;
    $peers_out = [];
    foreach ($rm['peers'] as $pk => $pv) {
        $peers_out[$pk] = isset($rm['roles'][$pk]) ? $rm['roles'][$pk] : 'client';
    }
    save_state($st);
    out(['ok' => 1, 'msgs' => $msgs, 'seq' => $rm['seq'], 'peers' => $peers_out]);
}

if ($act === 'send') {
    if (strlen($data_payload) > MAX_MSG_BYTES) {
        save_state($st);
        out(['error' => 'too_large']);
    }
    if ($to !== 'all' && !isset($rm['peers'][$to])) {
        save_state($st);
        out(['error' => 'bad_target']);
    }
    $rm['seq']++;
    $rm['msgs'][] = [
        'seq' => $rm['seq'],
        'from' => $peer,
        'to' => $to,
        'data' => $data_payload,
        'ts' => time(),
    ];
    if (count($rm['msgs']) > MAX_MSGS) {
        $rm['msgs'] = array_slice($rm['msgs'], -MAX_MSGS);
    }
    save_state($st);
    out(['ok' => 1, 'seq' => $rm['seq']]);
}

if ($act === 'leave') {
    if ($alive) {
        $role_left = isset($rm['roles'][$peer]) ? $rm['roles'][$peer] : 'client';
        unset($rm['peers'][$peer]);
        unset($rm['roles'][$peer]);
        emit_sys($rm, ['t' => '_left', 'peer' => $peer, 'role' => $role_left]);
    }
    save_state($st);
    out(['ok' => 1]);
}

if ($act === 'heartbeat') {
    save_state($st);
    out(['ok' => 1, 'ts' => time()]);
}

save_state($st);
out(['error' => 'bad_action']);
