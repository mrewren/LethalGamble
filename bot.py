import logging
import random
import string
from datetime import datetime
from typing import Dict, Set

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonCommands
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters
)

from config import TOKEN
from database import Database
from game import RussianRouletteGame

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

db = Database()

# Глобальные словари для активных игр
active_rooms: Dict[str, RussianRouletteGame] = {}
active_chat_games: Dict[int, RussianRouletteGame] = {}
# Словари для хранения состояний игр
room_states: Dict[str, Dict] = {}  # room_id: {chat_id: message_id, game_message_id}
chat_game_messages: Dict[int, int] = {}  # chat_id: message_id
# Очередь выстрелов для комнат
shoot_queues: Dict[str, Dict[int, bool]] = {}  # room_id: {user_id: has_shoot_button}

# Словарь для хранения ожидающих выстрелов
pending_shots: Dict[str, Dict[int, bool]] = {}  # room_id: {user_id: True}

# Словарь для истории завершенных игр (чтобы не терять статистику)
finished_games: Dict[str, Dict] = {}  # room_id: {winner: ..., players: ...}

def generate_room_id() -> str:
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=6))


async def update_room_info_message(room_id: str, context: ContextTypes.DEFAULT_TYPE):
    """Обновить информационное сообщение комнаты в чате"""
    if room_id not in room_states:
        return

    game = active_rooms.get(room_id)
    if not game:
        return

    player_list = "\n".join([
        f"{i + 1}. {p['username']}"
        for i, p in enumerate(game.players)
    ])

    status_icon = "🟢" if not game.started else "🟡"
    status_text = "Ожидание игроков" if not game.started else "Игра идет"

    message_text = (
        f"{status_icon} *Комната Русской Рулетки*\n\n"
        f"🆔 *ID:* `{room_id}`\n"
        f"📊 *Статус:* {status_text}\n"
        f"👤 *Создатель:* {game.players[0]['username'] if game.players else 'Нет'}\n"
        f"👥 *Игроков:* {len(game.players)}/6\n\n"
        f"📋 *Список игроков:*\n{player_list}\n\n"
    )

    if not game.started:
        message_text += f"_Присоединяйтесь командой_ `/join {room_id}`"
    else:
        alive_players = game.get_alive_players()
        current_player = game.get_current_player()
        if current_player:
            message_text += f"🎯 *Сейчас ходит:* {current_player['username']}\n"
        message_text += f"❤️ *Живых:* {len(alive_players)}/{len(game.players)}\n"
        message_text += f"🔄 *Ход:* {game.turns}"

    # Обновляем сообщение для всех чатов
    for chat_id, message_id in room_states[room_id]['info_messages'].items():
        try:
            await context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=message_text,
                parse_mode='Markdown'
            )
        except Exception as e:
            logger.error(f"Ошибка обновления сообщения: {e}")


async def send_shoot_button_to_player(user_id: int, room_id: str, context: ContextTypes.DEFAULT_TYPE):
    """Отправить кнопку выстрела игроку в личные сообщения"""
    # Добавляем ожидание выстрела
    if room_id not in pending_shots:
        pending_shots[room_id] = {}
    pending_shots[room_id][user_id] = True

    keyboard = [[InlineKeyboardButton("🔫 ВЫСТРЕЛ!", callback_data=f"shoot_{room_id}")]]
    reply_markup = InlineKeyboardMarkup(keyboard)

    try:
        await context.bot.send_message(
            chat_id=user_id,
            text="🎮 *ВАШ ХОД!*\n\nНажмите кнопку ниже чтобы выстрелить...",
            parse_mode='Markdown',
            reply_markup=reply_markup
        )
        return True
    except Exception as e:
        logger.error(f"Не удалось отправить кнопку выстрела пользователю {user_id}: {e}")

        # Удаляем ожидание, если не удалось отправить
        if room_id in pending_shots and user_id in pending_shots[room_id]:
            del pending_shots[room_id][user_id]

        return False

async def remove_shoot_button(user_id: int, room_id: str, context: ContextTypes.DEFAULT_TYPE):
    """Удалить кнопку выстрела у игрока"""
    if (room_id in room_states and
            'shoot_messages' in room_states[room_id] and
            user_id in room_states[room_id]['shoot_messages']):

        try:
            await context.bot.delete_message(
                chat_id=user_id,
                message_id=room_states[room_id]['shoot_messages'][user_id]
            )
            del room_states[room_id]['shoot_messages'][user_id]
        except Exception as e:
            logger.error(f"Не удалось удалить кнопку выстрела: {e}")


