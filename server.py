/"""
Backend for the RubUp-style Telegram Mini App.
Games: Mines, Upgrade (crash-style double-or-nothing), Slots.
Virtual currency only ("stars") — no real-money logic included.
"""
import hashlib
import hmac
import json
import random
import sqlite3
import time
import uuid
from urllib.parse import parse_qsl

from fastapi import FastAPI, HTTPException, Header
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

BOT_TOKEN = "8606004652:AAGDWrP7KwyE_60afNe4VXTYZi6gO0DUjQY"  # same token as in bot.py
START_BALANCE = 10_000
DB_PATH = "rubup.db"

app = FastAPI()
from fastapi.staticfiles import StaticFiles
app.mount("/static", StaticFiles(directory="."), name="static")

@app.get("/")
def read_index():
    return FileResponse("index.html")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------
def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                balance INTEGER NOT NULL DEFAULT 0
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS mines_games (
                game_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                bet INTEGER NOT NULL,
                mines_count INTEGER NOT NULL,
                mine_positions TEXT NOT NULL,
                revealed TEXT NOT NULL DEFAULT '[]',
                active INTEGER NOT NULL DEFAULT 1,
                created_at REAL
            )
        """)
        conn.commit()


init_db()

GRID_SIZE = 25  # 5x5
HOUSE_EDGE = 0.97  # applied to fair multiplier


def get_or_create_user(user_id: int, username: str = "player") -> sqlite3.Row:
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO users (user_id, username, balance) VALUES (?,?,?)",
                (user_id, username, START_BALANCE),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
        return row


def change_balance(user_id: int, delta: int):
    with db() as conn:
        conn.execute("UPDATE users SET balance = balance + ? WHERE user_id=?", (delta, user_id))
        conn.commit()


def get_balance(user_id: int) -> int:
    with db() as conn:
        row = conn.execute("SELECT balance FROM users WHERE user_id=?", (user_id,)).fetchone()
        return row["balance"] if row else 0


# ---------------------------------------------------------------------------
# Telegram initData verification
# ---------------------------------------------------------------------------
def verify_init_data(init_data: str) -> dict:
    """Validates the Telegram WebApp initData string and returns parsed fields.
    See https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
    """
    if not init_data:
        raise HTTPException(401, "missing initData")
    parsed = dict(parse_qsl(init_data, strict_parsing=True))
    received_hash = parsed.pop("hash", None)
    if not received_hash:
        raise HTTPException(401, "invalid initData")
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    computed_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(computed_hash, received_hash):
        raise HTTPException(401, "bad signature")
    return parsed


def get_user_from_header(x_init_data: str | None) -> tuple[int, str]:
    # NOTE: during local dev without a real Telegram launch, verification can be
    # skipped by sending a fake header "debug:<id>". Remove this branch before going live.
    if x_init_data and x_init_data.startswith("debug:"):
        uid = int(x_init_data.split(":")[1])
        return uid, "debug_user"

    parsed = verify_init_data(x_init_data or "")
    user_json = json.loads(parsed.get("user", "{}"))
    uid = user_json.get("id")
    username = user_json.get("username") or user_json.get("first_name") or "player"
    if not uid:
        raise HTTPException(401, "no user in initData")
    return uid, username


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class AuthIn(BaseModel):
    pass


class MinesStartIn(BaseModel):
    bet: int
    mines_count: int


class MinesRevealIn(BaseModel):
    game_id: str
    cell: int


class MinesCashoutIn(BaseModel):
    game_id: str


class SlotsSpinIn(BaseModel):
    bet: int


class UpgradeIn(BaseModel):
    bet: int
    target_multiplier: float


# ---------------------------------------------------------------------------
# Auth / balance
# ---------------------------------------------------------------------------
@app.post("/api/auth")
def auth(x_init_data: str | None = Header(default=None)):
    uid, username = get_user_from_header(x_init_data)
    user = get_or_create_user(uid, username)
    return {"user_id": uid, "username": user["username"], "balance": user["balance"]}


# ---------------------------------------------------------------------------
# MINES
# ---------------------------------------------------------------------------
def mines_multiplier(mines_count: int, revealed_count: int) -> float:
    n = GRID_SIZE
    m = mines_count
    mult = 1.0
    for i in range(revealed_count):
        mult *= (n - i) / (n - m - i)
    return round(mult * HOUSE_EDGE, 4)


@app.post("/api/mines/start")
def mines_start(body: MinesStartIn, x_init_data: str | None = Header(default=None)):
    uid, _ = get_user_from_header(x_init_data)
    if body.bet <= 0:
        raise HTTPException(400, "invalid bet")
    if not (1 <= body.mines_count <= 24):
        raise HTTPException(400, "invalid mines_count")
    balance = get_balance(uid)
    if balance < body.bet:
        raise HTTPException(400, "insufficient balance")

    mine_positions = random.sample(range(GRID_SIZE), body.mines_count)
    game_id = str(uuid.uuid4())
    with db() as conn:
        conn.execute(
            "INSERT INTO mines_games (game_id, user_id, bet, mines_count, mine_positions, revealed, active, created_at)"
            " VALUES (?,?,?,?,?,?,1,?)",
            (game_id, uid, body.bet, body.mines_count, json.dumps(mine_positions), "[]", time.time()),
        )
        conn.commit()
    change_balance(uid, -body.bet)
    return {"game_id": game_id, "balance": get_balance(uid)}


@app.post("/api/mines/reveal")
def mines_reveal(body: MinesRevealIn, x_init_data: str | None = Header(default=None)):
    uid, _ = get_user_from_header(x_init_data)
    with db() as conn:
        game = conn.execute(
            "SELECT * FROM mines_games WHERE game_id=? AND user_id=?", (body.game_id, uid)
        ).fetchone()
        if not game or not game["active"]:
            raise HTTPException(400, "game not found or finished")

        mine_positions = set(json.loads(game["mine_positions"]))
        revealed = json.loads(game["revealed"])
        if body.cell in revealed:
            raise HTTPException(400, "already revealed")
        if not (0 <= body.cell < GRID_SIZE):
            raise HTTPException(400, "invalid cell")

        hit_mine = body.cell in mine_positions
        if hit_mine:
            conn.execute("UPDATE mines_games SET active=0 WHERE game_id=?", (body.game_id,))
            conn.commit()
            return {
                "result": "mine",
                "mine_positions": list(mine_positions),
                "balance": get_balance(uid),
            }

        revealed.append(body.cell)
        conn.execute(
            "UPDATE mines_games SET revealed=? WHERE game_id=?",
            (json.dumps(revealed), body.game_id),
        )
        conn.commit()

        safe_cells = GRID_SIZE - game["mines_count"]
        current_mult = mines_multiplier(game["mines_count"], len(revealed))
        all_cleared = len(revealed) == safe_cells
        if all_cleared:
            winnings = int(game["bet"] * current_mult)
            change_balance(uid, winnings)
            conn.execute("UPDATE mines_games SET active=0 WHERE game_id=?", (body.game_id,))
            conn.commit()

        return {
            "result": "safe",
            "revealed": revealed,
            "multiplier": current_mult,
            "potential_payout": int(game["bet"] * current_mult),
            "all_cleared": all_cleared,
            "balance": get_balance(uid),
        }


@app.post("/api/mines/cashout")
def mines_cashout(body: MinesCashoutIn, x_init_data: str | None = Header(default=None)):
    uid, _ = get_user_from_header(x_init_data)
    with db() as conn:
        game = conn.execute(
            "SELECT * FROM mines_games WHERE game_id=? AND user_id=?", (body.game_id, uid)
        ).fetchone()
        if not game or not game["active"]:
            raise HTTPException(400, "game not found or finished")
        revealed = json.loads(game["revealed"])
        if len(revealed) == 0:
            raise HTTPException(400, "reveal at least one cell first")
        mult = mines_multiplier(game["mines_count"], len(revealed))
        winnings = int(game["bet"] * mult)
        change_balance(uid, winnings)
        conn.execute("UPDATE mines_games SET active=0 WHERE game_id=?", (body.game_id,))
        conn.commit()
        return {"winnings": winnings, "multiplier": mult, "balance": get_balance(uid)}


# ---------------------------------------------------------------------------
# SLOTS
# ---------------------------------------------------------------------------
SYMBOLS = ["🍒", "🍋", "🍇", "🔔", "⭐", "💎"]
# weights: common fruit symbols appear more often than 💎
WEIGHTS = [30, 25, 20, 13, 8, 4]
PAYOUTS = {  # for 3-of-a-kind
    "🍒": 2, "🍋": 3, "🍇": 5, "🔔": 8, "⭐": 15, "💎": 40,
}


@app.post("/api/slots/spin")
def slots_spin(body: SlotsSpinIn, x_init_data: str | None = Header(default=None)):
    uid, _ = get_user_from_header(x_init_data)
    if body.bet <= 0:
        raise HTTPException(400, "invalid bet")
    if get_balance(uid) < body.bet:
        raise HTTPException(400, "insufficient balance")

    change_balance(uid, -body.bet)
    reels = random.choices(SYMBOLS, weights=WEIGHTS, k=3)

    payout = 0
    if reels[0] == reels[1] == reels[2]:
        payout = int(body.bet * PAYOUTS[reels[0]])
    elif reels[0] == reels[1] or reels[1] == reels[2] or reels[0] == reels[2]:
        payout = int(body.bet * 1.2)  # small consolation for a pair

    if payout:
        change_balance(uid, payout)

    return {"reels": reels, "payout": payout, "balance": get_balance(uid)}


# ---------------------------------------------------------------------------
# UPGRADE (crash-style double-or-nothing)
# ---------------------------------------------------------------------------
@app.post("/api/upgrade/play")
def upgrade_play(body: UpgradeIn, x_init_data: str | None = Header(default=None)):
    uid, _ = get_user_from_header(x_init_data)
    if body.bet <= 0:
        raise HTTPException(400, "invalid bet")
    if not (1.01 <= body.target_multiplier <= 50):
        raise HTTPException(400, "invalid target_multiplier")
    if get_balance(uid) < body.bet:
        raise HTTPException(400, "insufficient balance")

    change_balance(uid, -body.bet)
    win_chance = HOUSE_EDGE / body.target_multiplier
    roll = random.random()
    won = roll < win_chance
    payout = int(body.bet * body.target_multiplier) if won else 0
    if won:
        change_balance(uid, payout)

    return {
        "won": won,
        "roll": round(roll, 4),
        "win_chance": round(win_chance, 4),
        "payout": payout,
        "balance": get_balance(uid),
    }


@app.get("/api/health")
def health():
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
