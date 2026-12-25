"""Offline tests. No network or credentials required."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import main

class State(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"store.sqlite"
        self.store=main.Store(self.path)
        self.market=main.Market(self.store,"fake-test")
    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()
    def test_records_persist(self):
        self.store.holding("abc",.5,10)
        self.store.watch("xyz",True)
        self.store.record("dividend","2026-12-24","cash distribution",1)
        self.store.alert("xyz","above",20)
        self.store.set("cash",15)
        self.store.db.close()
        self.store=main.Store(self.path)
        self.assertEqual(self.store.symbols(),["ABC","XYZ"])
        self.assertEqual(self.store.query("SELECT shares FROM holdings")[0][0],.5)
        self.assertEqual(self.store.query("SELECT amount FROM records")[0][0],1)
        self.assertEqual(self.store.setting("cash"),"15")
        self.assertEqual(self.store.query("SELECT level FROM alerts")[0][0],20)
    def test_quotes_and_missing_total(self):
        now=time.time()
        self.store.holding("ABC",2,30)
        self.store.holding("XYZ",1,15)
        self.market.trades({"type":"trade","data":[{"s":"ABC","p":20,"t":now*1000}]})
        self.assertIn("Partial quoted value: $40.00",self.market.portfolio()[0])
        self.market.ingest("XYZ",20,now,"REST quote",19)
        self.assertIn("Unrealized difference: $15.00",self.market.portfolio()[0])
        self.market.ingest("ABC",1,now-100,"REST quote",10)
        self.assertEqual(self.market.quotes["ABC"]["price"],20)
        self.assertIn("+100.00%",self.market.line("ABC"))
        self.assertFalse(self.market.ingest("ABC",float("nan"),now,"stream"))
        self.assertFalse(self.market.ingest("ZZZ",10,now,"stream"))
    def test_history(self):
        now=time.time()
        self.store.watch("ABC",True)
        self.market.ingest("ABC",10,now-180,"stream")
        self.market.persist()
        self.market.ingest("ABC",12,now,"stream")
        self.market.persist()
        self.market.persist()
        self.assertEqual(len(self.store.query("SELECT * FROM samples")),2)
        self.assertIn("$10.00 → $12.00",self.market.chart("ABC"))
    def test_validation(self):
        for bad in ["", "ABC/@!", "A B", "A"*20]:
            with self.assertRaises(ValueError):main.symbol(bad)
        with self.assertRaises(ValueError):self.store.holding("ABC",-1,4)
        for i in range(main.MAX_SYMBOLS):self.store.watch("X"+str(i),True)
        with self.assertRaises(ValueError):self.store.watch("ABC",True)
        self.store.watch("X0",False)
        self.store.watch("ABC",True)
    def test_every_channel_and_registered_commands(self):
        bot=main.HQ(self.store,self.market,1)
        self.assertEqual(set(main.CHANNELS),set(bot.dashboards()))
        self.assertEqual(len(bot.tree.get_commands(guild=bot.target)),14)
        self.assertEqual(self.store.setting("updates","off"),"off")

class Permissions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=main.Store(Path(self.temp.name)/"db")
        self.bot=main.HQ(self.store,main.Market(self.store,"fake"),1)
    async def asyncTearDown(self):
        self.store.db.close();self.temp.cleanup()
    async def test_owner_only(self):
        r=AsyncMock()
        i=SimpleNamespace(guild_id=1,guild=SimpleNamespace(owner_id=10),user=SimpleNamespace(id=10),response=r)
        self.assertTrue(await self.bot.allowed(i))
        i.user.id=11
        self.assertFalse(await self.bot.allowed(i))
        r.send_message.assert_awaited_once()
        self.assertTrue(r.send_message.call_args.kwargs["ephemeral"])
        i.user.id=10;i.guild_id=99
        self.assertFalse(await self.bot.allowed(i))
    async def test_updates_default_off(self):
        self.assertFalse(await self.bot.safe_to_post())

    async def test_stream_subscribe_and_ingest(self):
        market=self.bot.market
        self.store.watch("ABC",True)
        ws=MagicMock()
        ws.closed=False
        ws.send_json=AsyncMock()
        packet=MagicMock()
        packet.type=main.aiohttp.WSMsgType.TEXT
        packet.json.return_value={"type":"trade","data":[{"s":"ABC","p":42,"t":time.time()*1000}]}
        async def receive(timeout):
            if market.quotes: raise asyncio.CancelledError()
            return packet
        ws.receive=receive
        context=MagicMock()
        context.__aenter__=AsyncMock(return_value=ws)
        context.__aexit__=AsyncMock(return_value=False)
        market.session=MagicMock()
        market.session.ws_connect.return_value=context
        with self.assertRaises(asyncio.CancelledError):
            await market.stream()
        ws.send_json.assert_awaited_once_with({"type":"subscribe","symbol":"ABC"})
        self.assertEqual(market.quotes["ABC"]["price"],42)
        self.assertFalse(market.socket_up)
    async def test_alert_single_fire_and_stale_guard(self):
        self.store.alert("ABC","above",25)
        self.store.alert("XYZ","below",30)
        self.bot.market.ingest("ABC",30,time.time(),"stream")
        self.bot.market.ingest("XYZ",10,time.time()-600,"stream")
        ch=SimpleNamespace(send=AsyncMock())
        self.bot.safe_to_post=AsyncMock(return_value=True)
        self.bot.channel=lambda name:ch
        self.bot.card=AsyncMock(return_value=True)
        await self.bot.update.coro(self.bot)
        await self.bot.update.coro(self.bot)
        self.assertEqual(ch.send.await_count,1)
        self.assertEqual([r[0] for r in self.store.query("SELECT triggered FROM alerts ORDER BY id")],[1,0])
    async def test_private_card_edit_and_reuse(self):
        m=SimpleNamespace(id=123,author=SimpleNamespace(id=2),embeds=[],edit=AsyncMock())
        async def history(limit):
            if False:yield None
        ch=SimpleNamespace(send=AsyncMock(return_value=m),fetch_message=AsyncMock(return_value=m),history=history)
        self.bot.channel=lambda name:ch
        with patch.object(main.HQ,"user",new_callable=__import__("unittest").mock.PropertyMock,return_value=SimpleNamespace(id=2)):
            self.assertTrue(await self.bot.card("watchlist","Watchlist","first"))
            self.assertTrue(await self.bot.card("watchlist","Watchlist","changed"))
            self.assertTrue(await self.bot.card("watchlist","Watchlist","changed"))
        self.assertEqual(ch.send.await_count,1)
        self.assertEqual(m.edit.await_count,1)
        self.assertEqual(self.store.message("watchlist"),123)

if __name__=="__main__":unittest.main(verbosity=2)