async def send_personal_message(user_id: int, text: str, context: ContextTypes.DEFAULT_TYPE, reply_markup=None):
    """Отправить личное сообщение пользователю"""
    try:
        await context.bot.send_message(
            chat_id=user_id,
            text=text,
            parse_mode='Markdown',
            reply_markup=reply_markup
        )
        return True
    except Exception as e:
        logger.error(f"Не удалось отправить сообщение пользователю {user_id}: {e}")
        return False


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик команды /start"""
    user = update.effective_user

    # Проверяем, есть ли параметр (для присоединения к комнате)
    if context.args and context.args[0].startswith('join_'):
        room_id = context.args[0].replace('join_', '')
        await join_room_via_start(update, context, room_id)
        return

    welcome_text = (
        f"Привет, {user.first_name}! 👋\n\n"
        "🎯 *Я бот для игры в Русскую Рулетку!*\n\n"
        "🎮 *Режимы игры:*\n"
        "1. *Личные комнаты* - создай комнату и пригласи друзей\n"
        "2. *Игра в чате* - играйте прямо в групповом чате\n\n"
        "📊 *Доступные команды:*\n"
        "• /createroom - Создать комнату\n"
        "• /join <ID> - Присоединиться к комнате\n"
        "• /startgame - Начать игру в комнате\n"
        "• /stats - Ваша статистика\n"
        "• /leaderboard - Таблица лидеров\n"
        "• /roulette @игрок - Начать игру в чате\n\n"
        "🔫 *Как играть:*\n"
        "1. Создайте комнату или присоединитесь к существующей\n"
        "2. Когда все игроки собраны, создатель начинает игру\n"
        "3. Выстрелы происходят в личных сообщениях с ботом\n"
        "4. Следите за ходом игры в общем чате\n\n"
        "⚡ *Значки:*\n"
        "• ⚡ - винстрик из 3+ побед\n"
        "• ✨ - винстрик из 2 побед\n"
        "• 👑 - рекордный винстрик (5+)\n"
    )

    await update.message.reply_text(welcome_text, parse_mode='Markdown')


async def join_room_via_start(update: Update, context: ContextTypes.DEFAULT_TYPE, room_id: str):
    """Присоединиться к комнате через /start"""
    user = update.effective_user

    if room_id not in active_rooms:
        await update.message.reply_text("❌ Комната не найдена или игра уже началась!")
        return

    game = active_rooms[room_id]

    if game.started:
        await update.message.reply_text("❌ Игра уже началась, присоединиться нельзя!")
        return

    success = game.add_player(user.id, user.username or user.first_name)

    if not success:
        await update.message.reply_text("❌ Не удалось присоединиться (комната заполнена или вы уже в игре)!")
        return

    db.join_room(room_id, user.id, user.username or user.first_name)

    # Отправляем уведомление создателю комнаты
    room_info = db.get_room(room_id)
    if room_info and room_info['creator_id'] != user.id:
        creator_notification = f"✅ *{user.username or user.first_name} присоединился к вашей комнате!*\n\n👥 Теперь игроков: {len(game.players)}/6"
        await send_personal_message(room_info['creator_id'], creator_notification, context)

    # Обновляем сообщение комнаты
    await update_room_info_message(room_id, context)

    # Отправляем сообщение игроку
    await update.message.reply_text(
        f"✅ Вы присоединились к комнате `{room_id}`!\n\n"
        f"👥 *Игроков в комнате:* {len(game.players)}/6\n\n"
        f"Ожидайте начала игры от создателя комнаты.",
        parse_mode='Markdown'
    )


async def create_room(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Создать комнату"""
    user = update.effective_user
    chat_id = update.effective_chat.id

    room_id = generate_room_id()

    game = RussianRouletteGame()
    game.add_player(user.id, user.username or user.first_name)

    db.create_room(room_id, user.id)
    active_rooms[room_id] = game

    # Инициализируем состояние комнаты
    room_states[room_id] = {
        'info_messages': {chat_id: None},
        'shoot_messages': {}
    }

    # Отправляем информационное сообщение
    message = await update.message.reply_text(
        f"🟢 *Комната Русской Рулетки создана!*\n\n"
        f"🆔 *ID комнаты:* `{room_id}`\n"
        f"👤 *Создатель:* {user.username or user.first_name}\n"
        f"👥 *Игроков:* 1/6\n\n"
        f"_Присоединяйтесь командой_ `/join {room_id}`\n"
        f"_Начать игру командой_ `/startgame`",
        parse_mode='Markdown'
    )

    # Сохраняем ID сообщения
    room_states[room_id]['info_messages'][chat_id] = message.message_id

    # Отправляем сообщение с кнопкой приглашения
    keyboard = [[InlineKeyboardButton("📋 Скопировать ID", callback_data=f"copy_{room_id}")]]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text(
        f"🎯 *Приглашение в игру*\n\n"
        f"ID комнаты: `{room_id}`\n\n"
        f"*Как присоединиться:*\n"
        f"1. Нажмите кнопку ниже чтобы скопировать ID\n"
        f"2. Отправьте друзьям команду: `/join {room_id}`\n"
        f"3. Или отправьте им эту ссылку: https://t.me/{(await context.bot.get_me()).username}?start=join_{room_id}",
        parse_mode='Markdown',
        reply_markup=reply_markup
    )


