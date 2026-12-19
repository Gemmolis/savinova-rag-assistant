"""Офлайн-проверка обработчика без внешних API."""
import asyncio, os, sys, tempfile, runpy
from unittest.mock import MagicMock, AsyncMock, patch
import metrics

async def check():
    with patch.dict(sys.modules, {'telegram': MagicMock(), 'telegram.ext': MagicMock()}):
        cls = runpy.run_path('interface/handlers.py')['BotHandlers']
    bot = cls(*[MagicMock() for _ in range(5)])
    bot.context_retriever.retrieve.return_value = [{'source':'demo'}]
    bot.context_retriever.get_sources.return_value = ['demo']
    bot.response_generator.generate.return_value = 'Ответ'
    bot.vector_db.get_stats.return_value = dict(name='demo',document_count=4)
    u = MagicMock()
    u.message = AsyncMock()
    u.message.text = 'private-test-question'
    u.effective_chat.type = 'private'
    u.effective_user.id = 42
    await bot.handle_message(u,None)
    bot.response_generator.generate.side_effect = ValueError('demo')
    await bot.handle_message(u,None)
    bot.context_retriever.retrieve.side_effect = TimeoutError()
    await bot.handle_message(u,None)
    with metrics.database() as db:
        assert db.execute('select status,error_type from interactions order by rowid').fetchall()==[
          ('sent',''), ('error','ValueError'), ('error','TimeoutError')]
    await bot.stats_command(u,None)
    assert 'Сбоев: 2' in u.message.reply_text.await_args.args[0]
    await bot.export_command(u,None)
    data = u.message.reply_document.await_args.kwargs['document'].getvalue()
    assert len(data.splitlines())==4 and b'private-test-question' not in data
    for uid,kind in [(43,'private'),(42,'group')]:
        u.effective_user.id, u.effective_chat.type = uid,kind
        await bot.export_command(u,None)
        await bot.stats_command(u,None)
        assert 'владельцу' in u.message.reply_text.await_args.args[0]
    u.message.reply_document.assert_awaited_once()
    print(metrics.summary(), 'OK')

if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,
        METRICS_DB=os.path.join(tmp,'demo.sqlite3'),ADMIN_TELEGRAM_ID='42'):
        asyncio.run(check())
