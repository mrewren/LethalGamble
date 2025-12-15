import random
from datetime import datetime
from typing import List, Dict, Tuple, Optional


class RussianRouletteGame:
    def __init__(self, max_players: int = 6, chamber_size: int = 6):
        self.max_players = max_players
        self.chamber_size = chamber_size
        self.players: List[Dict] = []
        self.bullet_position: int = -1
        self.current_position: int = 0
        self.current_player_index: int = 0
        self.started: bool = False
        self.turns: int = 0
        self.start_time: Optional[datetime] = None
        self.winner: Optional[Dict] = None

    def start_game(self) -> bool:
        if len(self.players) < 2:
            return False

        self.bullet_position = random.randint(0, self.chamber_size - 1)
        self.current_position = 0
        self.current_player_index = random.randint(0, len(self.players) - 1)
        self.started = True
        self.start_time = datetime.now()
        self.turns = 0

        return True

    def add_player(self, user_id: int, username: str) -> bool:
        if self.started:
            return False

        for player in self.players:
            if player['id'] == user_id:
                return False

        if len(self.players) >= self.max_players:
            return False

        self.players.append({
            'id': user_id,
            'username': username,
            'alive': True
        })
        return True

    def pull_trigger(self) -> Tuple[bool, Dict]:
        if not self.started or len(self.players) < 2:
            return False, {}

        current_player = self.players[self.current_player_index]

        if not current_player['alive']:
            self._next_player()
            current_player = self.players[self.current_player_index]

        shot_fired = (self.current_position == self.bullet_position)

        if shot_fired:
            current_player['alive'] = False
            alive_players = [p for p in self.players if p['alive']]

            if len(alive_players) == 1:
                self.winner = alive_players[0]
                self.started = False
            elif len(alive_players) == 0:
                self.started = False

        self.current_position = (self.current_position + 1) % self.chamber_size
        self.turns += 1

        self._next_player()

        return shot_fired, current_player

    def _next_player(self):
        start_index = self.current_player_index

        while True:
            self.current_player_index = (self.current_player_index + 1) % len(self.players)

            if self.players[self.current_player_index]['alive']:
                break

            if self.current_player_index == start_index:
                break

    def get_current_player(self) -> Optional[Dict]:
        if not self.players:
            return None
        return self.players[self.current_player_index]

    def get_alive_players(self) -> List[Dict]:
        return [p for p in self.players if p['alive']]

    def is_game_over(self) -> bool:
        alive_count = len(self.get_alive_players())
        return alive_count <= 1 or not self.started

    def get_duration(self) -> Optional[int]:
        if self.start_time:
            return (datetime.now() - self.start_time).seconds
        return None

    def format_player_name(self, player: Dict, db) -> str:
        stats = db.get_user_stats(player['id'])

        if not stats:
            return player['username']

        name = player['username']

        # Добавляем смайлик винстрика
        if stats['win_streak'] >= 3:
            name = f"⚡{name}⚡"
        elif stats['win_streak'] >= 2:
            name = f"✨{name}"

        # Добавляем корону если рекордный винстрик
        if stats['max_win_streak'] >= 5:
            name = f"👑{name}"

        # Добавляем крест если игрок мертв
        if not player.get('alive', True):
            name = f"☠️{name}"

        return name

    def get_game_status_text(self, db=None) -> str:
        if not self.started:
            return "🎯 *Русская Рулетка*\n\nИгра ещё не началась. Ждём игроков..."

        text = "🎯 *Русская Рулетка*\n\n"

        current = self.get_current_player()
        if current:
            if db:
                name = self.format_player_name(current, db)
            else:
                name = current['username']
            text += f"🎮 *Сейчас ходит:* {name}\n\n"

        text += "👥 *Игроки:*\n"
        for i, player in enumerate(self.players):
            status = "✅ Жив" if player['alive'] else "❌ Мёртв"

            if db:
                name = self.format_player_name(player, db)
            else:
                name = player['username']

            pointer = "🔫" if i == self.current_player_index else ""
            text += f"{pointer} {name} - {status}\n"

        alive_count = len(self.get_alive_players())
        text += f"\n🔄 Ходов сделано: {self.turns}"
        text += f"\n❤️ Осталось в живых: {alive_count}/{len(self.players)}"

        if self.start_time:
            duration = self.get_duration()
            text += f"\n⏱️ Время игры: {duration} сек."

        return text