async def join_room_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Присоединиться к комнате командой /join"""
    user = update.effective_user
    chat_id = update.effective_chat.id

    if not context.args:
        await update.message.reply_text("ℹ️ *Используйте:* `/join <ID_комнаты>`", parse_mode='Markdown')
        return

    room_id = context.args[0].upper()

    if room_id not in active_rooms:
        await update.message.reply_text("❌ Комната не найдена или игра уже началась!")
        return

    game = active_rooms[room_id]

    if game.started:
        await update.message.reply_text("❌ Игра уже началась, присоединиться нельзя!")
        return

    success = game.add_player(user.id, user.username or user.first_name)

    if not success:
        await update.message.reply_text("❌ Не удалось присоединиться (комната заполнена или вы уже в игре)!")
        return

    db.join_room(room_id, user.id, user.username or user.first_name)

    # Добавляем сообщение в этом чате для отслеживания
    if room_id in room_states:
        room_states[room_id]['info_messages'][chat_id] = None

    # Отправляем уведомление создателю комнаты
    room_info = db.get_room(room_id)
    if room_info and room_info['creator_id'] != user.id:
        creator_notification = f"✅ *{user.username or user.first_name} присоединился к вашей комнате!*\n\n👥 Теперь игроков: {len(game.players)}/6"
        await send_personal_message(room_info['creator_id'], creator_notification, context)

    # Обновляем сообщение комнаты
    await update_room_info_message(room_id, context)

    # Отправляем сообщение игроку
    await update.message.reply_text(
        f"✅ Вы присоединились к комнате `{room_id}`!\n\n"
        f"👥 *Игроков в комнате:* {len(game.players)}/6\n\n"
        f"Ожидайте начала игры от создателя комнаты.",
        parse_mode='Markdown'
    )


async def start_game_room(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Начать игру в комнате"""
    user = update.effective_user

    room_id = None
    for rid, game in active_rooms.items():
        if any(p['id'] == user.id for p in game.players):
            room_id = rid
            break

    if not room_id:
        await update.message.reply_text("❌ Вы не в комнате!")
        return

    game = active_rooms[room_id]
    room_info = db.get_room(room_id)

    if not room_info or room_info['creator_id'] != user.id:
        await update.message.reply_text("❌ Только создатель комнаты может начать игру!")
        return

    if len(game.players) < 2:
        await update.message.reply_text("❌ Недостаточно игроков (минимум 2)!")
        return

    game.start_game()
    db.update_room(room_id, status='playing',
                   bullet_position=game.bullet_position,
                   current_position=game.current_position,
                   players=game.players)

    # Отправляем уведомление всем игрокам в ЛИЧНЫЕ СООБЩЕНИЯ
    current_player = game.get_current_player()
    for player in game.players:
        try:
            await context.bot.send_message(
                chat_id=player['id'],
                text=f"🎮 *Игра началась!*\n\n"
                     f"🆔 Комната: `{room_id}`\n"
                     f"👥 Игроков: {len(game.players)}\n\n"
                     f"*Первый ход:* {current_player['username'] if current_player else 'Неизвестно'}\n\n"
                     f"Когда придет ваша очередь, я пришлю вам кнопку для выстрела в ЭТОМ чате!",
                parse_mode='Markdown'
            )
        except Exception as e:
            logger.error(f"Не удалось уведомить игрока {player['id']}: {e}")

    # Обновляем сообщение комнаты
    await update_room_info_message(room_id, context)

    # Отправляем кнопку выстрела первому игроку в ЛИЧНЫЕ СООБЩЕНИЯ
    if current_player:
        await send_shoot_button_to_player(current_player['id'], room_id, context)

    await update.message.reply_text(
        "🎮 *Игра началась!*\n\n"
        "✅ Все игроки получили уведомления в личные сообщения.\n"
        "🔫 Выстрелы будут происходить в личных сообщениях с ботом.\n"
        "📢 Следите за ходом игры в этом чате.",
        parse_mode='Markdown'
    )


