import sqlite3
from datetime import datetime
import json
from typing import List, Dict, Optional


class Database:
    def __init__(self, db_name='roulette.db'):
        self.conn = sqlite3.connect(db_name, check_same_thread=False)
        self.create_tables()

    def create_tables(self):
        cursor = self.conn.cursor()

        # Таблица комнат
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS rooms (
                id TEXT PRIMARY KEY,
                creator_id INTEGER,
                chat_id INTEGER,
                max_players INTEGER DEFAULT 6,
                bullet_position INTEGER,
                current_position INTEGER,
                players TEXT,
                status TEXT,
                created_at TIMESTAMP
            )
        ''')

        # Таблица игр в чатах
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS chat_games (
                chat_id INTEGER PRIMARY KEY,
                players TEXT,
                bullet_position INTEGER,
                current_position INTEGER,
                current_player_index INTEGER,
                status TEXT,
                started_at TIMESTAMP
            )
        ''')

        # Таблица статистики пользователей
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS user_stats (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                total_games INTEGER DEFAULT 0,
                wins INTEGER DEFAULT 0,
                losses INTEGER DEFAULT 0,
                win_streak INTEGER DEFAULT 0,
                max_win_streak INTEGER DEFAULT 0,
                kills INTEGER DEFAULT 0,
                deaths INTEGER DEFAULT 0,
                last_game TIMESTAMP
            )
        ''')

        # Таблица истории игр
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS game_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_type TEXT,
                room_id TEXT,
                chat_id INTEGER,
                winner_id INTEGER,
                players TEXT,
                bullet_position INTEGER,
                turns INTEGER,
                duration_seconds INTEGER,
                finished_at TIMESTAMP
            )
        ''')

        self.conn.commit()

    # Методы для комнат
    def create_room(self, room_id: str, creator_id: int, max_players: int = 6) -> bool:
        try:
            cursor = self.conn.cursor()
            cursor.execute('''
                INSERT INTO rooms (id, creator_id, max_players, status, created_at)
                VALUES (?, ?, ?, ?, ?)
            ''', (room_id, creator_id, max_players, 'waiting', datetime.now()))
            self.conn.commit()
            return True
        except:
            return False

    def join_room(self, room_id: str, player_id: int, username: str) -> bool:
        try:
            cursor = self.conn.cursor()
            cursor.execute('SELECT players FROM rooms WHERE id = ?', (room_id,))
            result = cursor.fetchone()

            if result:
                players = json.loads(result[0]) if result[0] else []
                # Проверяем, не добавлен ли уже игрок
                if any(p['id'] == player_id for p in players):
                    return False

                players.append({'id': player_id, 'username': username, 'alive': True})

                cursor.execute('''
                    UPDATE rooms SET players = ? WHERE id = ?
                ''', (json.dumps(players), room_id))
                self.conn.commit()
                return True
            return False
        except:
            return False

    def get_room(self, room_id: str) -> Optional[Dict]:
        cursor = self.conn.cursor()
        cursor.execute('SELECT * FROM rooms WHERE id = ?', (room_id,))
        result = cursor.fetchone()

        if result:
            columns = [column[0] for column in cursor.description]
            room_dict = dict(zip(columns, result))
            if room_dict['players']:
                room_dict['players'] = json.loads(room_dict['players'])
            else:
                room_dict['players'] = []
            return room_dict
        return None

    def update_room(self, room_id: str, **kwargs):
        cursor = self.conn.cursor()
        for key, value in kwargs.items():
            if key == 'players':
                value = json.dumps(value)
            cursor.execute(f'UPDATE rooms SET {key} = ? WHERE id = ?', (value, room_id))
        self.conn.commit()

    def delete_room(self, room_id: str):
        cursor = self.conn.cursor()
        cursor.execute('DELETE FROM rooms WHERE id = ?', (room_id,))
        self.conn.commit()

    def get_all_rooms(self) -> List[Dict]:
        cursor = self.conn.cursor()
        cursor.execute('SELECT * FROM rooms WHERE status = "waiting"')
        results = cursor.fetchall()

        rooms = []
        for result in results:
            columns = [column[0] for column in cursor.description]
            room_dict = dict(zip(columns, result))
            if room_dict['players']:
                room_dict['players'] = json.loads(room_dict['players'])
            else:
                room_dict['players'] = []
            rooms.append(room_dict)
        return rooms

    # Методы для чатов
    def save_chat_game(self, chat_id: int, **kwargs):
        cursor = self.conn.cursor()

        # Преобразуем список игроков в JSON
        if 'players' in kwargs:
            kwargs['players'] = json.dumps(kwargs['players'])

        # Проверяем существующую запись
        cursor.execute('SELECT * FROM chat_games WHERE chat_id = ?', (chat_id,))
        if cursor.fetchone():
            # Обновляем
            set_clause = ', '.join([f"{k} = ?" for k in kwargs.keys()])
            values = list(kwargs.values()) + [chat_id]
            cursor.execute(f'UPDATE chat_games SET {set_clause} WHERE chat_id = ?', values)
        else:
            # Создаем новую
            fields = ['chat_id'] + list(kwargs.keys())
            placeholders = ', '.join(['?'] * len(fields))
            values = [chat_id] + list(kwargs.values())
            cursor.execute(f'INSERT INTO chat_games ({", ".join(fields)}) VALUES ({placeholders})', values)

        self.conn.commit()

    def get_chat_game(self, chat_id: int) -> Optional[Dict]:
        cursor = self.conn.cursor()
        cursor.execute('SELECT * FROM chat_games WHERE chat_id = ?', (chat_id,))
        result = cursor.fetchone()

        if result:
            columns = [column[0] for column in cursor.description]
            game_dict = dict(zip(columns, result))
            if game_dict['players']:
                game_dict['players'] = json.loads(game_dict['players'])
            else:
                game_dict['players'] = []
            return game_dict
        return None

    def delete_chat_game(self, chat_id: int):
        cursor = self.conn.cursor()
        cursor.execute('DELETE FROM chat_games WHERE chat_id = ?', (chat_id,))
        self.conn.commit()

    # Методы для статистики
    def get_user_stats(self, user_id: int) -> Optional[Dict]:
        cursor = self.conn.cursor()
        cursor.execute('SELECT * FROM user_stats WHERE user_id = ?', (user_id,))
        result = cursor.fetchone()

        if result:
            columns = [column[0] for column in cursor.description]
            return dict(zip(columns, result))
        return None

    def create_user_stats(self, user_id: int, username: str):
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT INTO user_stats (user_id, username, last_game)
            VALUES (?, ?, ?)
        ''', (user_id, username, datetime.now()))
        self.conn.commit()

    def update_user_stats(self, user_id: int, username: str, **kwargs):
        """Обновить статистику пользователя"""
        # Создаем запись, если её нет
        if not self.get_user_stats(user_id):
            self.create_user_stats(user_id, username)

        cursor = self.conn.cursor()

        # Обновляем username
        cursor.execute('UPDATE user_stats SET username = ? WHERE user_id = ?',
                       (username, user_id))

        # Обновляем остальные поля
        updates = []
        params = []

        for key, value in kwargs.items():
            if key == 'win':
                if value:
                    updates.extend(['wins = wins + 1', 'win_streak = win_streak + 1'])
                else:
                    updates.append('win_streak = 0')
                    updates.append('losses = losses + 1')
                updates.append('total_games = total_games + 1')
            elif key == 'killed':
                updates.append('kills = kills + 1')
            elif key == 'died':
                updates.append('deaths = deaths + 1')
            elif key == 'total_games_add':
                updates.append('total_games = total_games + ?')
                params.append(value)

        if updates:
            query = f'UPDATE user_stats SET {", ".join(updates)}, last_game = ? WHERE user_id = ?'
            params.extend([datetime.now(), user_id])

            # Заменяем ? на значения для SQLite
            for i, param in enumerate(params):
                if isinstance(param, int):
                    query = query.replace('?', str(param), 1)
                else:
                    query = query.replace('?', f"'{param}'", 1)

            cursor.execute(query)

            # Обновляем максимальный винстрик если текущий больше
            cursor.execute('''
                UPDATE user_stats 
                SET max_win_streak = win_streak 
                WHERE user_id = ? AND win_streak > max_win_streak
            ''', (user_id,))

        self.conn.commit()

    def get_leaderboard(self, limit: int = 10, by: str = 'wins') -> List[Dict]:
        cursor = self.conn.cursor()

        # Выбираем поле для сортировки
        if by == 'wins':
            order_field = 'wins DESC, win_streak DESC'
        elif by == 'streak':
            order_field = 'win_streak DESC, max_win_streak DESC'
        elif by == 'kills':
            order_field = 'kills DESC'
        elif by == 'ratio':
            order_field = '(CAST(wins AS FLOAT) / NULLIF(total_games, 0)) DESC'
        else:
            order_field = 'wins DESC'

        cursor.execute(f'''
            SELECT user_id, username, total_games, wins, losses, 
                   win_streak, max_win_streak, kills, deaths,
                   (CAST(wins AS FLOAT) / NULLIF(total_games, 0)) as win_ratio
            FROM user_stats 
            WHERE total_games >= 1
            ORDER BY {order_field}
            LIMIT ?
        ''', (limit,))

        columns = [column[0] for column in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def save_game_history(self, game_type: str, room_id: str = None,
                          chat_id: int = None, winner_id: int = None,
                          players: List[Dict] = None, bullet_position: int = None,
                          turns: int = 0, duration_seconds: int = 0):
        cursor = self.conn.cursor()
        cursor.execute('''
            INSERT INTO game_history 
            (game_type, room_id, chat_id, winner_id, players, 
             bullet_position, turns, duration_seconds, finished_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (game_type, room_id, chat_id, winner_id, json.dumps(players),
              bullet_position, turns, duration_seconds, datetime.now()))
        self.conn.commit()

    def get_user_recent_games(self, user_id: int, limit: int = 5) -> List[Dict]:
        cursor = self.conn.cursor()
        cursor.execute('''
            SELECT gh.* 
            FROM game_history gh
            WHERE gh.players LIKE ? OR gh.winner_id = ?
            ORDER BY gh.finished_at DESC
            LIMIT ?
        ''', (f'%"id":{user_id}%', user_id, limit))

        columns = [column[0] for column in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]