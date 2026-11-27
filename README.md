# AX

One wrist device. Five alien forms. Endless dungeon.

AX is a top-down co-op dungeon crawler. Pick up weapons, morph into alien forms, and survive floor after floor — solo or online with up to two friends.

## Run

```
pip install -r requirements.txt
python game.py
```

## Controls

- Move: WASD
- Aim: arrows · Fire: J
- Roll: SHIFT · Special: K
- Morph form: 1-5
- Weapon: TAB · Talk/shop: F
- Host: H · Join: J + room code

## Online co-op

Press H to host a room and share the code. Friends join with the code — the game relays messages through a small PHP hub (`hub/`, deploy it on any PHP host and set `AX_HUB_URL` if you self-host).

## Layout

```
game.py          the whole game, single file
hub/             PHP relay hub (index.php + .htaccess)
fonts/           UI font
saves/           local saves & hiscores (not tracked)
image/           art references (not tracked)
```