async def shoot_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик выстрела в личных сообщениях с ботом"""
    query = update.callback_query

    try:
        await query.answer()
    except Exception:
        pass

    user = query.from_user
    room_id = query.data.replace('shoot_', '')

    logger.info(f"Выстрел: пользователь {user.id} в комнате {room_id}")

    # 1. ПРОВЕРКА: Есть ли ожидающий выстрел для этого пользователя?
    if room_id not in pending_shots or user.id not in pending_shots[room_id]:
        # Удаляем старую кнопку
        try:
            await query.message.delete()
        except Exception:
            pass

        try:
            await context.bot.send_message(
                chat_id=user.id,
                text="❌ Эта кнопка устарела или вы уже сделали выстрел!",
                parse_mode='Markdown'
            )
        except Exception:
            pass
        return

    # 2. ПРОВЕРКА: Существует ли игра?
    if room_id not in active_rooms:
        # Проверяем, может игра завершилась?
        if room_id in finished_games:
            winner_info = finished_games[room_id]
            try:
                await context.bot.send_message(
                    chat_id=user.id,
                    text=f"🎮 *Игра уже завершена!*\n\n🏆 Победитель: {winner_info.get('winner', 'Неизвестно')}",
                    parse_mode='Markdown'
                )
            except Exception:
                pass
        else:
            try:
                await context.bot.send_message(
                    chat_id=user.id,
                    text="❌ Игра не найдена! Возможно, она была отменена.",
                    parse_mode='Markdown'
                )
            except Exception:
                pass

        # Удаляем ожидание выстрела
        if room_id in pending_shots and user.id in pending_shots[room_id]:
            del pending_shots[room_id][user.id]

        # Удаляем кнопку
        try:
            await query.message.delete()
        except Exception:
            pass
        return

    # 3. Получаем игру
    game = active_rooms[room_id]

    # 4. Проверяем, что это ход текущего игрока
    current_player = game.get_current_player()
    if not current_player or current_player['id'] != user.id:
        # Удаляем ожидание выстрела
        if room_id in pending_shots and user.id in pending_shots[room_id]:
            del pending_shots[room_id][user.id]

        try:
            await query.edit_message_text(
                text="❌ Сейчас не ваш ход! Возможно, игра уже перешла к следующему игроку.",
                parse_mode='Markdown'
            )
        except Exception:
            try:
                await context.bot.send_message(
                    chat_id=user.id,
                    text="❌ Сейчас не ваш ход!",
                    parse_mode='Markdown'
                )
                await query.message.delete()
            except Exception:
                pass
        return

    # 5. Удаляем ожидание выстрела
    if room_id in pending_shots and user.id in pending_shots[room_id]:
        del pending_shots[room_id][user.id]

    # 6. Совершаем выстрел
    shot_fired, player = game.pull_trigger()

    # 7. Обновляем статистику
    if shot_fired:
        db.update_user_stats(player['id'], player['username'], died=True)

        # Уведомляем выбывшего в ЛИЧНЫЕ СООБЩЕНИЯ
        try:
            await context.bot.send_message(
                chat_id=player['id'],
                text=f"💀 *Вы выбыли из игры!*\n\nКомната: `{room_id}`\n\nВы можете наблюдать за продолжением игры в общем чате.",
                parse_mode='Markdown'
            )
        except Exception as e:
            logger.error(f"Не удалось уведомить выбывшего: {e}")

    # 8. Результат выстрела (для текущего игрока)
    if shot_fired:
        result_text_for_player = f"💥 *БАХ!* К сожалению, вы выбываете из игры!"
    else:
        result_text_for_player = f"🔫 *Щелк!* Вы остаётесь в живых!"

    # 9. Отправляем результат в общий чат
    if shot_fired:
        result_text_for_chat = f"💥 *БАХ!* {player['username']} выбывает!"
    else:
        result_text_for_chat = f"🔫 *Щелк!* {player['username']} остаётся в живых!"

    # Отправляем в чаты, где есть информационное сообщение
    if room_id in room_states:
        for chat_id in room_states[room_id].get('info_messages', {}).keys():
            try:
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=result_text_for_chat,
                    parse_mode='Markdown'
                )
            except Exception as e:
                logger.error(f"Не удалось отправить в чат {chat_id}: {e}")

    # 10. Проверяем окончание игры
    if game.is_game_over():
        if game.winner:
            # Обновляем статистику
            db.update_user_stats(game.winner['id'], game.winner['username'],
                                 win=True, total_games_add=1)

            for p in game.players:
                if p['id'] != game.winner['id']:
                    db.update_user_stats(p['id'], p['username'],
                                         win=False, total_games_add=1)

            # Сохраняем в историю завершенных игр
            finished_games[room_id] = {
                'winner': game.winner['username'],
                'players': [p['username'] for p in game.players],
                'room_id': room_id
            }

            # Сохраняем историю в БД
            duration = game.get_duration()
            db.save_game_history(
                game_type='room',
                room_id=room_id,
                winner_id=game.winner['id'],
                players=game.players,
                bullet_position=game.bullet_position,
                turns=game.turns,
                duration_seconds=duration or 0
            )

            winner_stats = db.get_user_stats(game.winner['id'])
            win_streak_text = ""
            if winner_stats and winner_stats['win_streak'] > 1:
                win_streak_text = f"\n🔥 *Винстрик:* {winner_stats['win_streak']}"

            final_text = f"🎉 *ИГРА ОКОНЧЕНА!*\n\n🏆 *ПОБЕДИТЕЛЬ:* {game.winner['username']}{win_streak_text}"

            # Уведомляем всех игроков в ЛИЧНЫЕ СООБЩЕНИЯ
            for p in game.players:
                try:
                    if p['id'] == game.winner['id']:
                        await context.bot.send_message(
                            chat_id=p['id'],
                            text=f"🏆 *ВЫ ПОБЕДИЛИ!*\n\nКомната: `{room_id}`\nПоздравляем с победой!{win_streak_text}",
                            parse_mode='Markdown'
                        )
                    else:
                        await context.bot.send_message(
                            chat_id=p['id'],
                            text=f"🎮 *Игра окончена!*\n\nКомната: `{room_id}`\nПобедитель: {game.winner['username']}",
                            parse_mode='Markdown'
                        )
                except Exception as e:
                    logger.error(f"Не удалось уведомить игрока {p['id']}: {e}")

            # Отправляем финал в общий чат
            if room_id in room_states:
                for chat_id in room_states[room_id].get('info_messages', {}).keys():
                    try:
                        await context.bot.send_message(
                            chat_id=chat_id,
                            text=final_text,
                            parse_mode='Markdown'
                        )
                    except Exception as e:
                        logger.error(f"Не удалось отправить финал в чат {chat_id}: {e}")

            logger.info(f"Игра {room_id} завершена. Победитель: {game.winner['username']}")

        # Удаляем игру из активных
        if room_id in active_rooms:
            del active_rooms[room_id]

        # Очищаем ожидания выстрелов для этой комнаты
        if room_id in pending_shots:
            del pending_shots[room_id]

        # Редактируем сообщение с кнопкой
        try:
            await query.edit_message_text(
                text=f"{result_text_for_player}\n\n🎮 *Игра завершена!*",
                parse_mode='Markdown'
            )
        except Exception:
            try:
                await context.bot.send_message(
                    chat_id=user.id,
                    text=f"{result_text_for_player}\n\n🎮 *Игра завершена!*",
                    parse_mode='Markdown'
                )
            except Exception:
                pass

        return

    # 11. Обновляем информационное сообщение в чате
    await update_room_info_message(room_id, context)

    # 12. Отправляем кнопку выстрела следующему игроку
    next_player = game.get_current_player()
    if next_player:
        # Добавляем ожидание выстрела
        if room_id not in pending_shots:
            pending_shots[room_id] = {}
        pending_shots[room_id][next_player['id']] = True

        # Отправляем кнопку выстрела в ЛИЧНЫЕ СООБЩЕНИЯ
        keyboard = [[InlineKeyboardButton("🔫 ВЫСТРЕЛ!", callback_data=f"shoot_{room_id}")]]
        reply_markup = InlineKeyboardMarkup(keyboard)

        try:
            await context.bot.send_message(
                chat_id=next_player['id'],
                text="🎮 *ВАШ ХОД!*\n\nНажмите кнопку ниже чтобы выстрелить...",
                parse_mode='Markdown',
                reply_markup=reply_markup
            )
        except Exception as e:
            logger.error(f"Не удалось отправить кнопку игроку {next_player['id']}: {e}")
            # Если не удалось отправить, пробуем отправить в чат
            if room_id in room_states:
                for chat_id in room_states[room_id].get('info_messages', {}).keys():
                    try:
                        await context.bot.send_message(
                            chat_id=chat_id,
                            text=f"⚠️ Не удалось отправить кнопку выстрела игроку {next_player['username']}. Попросите его написать боту в личные сообщения.",
                            parse_mode='Markdown'
                        )
                    except Exception:
                        pass

    # 13. Обновляем сообщение текущего игрока
    try:
        await query.edit_message_text(
            text=f"{result_text_for_player}\n\n✅ Выстрел совершен!\n\nСледите за игрой в общем чате.",
            parse_mode='Markdown'
        )
    except Exception:
        try:
            await context.bot.send_message(
                chat_id=user.id,
                text=f"{result_text_for_player}\n\n✅ Выстрел совершен!\n\nСледите за игрой в общем чате.",
                parse_mode='Markdown'
            )
        except Exception:
            pass

async def copy_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик копирования ID комнаты"""
    query = update.callback_query
    room_id = query.data.replace('copy_', '')

    await query.answer(f"ID комнаты скопирован: {room_id}", show_alert=True)


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показать статистику пользователя"""
    user = update.effective_user

    stats = db.get_user_stats(user.id)

    if not stats or stats['total_games'] == 0:
        await update.message.reply_text(
            "📊 *У вас ещё нет статистики.*\n"
            "Сыграйте хотя бы одну игру!",
            parse_mode='Markdown'
        )
        return

    win_rate = (stats['wins'] / stats['total_games'] * 100) if stats['total_games'] > 0 else 0
    kd_ratio = (stats['kills'] / stats['deaths']) if stats['deaths'] > 0 else stats['kills']

    if win_rate >= 60:
        rank = "🎯 Снайпер"
    elif win_rate >= 40:
        rank = "🔫 Стрелок"
    elif win_rate >= 20:
        rank = "🎮 Игрок"
    else:
        rank = "🎪 Новичок"

    streak_icon = ""
    if stats['win_streak'] >= 5:
        streak_icon = "🔥🔥🔥"
    elif stats['win_streak'] >= 3:
        streak_icon = "🔥"

    stats_text = (
        f"📊 *Статистика {user.username or user.first_name}*\n"
        f"🏅 *Ранг:* {rank}\n\n"
        f"🎮 *Всего игр:* {stats['total_games']}\n"
        f"🏆 *Побед:* {stats['wins']}\n"
        f"💀 *Поражений:* {stats['losses']}\n"
        f"📈 *Винрейт:* {win_rate:.1f}%\n\n"
        f"⚡ *Текущий винстрик:* {stats['win_streak']} {streak_icon}\n"
        f"📊 *Макс. винстрик:* {stats['max_win_streak']}\n\n"
        f"🎯 *Убийств:* {stats['kills']}\n"
        f"☠️ *Смертей:* {stats['deaths']}\n"
        f"⚖️ *K/D:* {kd_ratio:.2f}\n\n"
        f"⏰ *Последняя игра:* {stats['last_game'][:16] if stats['last_game'] else 'никогда'}"
    )

    await update.message.reply_text(stats_text, parse_mode='Markdown')


async def leaderboard_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показать таблицу лидеров"""
    # Получаем тип таблицы из сообщения (без @botusername)
    args = context.args if context.args else []
    board_type = 'wins'

    if args:
        # Берем первый аргумент, удаляем возможные упоминания бота
        board_type = args[0].lower()
        if '@' in board_type:
            board_type = board_type.split('@')[0]

    valid_types = ['wins', 'streak', 'kills', 'ratio']

    if board_type not in valid_types:
        board_type = 'wins'

    leaders = db.get_leaderboard(by=board_type)

    if not leaders:
        await update.message.reply_text("📊 Пока нет статистики для таблицы лидеров!")
        return

    titles = {
        'wins': '🏆 *Лидеры по победам*',
        'streak': '⚡ *Лидеры по винстрикам*',
        'kills': '🎯 *Лидеры по убийствам*',
        'ratio': '📈 *Лучший винрейт*'
    }

    text = f"{titles[board_type]}\n\n"

    for i, player in enumerate(leaders[:10]):
        medal = ["🥇", "🥈", "🥉"][i] if i < 3 else f"{i + 1}."

        if board_type == 'wins':
            value = f"🏆 {player['wins']} побед"
        elif board_type == 'streak':
            value = f"⚡ {player['win_streak']} (рекорд: {player['max_win_streak']})"
        elif board_type == 'kills':
            value = f"🎯 {player['kills']} убийств"
        elif board_type == 'ratio':
            win_rate = player['win_ratio'] * 100 if player['win_ratio'] else 0
            value = f"📈 {win_rate:.1f}% винрейт"

        streak_icons = ""
        if player['win_streak'] >= 3:
            streak_icons = "⚡"

        text += f"{medal} {player['username']} {streak_icons}\n   {value}\n"

    text += "\n💡 *Используйте:*\n"
    text += "`/leaderboard wins` - по победам\n"
    text += "`/leaderboard streak` - по винстрикам\n"
    text += "`/leaderboard kills` - по убийствам\n"
    text += "`/leaderboard ratio` - по винрейту"

    await update.message.reply_text(text, parse_mode='Markdown')


