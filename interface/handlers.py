"""
Обработчики команд и сообщений Telegram бота.
Разделение логики обработки от основного бота.
"""

from telegram import Update
from telegram.ext import ContextTypes
import logging
import os
import time
import metrics

logger = logging.getLogger(__name__)


class BotHandlers:
    """Обработчики команд и сообщений бота."""

    def __init__(
        self,
        session_manager,
        context_retriever,
        response_generator,
        user_db,
        vector_db
    ):
        """
        Инициализирует обработчики.

        Args:
            session_manager: Менеджер сессий
            context_retriever: Получатель контекста
            response_generator: Генератор ответов
            user_db: База данных пользователей
            vector_db: Векторная БД
        """
        self.session_manager = session_manager
        self.context_retriever = context_retriever
        self.response_generator = response_generator
        self.user_db = user_db
        self.vector_db = vector_db

        logger.info("BotHandlers инициализированы")

    async def start_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Обработчик команды /start"""
        user_id = update.effective_user.id
        user_name = update.effective_user.first_name

        # Создаем/обновляем пользователя в БД
        self.user_db.create_or_update_user(user_id, name=user_name)

        # Создаем сессию
        session = self.session_manager.get_or_create_session(user_id)

        welcome_message = """👋 Привет! Я AI ассистент с доступом к базе знаний.

Я могу ответить на ваши вопросы, используя информацию из внутренних документов.

📝 Просто отправьте мне свой вопрос, и я постараюсь помочь!

Команды:
/help - справка
/stats и /export — отчёты для владельца
/clear - очистить историю диалога

Пример вопроса: "Какая корпоративная культура в компании?"
"""
        await update.message.reply_text(welcome_message)

        logger.info(f"Пользователь {user_id} ({user_name}) начал работу с ботом")

    async def help_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Обработчик команды /help"""
        help_message = """📖 Справка по использованию бота:

🔹 Как задать вопрос:
Просто напишите свой вопрос обычным текстом. Например:
- "Какие инструменты использует команда разработки?"
- "Расскажи про политику удаленной работы"
- "Что такое корпоративная культура компании?"

🔹 Доступные команды:
/start - приветствие
/help - эта справка
/stats и /export — отчёты для владельца
/clear - очистить историю диалога

🔹 Как работает бот:
1. Я ищу релевантную информацию в базе знаний
2. Использую найденную информацию для формирования ответа
3. Отвечаю на основе реальных документов компании

❗ Важно: Я отвечаю только на основе информации из базы знаний. Если нужной информации нет, я честно об этом сообщу.
"""
        await update.message.reply_text(help_message)

    async def _authorized(self, update):
        if (update.effective_chat.type == "private" and
                str(update.effective_user.id) == os.getenv("ADMIN_TELEGRAM_ID")):
            return True
        await update.message.reply_text("Отчёт доступен владельцу в личном чате.")
        return False

    async def export_command(self, update, context):
        if await self._authorized(update):
            try:
                await update.message.reply_document(document=metrics.export_csv(), filename="metrics.csv")
            except Exception:
                await update.message.reply_text("Не удалось выгрузить журнал.")

    async def stats_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Обработчик команды /stats"""
        try:
            if not await self._authorized(update):
                return
            vector_stats = self.vector_db.get_stats()

            # Статистика пользователей
            user_count = self.user_db.get_user_count()

            # Статистика сессий
            active_sessions = self.session_manager.get_active_session_count()

            stats_message = f"""📊 Статистика:

📚 База знаний:
  • Коллекция: {vector_stats['name']}
  • Документов: {vector_stats['document_count']}

👥 Пользователи:
  • Всего пользователей: {user_count}
  • Активных сессий: {active_sessions}

{metrics.summary()}
"""
            await update.message.reply_text(stats_message)

        except Exception as e:
            logger.error(f"Ошибка получения статистики: {e}")
            await update.message.reply_text("Ошибка получения статистики")

    async def clear_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Обработчик команды /clear - очистка истории диалога"""
        user_id = update.effective_user.id

        session = self.session_manager.get_session(user_id)
        if session:
            session.clear_conversation_history()
            await update.message.reply_text("✅ История диалога очищена!")
        else:
            await update.message.reply_text("ℹ️ История диалога пуста.")

        logger.info(f"Пользователь {user_id} очистил историю")

    async def handle_message(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        """Обработчик текстовых сообщений (вопросов пользователя)"""
        user_id = update.effective_user.id
        user_name = update.effective_user.first_name
        user_query = update.message.text

        start = time.monotonic()
        metrics.tokens.set(None)
        status, error = "error", ""
        documents, answer = [], ""
        try:
            await update.message.chat.send_action(action="typing")
            # Обновляем пользователя в БД
            self.user_db.create_or_update_user(user_id, name=user_name)
            self.user_db.increment_message_count(user_id)

            # Получаем или создаем сессию
            session = self.session_manager.get_or_create_session(user_id)

            # Добавляем запрос пользователя в историю
            session.add_message("user", user_query)

            # 1. Получаем релевантный контекст из векторной БД
            logger.info("Поиск контекста")
            documents = self.context_retriever.retrieve(user_query)

            logger.info(f"Найдено документов: {len(documents)}")

            # 2. Получаем историю диалога
            conversation_history = session.get_conversation_history(
                max_messages=10,
                include_timestamps=False
            )

            # 3. Генерируем ответ
            answer = self.response_generator.generate(
                query=user_query,
                context_documents=documents,
                conversation_history=conversation_history[:-1] if conversation_history else None
            )

                        # 4. Извлекаем служебную строку источников
            sources = []
            used_documents = []

            lines = answer.strip().splitlines()

            if lines and lines[-1].strip().startswith("SOURCES:"):
                source_line = lines.pop().strip()
                source_ids = source_line.split(":", 1)[1].strip()

                if source_ids.upper() != "NONE":
                    for item in source_ids.split(","):
                        item = item.strip()

                        if item.isascii() and item.isdigit() and len(item) <= 6:
                            index = int(item) - 1

                            if 0 <= index < len(documents):
                                used_documents.append(documents[index])

            # Удаляем служебные строки из ответа
            answer = "\n".join(
                line for line in lines
                if not line.strip().startswith("SOURCES:")
            ).strip()

            if not answer:
                raise ValueError("Получен пустой ответ модели")

            # Получаем только выбранные источники
            if used_documents:
                sources = list(dict.fromkeys(
                    self.context_retriever.get_sources(used_documents)
                ))

            # Сохраняем очищенный ответ в истории диалога
            session.add_message("assistant", answer)

            # 5. Форматируем ответ для пользователя
            if sources:
                sources_text = "\n\n📚 Источники:\n" + "\n".join(
                    f"• {src}" for src in sources
                )
                full_response = answer + sources_text
            else:
                full_response = answer

            # 6. Отправляем ответ
            await update.message.reply_text(full_response)

            status = "sent"
        except Exception as e:
            error = type(e).__name__
            logger.error("Ошибка обработки сообщения: %s", error)
            await update.message.reply_text("Не удалось обработать вопрос. Попробуйте ещё раз.")
        finally:
            try:
                metrics.log_interaction(start, status, len(documents), len(user_query), len(answer or ""), error)
            except Exception:
                logger.error("Не удалось записать метрики")
