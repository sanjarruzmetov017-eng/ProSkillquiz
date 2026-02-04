
"""
INSTRUCTIONS TO RUN:
1. Install dependencies: pip install fastapi uvicorn aiogram sqlalchemy psycopg2-binary
2. Set environment variables:
   export BOT_TOKEN='your_telegram_bot_token'
   export DATABASE_URL='postgresql://user:password@localhost:5432/quiz_db'
3. Run: python backend_app.py
"""

import os
import asyncio
import random
import logging
from typing import List, Optional
from datetime import datetime
from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, HTTPException, Depends, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, Column, Integer, String, DateTime, ForeignKey, BigInteger
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.exc import OperationalError

from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command, CommandObject
from aiogram.types import WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton

# --- LOGGING SETUP ---
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# --- DATABASE SETUP (PostgreSQL) ---
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:password@localhost:5432/quiz_db")

# Ba'zi cloud platformalar 'postgres://' beradi, SQLAlchemy 'postgresql://' talab qiladi
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

try:
    engine = create_engine(DATABASE_URL)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base = declarative_base()
except Exception as e:
    logger.error(f"DATABASE CONNECTION ERROR: {e}")
    raise

class DBUser(Base):
    __tablename__ = "users"
    user_id = Column(BigInteger, primary_key=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class DBWord(Base):
    __tablename__ = "words"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(BigInteger, ForeignKey("users.user_id"))
    en = Column(String)
    uz = Column(String)
    created_at = Column(DateTime, default=datetime.utcnow)

class DBStats(Base):
    __tablename__ = "stats"
    user_id = Column(BigInteger, primary_key=True)
    correct_count = Column(Integer, default=0)
    wrong_count = Column(Integer, default=0)
    streak = Column(Integer, default=0)
    best_streak = Column(Integer, default=0)

# Jadvallarni yaratish
try:
    Base.metadata.create_all(bind=engine)
    logger.info("Database tables synced successfully.")
except OperationalError as e:
    logger.error("Could not connect to PostgreSQL. Make sure the database exists and credentials are correct.")
    # Production-da bu yerda to'xtatish yoki local db ga o'tish mantiqi bo'lishi mumkin

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# --- SCHEMAS ---
class WordCreate(BaseModel):
    user_id: int
    en: str
    uz: str

class WordResponse(BaseModel):
    id: int
    en: str
    uz: str

class AnswerRequest(BaseModel):
    user_id: int
    is_correct: bool

# --- FASTAPI APP ---
app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.post("/api/words")
def add_word(word: WordCreate, db: Session = Depends(get_db)):
    user = db.query(DBUser).filter(DBUser.user_id == word.user_id).first()
    if not user:
        user = DBUser(user_id=word.user_id)
        db.add(user)
        db.commit()
    
    db_word = DBWord(user_id=word.user_id, en=word.en, uz=word.uz)
    db.add(db_word)
    db.commit()
    db.refresh(db_word)
    return {"status": "ok", "id": db_word.id}

@app.get("/api/words/list", response_model=List[WordResponse])
def list_words(user_id: int, db: Session = Depends(get_db)):
    return db.query(DBWord).filter(DBWord.user_id == user_id).order_by(DBWord.created_at.desc()).all()

@app.delete("/api/words/{word_id}")
def delete_word(word_id: int, user_id: int, db: Session = Depends(get_db)):
    db_word = db.query(DBWord).filter(DBWord.id == word_id, DBWord.user_id == user_id).first()
    if not db_word:
        raise HTTPException(status_code=404, detail="So'z topilmadi")
    db.delete(db_word)
    db.commit()
    return {"status": "deleted"}

@app.get("/api/stats")
def get_stats(user_id: int, db: Session = Depends(get_db)):
    stats = db.query(DBStats).filter(DBStats.user_id == user_id).first()
    word_count = db.query(DBWord).filter(DBWord.user_id == user_id).count()
    if not stats:
        return {"correct": 0, "wrong": 0, "streak": 0, "bestStreak": 0, "totalWords": word_count}
    return {
        "correct": stats.correct_count,
        "wrong": stats.wrong_count,
        "streak": stats.streak,
        "bestStreak": stats.best_streak,
        "totalWords": word_count
    }

@app.post("/api/quiz/answer")
def submit_answer(req: AnswerRequest, db: Session = Depends(get_db)):
    stats = db.query(DBStats).filter(DBStats.user_id == req.user_id).first()
    if not stats:
        stats = DBStats(user_id=req.user_id, correct_count=0, wrong_count=0, streak=0, best_streak=0)
        db.add(stats)
        db.flush() # Ensure fields are initialized
    
    if req.is_correct:
        stats.correct_count += 1
        stats.streak += 1
        if stats.streak > stats.best_streak:
            stats.best_streak = stats.streak
    else:
        stats.wrong_count += 1
        stats.streak = 0
    
    db.commit()
    db.refresh(stats)
    
    word_count = db.query(DBWord).filter(DBWord.user_id == req.user_id).count()
    return {
        "correct": stats.correct_count,
        "wrong": stats.wrong_count,
        "streak": stats.streak,
        "bestStreak": stats.best_streak,
        "totalWords": word_count
    }

# --- BATTLE REAL-TIME SYNC ---
class BattleRoom:
    def __init__(self, room_id: int):
        self.room_id = room_id
        self.players = {} # user_id: websocket
        self.ready_players = set() # set of user_ids
        self.started = False
        self.seed = random.randint(1000, 9999)
        logger.info(f"Room {room_id} created with seed {self.seed}")

class BattleManager:
    def __init__(self):
        self.active_rooms = {} # room_id (inviter_id): BattleRoom

    async def connect(self, websocket: WebSocket, room_id: int, user_id: int):
        await websocket.accept()
        if room_id not in self.active_rooms:
            self.active_rooms[room_id] = BattleRoom(room_id)
        
        room = self.active_rooms[room_id]
        room.players[user_id] = websocket
        
        # Reset readiness on reconnect to ensure fresh confirmation
        if user_id in room.ready_players:
            room.ready_players.remove(user_id)
            
        logger.info(f"User {user_id} connected to Room {room_id}. Total: {len(room.players)}")
        
        # Notify other players that someone joined
        for uid, ws in room.players.items():
            if uid != user_id:
                try:
                    await ws.send_json({"type": "player_joined", "user_id": user_id})
                except:
                    pass
        
        # Notify THIS player about existing players and their readiness
        if len(room.players) > 1:
            await websocket.send_json({"type": "opponent_present"})
            for uid in room.ready_players:
                if uid != user_id:
                    await websocket.send_json({"type": "player_ready", "user_id": uid})

    async def player_ready(self, room_id: int, user_id: int):
        if room_id in self.active_rooms:
            room = self.active_rooms[room_id]
            room.ready_players.add(user_id)
            logger.info(f"User {user_id} in Room {room_id} is READY. Ready players: {len(room.ready_players)}/{len(room.players)}")
            
            # Broadcast to all players that someone is ready (including counts)
            for uid, ws in room.players.items():
                try:
                    await ws.send_json({
                        "type": "player_ready", 
                        "user_id": user_id,
                        "ready_count": len(room.ready_players),
                        "total_count": len(room.players)
                    })
                except:
                    pass

            # Start if we have at least 2 players and ALL are ready
            if len(room.players) >= 2 and len(room.ready_players) >= len(room.players):
                await self.broadcast_start(room_id)

    async def disconnect(self, room_id: int, user_id: int):
        if room_id in self.active_rooms:
            room = self.active_rooms[room_id]
            if user_id in room.players:
                del room.players[user_id]
            if user_id in room.ready_players:
                room.ready_players.remove(user_id)
            
            # If the room becomes empty, delete it. 
            # If only 1 player left, reset 'started' flag so it can be re-started later
            if not room.players:
                del self.active_rooms[room_id]
                logger.info(f"Room {room_id} deleted.")
            else:
                room.started = False 
                logger.info(f"User {user_id} disconnected from Room {room_id}. 'started' reset.")

    async def broadcast_start(self, room_id: int):
        room = self.active_rooms.get(room_id)
        if room and not room.started:
            room.started = True
            logger.info(f"Broadcasting START to Room {room_id} with seed {room.seed}")
            for uid, ws in room.players.items():
                try:
                    await ws.send_json({
                        "type": "start_battle",
                        "seed": room.seed
                    })
                    logger.info(f"Sent signal to User {uid}")
                except Exception as e:
                    logger.error(f"Failed to send signal to User {uid}: {e}")

battle_manager = BattleManager()

@app.websocket("/ws/battle/{room_id}/{user_id}")
async def websocket_endpoint(websocket: WebSocket, room_id: int, user_id: int):
    await battle_manager.connect(websocket, room_id, user_id)
    try:
        while True:
            data = await websocket.receive_json()
            if data.get("type") == "ready":
                await battle_manager.player_ready(room_id, user_id)
    except WebSocketDisconnect:
        await battle_manager.disconnect(room_id, user_id)
    except Exception as e:
        logger.error(f"WS Exception for User {user_id} in Room {room_id}: {e}")
        await battle_manager.disconnect(room_id, user_id)

# Serves the React frontend (must be built first with 'npm run build')
if os.path.exists("dist"):
    app.mount("/", StaticFiles(directory="dist", html=True), name="static")
else:
    logger.warning("Dist folder not found. Run 'npm run build' to serve the frontend.")

# --- TELEGRAM BOT ---
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_TOKEN_HERE")
WEB_APP_URL = os.getenv("WEB_APP_URL", "https://your-ngrok-url.ngrok-free.app")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

@dp.message(Command("start"))
async def cmd_start(message: types.Message, command: CommandObject):
    args = command.args
    app_url = WEB_APP_URL
    
    # Agar start argument bo'lsa (masalan: duel_12345), uni URLga qo'shamiz
    if args and args.startswith("duel_"):
        app_url = f"{WEB_APP_URL}?duel={args}"
    
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚀 Ilovani ochish", web_app=WebAppInfo(url=app_url))]
    ])
    
    welcome_text = (
        "Xush kelibsiz! **ProSkill English Quiz** botiga a'zo bo'ldingiz. 📚\n\n"
        "O'zingiz so'z qo'shing va o'sha so'zlar bo'yicha test ishlang.\n"
    )
    
    if args and args.startswith("duel_"):
        welcome_text += "\n⚔️ **Duelga taklif qilindingiz!** Testni boshlash uchun pastdagi tugmani bosing."
    else:
        welcome_text += "Boshlash uchun pastdagi tugmani bosing!"

    await message.answer(
        welcome_text,
        parse_mode="Markdown",
        reply_markup=kb
    )

async def main_bot():
    logger.info("Bot polling starting...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    import uvicorn
    from multiprocessing import Process

    def run_fastapi():
        logger.info("FastAPI starting...")
        uvicorn.run(app, host="0.0.0.0", port=8000)

    p = Process(target=run_fastapi)
    p.start()
    
    asyncio.run(main_bot())
