-- Database yaratish (agar mavjud bo'lmasa)
-- Diqqat: Bu buyruqni postgres terminalida yoki PGAdmin da alohida ishga tushiring
-- CREATE DATABASE quiz_db;

-- Jadvallar backend_app.py ishga tushganda avtomatik yaratiladi.
-- Lekin qo'lda yaratmoqchi bo'lsangiz:

CREATE TABLE IF NOT EXISTS users (
    user_id BIGINT PRIMARY KEY,
    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS words (
    id SERIAL PRIMARY KEY,
    user_id BIGINT REFERENCES users(user_id),
    en TEXT,
    uz TEXT,
    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS stats (
    user_id BIGINT PRIMARY KEY,
    correct_count INTEGER DEFAULT 0,
    wrong_count INTEGER DEFAULT 0,
    streak INTEGER DEFAULT 0,
    best_streak INTEGER DEFAULT 0
);