async def roulette_chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Начать игру в групповом чате - выстрелы В ЭТОМ ЖЕ ЧАТЕ"""
    chat_id = update.effective_chat.id

    if update.effective_chat.type not in ['group', 'supergroup']:
        await update.message.reply_text("❌ Эта команда работает только в групповых чатах!")
        return

    if chat_id in active_chat_games:
        await update.message.reply_text("❌ В этом чате уже идёт игра!")
        return

    game = RussianRouletteGame()
    active_chat_games[chat_id] = game

    user = update.effective_user
    game.add_player(user.id, user.username or user.first_name)

    # Добавляем упомянутых игроков
    if update.message.entities:
        for entity in update.message.entities:
            if entity.type == "text_mention":
                mentioned_user = entity.user
                game.add_player(mentioned_user.id,
                                mentioned_user.username or mentioned_user.first_name)

    player_list = "\n".join([
        f"{i + 1}. {p['username']}"
        for i, p in enumerate(game.players)
    ])

    keyboard = [
        [InlineKeyboardButton("🎮 Присоединиться", callback_data=f"join_chat_{chat_id}")],
        [InlineKeyboardButton("▶️ Начать игру", callback_data=f"start_chat_{chat_id}")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    message = await update.message.reply_text(
        f"🎯 *Создана новая игра в Русскую Рулетку!*\n\n"
        f"👤 *Организатор:* {user.username or user.first_name}\n"
        f"👥 *Игроков:* {len(game.players)}/6\n\n"
        f"📋 *Список игроков:*\n{player_list}\n\n"
        "Нажмите кнопку ниже чтобы присоединиться!",
        parse_mode='Markdown',
        reply_markup=reply_markup
    )

    # Сохраняем ID сообщения с игрой
    chat_game_messages[chat_id] = message.message_id


async def join_chat_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Присоединиться к игре в чате"""
    query = update.callback_query
    await query.answer()

    user = query.from_user
    chat_id = int(query.data.replace('join_chat_', ''))

    if chat_id not in active_chat_games:
        await query.edit_message_text(text="❌ Игра не найдена или уже завершена!")
        return

    game = active_chat_games[chat_id]

    if game.started:
        await query.answer("❌ Игра уже началась!", show_alert=True)
        return

    success = game.add_player(user.id, user.username or user.first_name)

    if not success:
        await query.answer("❌ Не удалось присоединиться (уже в игре или комната заполнена)!", show_alert=True)
        return

    player_list = "\n".join([
        f"{i + 1}. {game.format_player_name(p, db)}"
        for i, p in enumerate(game.players)
    ])

    keyboard = [
        [InlineKeyboardButton("🎮 Присоединиться", callback_data=f"join_chat_{chat_id}")],
        [InlineKeyboardButton("▶️ Начать игру", callback_data=f"start_chat_{chat_id}")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        text=f"🎯 *Игра в Русскую Рулетку*\n\n"
             f"✅ {user.username or user.first_name} присоединился!\n\n"
             f"👥 *Игроки ({len(game.players)}/6):*\n{player_list}\n\n"
             f"Нажмите 'Начать игру', когда все присоединятся.",
        parse_mode='Markdown',
        reply_markup=reply_markup
    )


async def start_chat_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Начать игру в чате - кнопка выстрела в ЭТОМ ЖЕ ЧАТЕ"""
    query = update.callback_query
    await query.answer()

    chat_id = int(query.data.replace('start_chat_', ''))

    if chat_id not in active_chat_games:
        await query.edit_message_text(text="❌ Игра не найдена!")
        return

    game = active_chat_games[chat_id]

    if len(game.players) < 2:
        await query.answer("❌ Недостаточно игроков (минимум 2)!", show_alert=True)
        return

    if game.started:
        await query.answer("❌ Игра уже началась!", show_alert=True)
        return

    # Начинаем игру
    game.start_game()

    # Отправляем сообщение с кнопкой выстрела В ЭТОТ ЖЕ ЧАТ
    current_player = game.get_current_player()

    keyboard = [[InlineKeyboardButton("🔫 ВЫСТРЕЛ!", callback_data=f"shoot_chat_{chat_id}")]]
    reply_markup = InlineKeyboardMarkup(keyboard)

    status_text = (
        f"🎮 *Игра началась!*\n\n"
        f"👥 *Игроков:* {len(game.players)}\n"
        f"🎯 *Сейчас ходит:* {current_player['username'] if current_player else 'Неизвестно'}\n\n"
        f"Нажмите кнопку ниже чтобы выстрелить!"
    )

    # Редактируем текущее сообщение
    await query.edit_message_text(
        text=status_text,
        parse_mode='Markdown',
        reply_markup=reply_markup
    )


async def shoot_chat_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик выстрела в групповом чате"""
    query = update.callback_query

    try:
        await query.answer()
    except Exception as e:
        logger.debug(f"Ошибка ответа на callback: {e}")

    user = query.from_user
    data = query.data

    # Извлекаем chat_id из callback_data
    if not data.startswith('shoot_chat_'):
        logger.error(f"Неправильный формат callback_data: {data}")
        return

    chat_id = int(data.replace('shoot_chat_', ''))

    logger.info(f"Выстрел в чате от {user.username} (ID: {user.id}) в чате {chat_id}")

    # Проверяем, существует ли игра в этом чате
    if chat_id not in active_chat_games:
        logger.warning(f"Игра в чате {chat_id} не найдена!")

        # Пробуем отредактировать сообщение
        try:
            await query.edit_message_text(
                text="❌ Игра не найдена или уже завершена!",
                parse_mode='Markdown'
            )
        except Exception as e:
            if "Message is not modified" not in str(e):
                logger.error(f"Ошибка редактирования: {e}")
                # Пробуем отправить новое сообщение
                try:
                    await context.bot.send_message(
                        chat_id=chat_id,
                        text="❌ Игра не найдена или уже завершена!",
                        parse_mode='Markdown'
                    )
                except Exception:
                    pass

        # Пробуем удалить старую кнопку
        try:
            await query.message.delete()
        except Exception:
            pass

        return

    game = active_chat_games[chat_id]

    # Проверяем, что игра начата
    if not game.started:
        try:
            await query.answer("❌ Игра ещё не началась!", show_alert=True)
        except Exception:
            pass
        return

    # Проверяем, что это ход текущего игрока
    current_player = game.get_current_player()
    if not current_player or current_player['id'] != user.id:
        try:
            await query.answer(f"❌ Сейчас ходит {current_player['username'] if current_player else 'другой игрок'}!",
                               show_alert=True)
        except Exception:
            pass
        return

    # Совершаем выстрел
    shot_fired, player = game.pull_trigger()

    # Обновляем статистику
    if shot_fired:
        db.update_user_stats(player['id'], player['username'], died=True)

    # Формируем текст результата
    if shot_fired:
        result_text = f"💥 *БАХ!* {player['username']} выбывает!"
    else:
        result_text = f"🔫 *Щелк!* {player['username']} остаётся в живых!"

    # Проверяем окончание игры
    if game.is_game_over():
        if game.winner:
            # Обновляем статистику победителя
            db.update_user_stats(game.winner['id'], game.winner['username'],
                                 win=True, total_games_add=1)

            # Обновляем статистику проигравших
            for p in game.players:
                if p['id'] != game.winner['id']:
                    db.update_user_stats(p['id'], p['username'],
                                         win=False, total_games_add=1)

            # Сохраняем историю
            duration = game.get_duration()
            db.save_game_history(
                game_type='chat',
                chat_id=chat_id,
                winner_id=game.winner['id'],
                players=game.players,
                bullet_position=game.bullet_position,
                turns=game.turns,
                duration_seconds=duration or 0
            )

            winner_stats = db.get_user_stats(game.winner['id'])
            win_streak_text = ""
            if winner_stats and winner_stats['win_streak'] > 1:
                win_streak_text = f"\n🔥 *Винстрик:* {winner_stats['win_streak']}"

            final_text = (
                f"{result_text}\n\n"
                f"🎉 *ИГРА ОКОНЧЕНА!*\n\n"
                f"🏆 *ПОБЕДИТЕЛЬ:* {game.winner['username']}{win_streak_text}"
            )

            # Показываем финальное сообщение
            try:
                await query.edit_message_text(
                    text=final_text,
                    parse_mode='Markdown'
                )
            except Exception as e:
                if "Message is not modified" not in str(e):
                    logger.error(f"Ошибка редактирования финала: {e}")
                    try:
                        await context.bot.send_message(
                            chat_id=chat_id,
                            text=final_text,
                            parse_mode='Markdown'
                        )
                    except Exception:
                        pass

            # Удаляем игру
            del active_chat_games[chat_id]
            if chat_id in chat_game_messages:
                del chat_game_messages[chat_id]

        return

    # Игра продолжается - показываем следующий ход
    next_player = game.get_current_player()

    # Подготавливаем новую кнопку выстрела
    keyboard = [[InlineKeyboardButton("🔫 ВЫСТРЕЛ!", callback_data=f"shoot_chat_{chat_id}")]]
    reply_markup = InlineKeyboardMarkup(keyboard)

    alive_count = len(game.get_alive_players())
    status_text = (
        f"{result_text}\n\n"
        f"🎮 *Игра продолжается!*\n\n"
        f"👥 *Осталось в живых:* {alive_count}/{len(game.players)}\n"
        f"🎯 *Следующий ход:* {next_player['username'] if next_player else 'Неизвестно'}\n\n"
        f"Нажмите кнопку ниже чтобы выстрелить!"
    )

    # Обновляем сообщение с новой кнопкой
    try:
        await query.edit_message_text(
            text=status_text,
            parse_mode='Markdown',
            reply_markup=reply_markup
        )
    except Exception as e:
        if "Message is not modified" not in str(e):
            logger.error(f"Ошибка редактирования: {e}")
            # Пробуем отправить новое сообщение
            try:
                new_message = await context.bot.send_message(
                    chat_id=chat_id,
                    text=status_text,
                    parse_mode='Markdown',
                    reply_markup=reply_markup
                )
                # Сохраняем ID нового сообщения
                chat_game_messages[chat_id] = new_message.message_id
            except Exception as send_error:
                logger.error(f"Не удалось отправить новое сообщение: {send_error}")


async def cancel_game(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Отменить игру"""
    user = update.effective_user
    chat_id = update.effective_chat.id

    # Проверяем комнаты
    room_id = None
    for rid, game in active_rooms.items():
        if any(p['id'] == user.id for p in game.players):
            room_id = rid
            break

    if room_id:
        game = active_rooms[room_id]
        room_info = db.get_room(room_id)

        if room_info and room_info['creator_id'] == user.id:
            # Уведомляем всех игроков
            for player in game.players:
                if player['id'] != user.id:
                    await send_personal_message(
                        player['id'],
                        f"❌ *Игра отменена!*\n\nКомната `{room_id}` была отменена создателем.",
                        context
                    )

            del active_rooms[room_id]
            db.delete_room(room_id)
            if room_id in room_states:
                del room_states[room_id]

            await update.message.reply_text("❌ Игра отменена создателем комнаты.")
            return

    # Проверяем игры в чатах
    if chat_id in active_chat_games:
        game = active_chat_games[chat_id]

        if game.players and game.players[0]['id'] == user.id:
            del active_chat_games[chat_id]
            db.delete_chat_game(chat_id)
            if chat_id in chat_game_messages:
                del chat_game_messages[chat_id]
            await update.message.reply_text("❌ Игра отменена создателем.")
            return

    await update.message.reply_text("❌ У вас нет прав для отмены игры или игра не найдена.")


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показать справку"""
    help_text = (
        "🎯 *Русская Рулетка - Справка*\n\n"
        "📋 *Основные команды:*\n"
        "• /createroom - Создать новую комнату\n"
        "• /join <ID> - Присоединиться к комнате\n"
        "• /startgame - Начать игру (для создателя комнаты)\n"
        "• /stats - Ваша статистика\n"
        "• /leaderboard - Таблица лидеров\n"
        "• /roulette @игрок - Начать игру в чате\n"
        "• /cancel - Отменить игру\n\n"
        "🎮 *Как играть:*\n"
        "1. Создайте комнату командой /createroom\n"
        "2. Пригласите друзей (они используют /join <ID_комнаты>)\n"
        "3. Когда все собрались, создатель использует /startgame\n"
        "4. Выстрелы происходят в личных сообщениях с ботом\n"
        "5. Следите за ходом игры в общем чате\n\n"
        "📊 *Статистика:*\n"
        "• /stats - ваша личная статистика\n"
        "• /leaderboard - общая таблица лидеров\n"
        "• /leaderboard streak - лидеры по винстрикам\n"
        "• /leaderboard kills - лидеры по убийствам\n"
        "• /leaderboard ratio - лучший винрейт\n\n"
        "⚡ *Значки винстриков:*\n"
        "• ⚡ - 3+ победы подряд\n"
        "• ✨ - 2 победы подряд\n"
        "• 👑 - рекордный винстрик (5+)"
    )

    await update.message.reply_text(help_text, parse_mode='Markdown')


async def set_commands(application: Application):
    """Установить команды бота в меню"""
    commands = [
        ("createroom", "Создать комнату для игры"),
        ("join", "Присоединиться к комнате"),
        ("startgame", "Начать игру в комнате"),
        ("stats", "Моя статистика"),
        ("leaderboard", "Таблица лидеров"),
        ("roulette", "Начать игру в чате"),
        ("help", "Справка по командам"),
        ("cancel", "Отменить игру")
    ]

    await application.bot.set_my_commands(commands)


async def post_init(application: Application):
    """Функция инициализации после запуска"""
    await set_commands(application)


async def start_room_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Начать игру в комнате (callback из кнопки)"""
    query = update.callback_query
    await query.answer()

    user = query.from_user
    room_id = query.data.replace('start_room_', '')

    if room_id not in active_rooms:
        await query.edit_message_text(text="❌ Комната не найдена!")
        return

    game = active_rooms[room_id]
    room_info = db.get_room(room_id)

    if not room_info or room_info['creator_id'] != user.id:
        await query.answer("❌ Только создатель комнаты может начать игру!", show_alert=True)
        return

    if len(game.players) < 2:
        await query.answer("❌ Недостаточно игроков (минимум 2)!", show_alert=True)
        return

    # Начинаем игру
    game.start_game()
    db.update_room(room_id, status='playing',
                   bullet_position=game.bullet_position,
                   current_position=game.current_position,
                   players=game.players)

    # Отправляем уведомление всем игрокам в личные сообщения
    current_player = game.get_current_player()
    for player in game.players:
        try:
            await context.bot.send_message(
                chat_id=player['id'],
                text=f"🎮 *Игра началась!*\n\n"
                     f"🆔 Комната: `{room_id}`\n"
                     f"👥 Игроков: {len(game.players)}\n\n"
                     f"*Первый ход:* {current_player['username'] if current_player else 'Неизвестно'}\n\n"
                     f"Когда придет ваша очередь, я пришлю вам кнопку для выстрела!",
                parse_mode='Markdown'
            )
        except Exception as e:
            logger.error(f"Не удалось уведомить игрока {player['id']}: {e}")

    # Обновляем информационное сообщение
    await update_room_info_message(room_id, context)

    # Отправляем кнопку выстрела первому игроку
    if current_player:
        await send_shoot_button_to_player(current_player['id'], room_id, context)

    # Редактируем сообщение комнаты
    try:
        await query.edit_message_text(
            text=f"🎮 *Игра началась!*\n\n"
                 f"Комната: `{room_id}`\n"
                 f"Игроков: {len(game.players)}\n\n"
                 f"Выстрелы происходят в личных сообщениях с ботом.",
            parse_mode='Markdown'
        )
    except Exception as e:
        logger.error(f"Не удалось отредактировать сообщение: {e}")2

def main():
    """Запуск бота"""
    application = Application.builder().token(TOKEN).post_init(post_init).build()

    # Регистрация обработчиков команд
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("createroom", create_room))
    application.add_handler(CommandHandler("join", join_room_command))
    application.add_handler(CommandHandler("startgame", start_game_room))
    application.add_handler(CommandHandler("stats", stats_command))
    application.add_handler(CommandHandler("leaderboard", leaderboard_command))
    application.add_handler(CommandHandler("roulette", roulette_chat))
    application.add_handler(CommandHandler("cancel", cancel_game))

    # ВАЖНО: Правильный порядок обработчиков!
    # Сначала более специфичные (длинные) паттерны, потом общие

    # 1. Обработчик для выстрелов в ЧАТ-играх (групповых)
    application.add_handler(CallbackQueryHandler(shoot_chat_callback, pattern="^shoot_chat_"))

    # 2. Обработчик для присоединения к чат-играм
    application.add_handler(CallbackQueryHandler(join_chat_callback, pattern="^join_chat_"))

    # 3. Обработчик для начала чат-игр
    application.add_handler(CallbackQueryHandler(start_chat_callback, pattern="^start_chat_"))

    # 4. Обработчик для копирования ID комнат
    application.add_handler(CallbackQueryHandler(copy_callback, pattern="^copy_"))

    # 5. Обработчик для начала комнатных игр
    application.add_handler(CallbackQueryHandler(start_room_callback, pattern="^start_room_"))

    # 6. Обработчик для выстрелов в КОМНАТНЫХ играх (личные сообщения)
    application.add_handler(CallbackQueryHandler(shoot_callback, pattern="^shoot_"))

    # Запуск бота
    logger.info("Бот запущен...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == '__main__':
    main()