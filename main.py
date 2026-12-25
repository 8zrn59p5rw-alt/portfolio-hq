"""Portfolio HQ — private, read-only market information and manual recordkeeping."""
from __future__ import annotations
import asyncio
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import logging
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import time
from zoneinfo import ZoneInfo

import aiohttp
import discord
from discord import app_commands
from discord.ext import tasks

UTC = timezone.utc
ET = ZoneInfo("America/New_York")
CHANNELS = """start-here portfolio-overview financial-goals weekly-deposits current-holdings transaction-history dividends profits-and-losses watchlist company-research market-news earnings-calendar investment-notes weekly-review milestones price-alerts stock-charts reminders""".split()
RECORDS = {"deposit":"weekly-deposits","transaction":"transaction-history",
           "dividend":"dividends","goal":"financial-goals","research":"company-research",
           "note":"investment-notes","review":"weekly-review","milestone":"milestones",
           "reminder":"reminders"}
MAX_SYMBOLS = 15
VERSION = "2.0"
MARKET_REFERENCES = {"SPY":"S&P 500 ETF proxy","QQQ":"Nasdaq-100 ETF proxy","DIA":"Dow Jones ETF proxy"}
THEMES = {
    "start-here":("🏠","COMMAND CENTER",0x4D6CFA),
    "portfolio-overview":("📊","PORTFOLIO",0x4D6CFA),
    "current-holdings":("💼","PORTFOLIO",0x4D6CFA),
    "profits-and-losses":("📈","PORTFOLIO",0x4D6CFA),
    "financial-goals":("🎯","PLANNING",0xA78BFA),
    "weekly-deposits":("💵","RECORDS",0xA78BFA),
    "transaction-history":("🗂️","RECORDS",0xA78BFA),
    "dividends":("💰","RECORDS",0xA78BFA),
    "watchlist":("🔎","MARKET DATA",0x16A6A3),
    "market-news":("📰","MARKET DATA",0x16A6A3),
    "company-research":("🔬","RESEARCH",0x16A6A3),
    "earnings-calendar":("📅","RESEARCH",0x16A6A3),
    "stock-charts":("📉","MARKET DATA",0x16A6A3),
    "price-alerts":("🔔","NOTIFICATIONS",0xE0A345),
    "investment-notes":("📝","JOURNAL",0x78859A),
    "weekly-review":("📆","JOURNAL",0x78859A),
    "milestones":("🏆","JOURNAL",0x78859A),
    "reminders":("📌","JOURNAL",0x78859A),
}
NO_MENTIONS = discord.AllowedMentions.none()
LOG = logging.getLogger("portfolio")
def symbol(s):
    s = s.strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", s):
        raise ValueError("Enter a US ticker, e.g. AAPL.")
    return s
def number(x, positive=False):
    if not math.isfinite(x) or x < 0 or x > 1e10 or (positive and x == 0):
        raise ValueError("Enter a finite positive value." if positive else "Enter a valid nonnegative value.")
    return x
def clean(s, limit=350):
    s = s.strip()
    if not s or len(s)>limit:
        raise ValueError(f"Enter 1–{limit} characters.")
    return s
def safe(s):
    return discord.utils.escape_markdown(str(s)).replace("@","＠")
def cash(v):
    return f"${v:,.2f}"
def stamp(epoch):
    return f"<t:{int(epoch)}:R>" if epoch else "unavailable"
def today():
    return datetime.now(ET).date()
def read_day(d):
    return date.fromisoformat(d).isoformat()
def clipped(lines, limit=3900):
    out=""
    for line in lines:
        if len(out)+len(line)+1>limit:
            out+="\n… More entries are available with /records or /portfolio."
            break
        out+=line+"\n"
    return out.rstrip() or "No entries yet."

def report_text(store):
    try:
        report=json.loads(store.setting("daily_market_report","{}"))
        lines=report.get("lines",[])
        day=report.get("day")
        if day and isinstance(lines,list) and lines:
            return "**Daily market report · "+read_day(day)+" (ET)**\n"+clipped(lines,900)+"\nETF reference quotes, not index levels or official closing prices. Source: Finnhub."
    except (ValueError,TypeError,AttributeError):
        pass
    return "**Daily market report**\nWaiting for the first available weekday market snapshot after 4:15 PM ET."

def dashboard_embed(name,title,body,footer):
    icon,section,color=THEMES.get(name,("📌","DASHBOARD",0x16A6A3))
    e=discord.Embed(title=f"{icon} {title}",color=color)
    e.set_author(name=f"PORTFOLIO HQ  /  {section}")
    fields=[]
    remainder=[]
    metric_titles={"Recorded cost basis","Estimated holdings value","Unrealized difference",
                   "Recorded cash","Partial quoted value","Total recorded"}
    for line in body.splitlines():
        label,sep,value=line.partition(": ")
        if sep and label in metric_titles and len(fields)<6:
            fields.append((label,value))
        else:
            remainder.append(line)
    remaining="\n".join(remainder).strip()
    if fields:
        for label,value in fields:
            e.add_field(name=label,value=value[:1024],inline=True)
        if remaining:
            # Fields have a 1,024-character limit. Split long text into bounded blocks.
            remaining=remaining[:4000]
            for k in range(0,len(remaining),1000):
                e.add_field(name="Details" if k==0 else "Continued",value=remaining[k:k+1000],inline=False)
    else:
        e.description=body[:4000] or "No entries yet."
    e.set_footer(text=footer)
    return e

class Store:
    def __init__(self,path):
        path=Path(path)
        path.parent.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(path)
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS holdings(symbol TEXT PRIMARY KEY, shares REAL, cost REAL);
        CREATE TABLE IF NOT EXISTS watch(symbol TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS records(id INTEGER PRIMARY KEY, kind TEXT, day TEXT, body TEXT, amount REAL);
        CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY, symbol TEXT, direction TEXT, level REAL, triggered INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS samples(symbol TEXT, minute INTEGER, price REAL, ts REAL, PRIMARY KEY(symbol,minute));
        CREATE TABLE IF NOT EXISTS messages(channel TEXT PRIMARY KEY, message INTEGER);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
        """)
    def query(self,sql,params=()):
        return self.db.execute(sql,params).fetchall()
    def change(self,sql,params=()):
        with self.db:
            return self.db.execute(sql,params).lastrowid
    def setting(self,key,default=""):
        r=self.query("SELECT value FROM settings WHERE key=?",(key,))
        return r[0][0] if r else default
    def set(self,key,val):
        self.change("INSERT OR REPLACE INTO settings VALUES(?,?)",(key,str(val)))
    def symbols(self):
        return sorted(r[0] for r in self.query("SELECT symbol FROM holdings UNION SELECT symbol FROM watch UNION SELECT symbol FROM alerts WHERE triggered=0"))
    def capacity(self,s):
        if s not in self.symbols() and len(self.symbols())>=MAX_SYMBOLS:
            raise ValueError(f"Limit {MAX_SYMBOLS} tracked tickers. Remove one first.")
    def holding(self,s,shares,cost):
        s=symbol(s); number(shares); number(cost)
        if shares==0:
            self.change("DELETE FROM holdings WHERE symbol=?",(s,))
        else:
            self.capacity(s)
            self.change("INSERT OR REPLACE INTO holdings VALUES(?,?,?)",(s,shares,cost))
    def watch(self,s,add):
        s=symbol(s)
        if add:
            self.capacity(s)
            self.change("INSERT OR IGNORE INTO watch VALUES(?)",(s,))
        else:
            self.change("DELETE FROM watch WHERE symbol=?",(s,))
    def alert(self,s,d,l):
        s=symbol(s); number(l,True); self.capacity(s)
        if d not in ("above","below"): raise ValueError("Choose above or below.")
        if self.query("SELECT COUNT(*) FROM alerts WHERE triggered=0")[0][0]>=30: raise ValueError("Limit 30 active alerts.")
        return self.change("INSERT INTO alerts(symbol,direction,level) VALUES(?,?,?)",(s,d,l))
    def record(self,kind,day,body,amount=None):
        if kind not in RECORDS: raise ValueError("Unknown record type.")
        day=read_day(day); body=clean(body)
        if amount is not None:
            number(abs(amount))
        return self.change("INSERT INTO records(kind,day,body,amount) VALUES(?,?,?,?)",(kind,day,body,amount))
    def sample(self,s,p,t):
        self.change("""INSERT INTO samples VALUES(?,?,?,?)
          ON CONFLICT(symbol,minute) DO UPDATE SET price=excluded.price,ts=excluded.ts WHERE excluded.ts>=samples.ts""",(s,int(t//60),p,t))
    def prune(self):
        self.change("DELETE FROM samples WHERE minute<?",(int(time.time()//60)-14*1440,))
    def message(self,n):
        rows=self.query("SELECT message FROM messages WHERE channel=?",(n,))
        return rows[0][0] if rows else None

class Market:
    def __init__(self,store,key):
        self.store=store
        self.key=key
        self.quotes={}
        self.socket_up=False
        self.state="Waiting for market connection"
        self.lock=asyncio.Lock()
        self.last_request=0
        self.blocked_until=0
        self.session=None
    async def start(self):
        self.session=aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
    async def close(self):
        if self.session: await self.session.close()
    async def get(self,path,params):
        async with self.lock:
            wait=max(self.last_request+1.2,self.blocked_until)-time.monotonic()
            if wait>0: await asyncio.sleep(wait)
            self.last_request=time.monotonic()
            try:
                async with self.session.get("https://finnhub.io/api/v1/"+path,params=params,headers={"X-Finnhub-Token":self.key}) as r:
                    if r.status==429:
                        self.blocked_until=time.monotonic()+60
                        return None
                    if r.status!=200: return None
                    return await r.json()
            except (aiohttp.ClientError,asyncio.TimeoutError,ValueError):
                return None
    def ingest(self,s,p,t,source,pc=None):
        if s not in self.store.symbols(): return False
        if not isinstance(p,(float,int)) or not isinstance(t,(float,int)) or not math.isfinite(p) or not math.isfinite(t) or p<=0 or t<=0 or t>time.time()+60: return False
        old=self.quotes.get(s,{})
        if pc and isinstance(pc,(float,int)) and math.isfinite(pc) and pc>0: old["pc"]=pc
        if t>=old.get("ts",0):
            self.quotes[s]={**old,"price":p,"ts":t,"source":source}
            # Minute history is persisted at dashboard cadence, avoiding per-tick writes.
            return True
        return False
    def trades(self,msg):
        if not isinstance(msg,dict) or msg.get("type")!="trade": return
        for x in msg.get("data") or []:
            if not isinstance(x,dict): continue
            t=x.get("t")
            if isinstance(t,(int,float)): self.ingest(x.get("s"),x.get("p"),t/1000,"stream")
    async def stream(self):
        if not self.key:
            self.state="FINNHUB_API_KEY missing — manual mode"; return
        delay=3
        while True:
            self.socket_up=False
            try:
                async with self.session.ws_connect("wss://ws.finnhub.io",params={"token":self.key},heartbeat=25,timeout=aiohttp.ClientWSTimeout(ws_close=10)) as ws:
                    self.socket_up=True; self.state="Streaming connected"; delay=3
                    subscribed=set()
                    while not ws.closed:
                        desired=set(self.store.symbols())
                        for s in desired-subscribed: await ws.send_json({"type":"subscribe","symbol":s})
                        for s in subscribed-desired: await ws.send_json({"type":"unsubscribe","symbol":s})
                        subscribed=desired
                        try: msg=await ws.receive(timeout=5)
                        except asyncio.TimeoutError: continue
                        if msg.type==aiohttp.WSMsgType.TEXT:
                            try: packet=msg.json()
                            except ValueError: continue
                            if isinstance(packet,dict) and packet.get("type")=="error":
                                self.state="Stream provider rejected request"; break
                            self.trades(packet)
                        elif msg.type in (aiohttp.WSMsgType.CLOSED,aiohttp.WSMsgType.CLOSE,aiohttp.WSMsgType.ERROR): break
            except (aiohttp.ClientError,asyncio.TimeoutError,OSError):
                self.state="Stream disconnected — retrying"
            finally:
                self.socket_up=False
            await asyncio.sleep(delay); delay=min(delay*2,120)
    async def refresh_quotes(self):
        if not self.key: return
        for s in self.store.symbols():
            data=await self.get("quote",{"symbol":s})
            if isinstance(data,dict):
                self.ingest(s,data.get("c"),data.get("t"),"REST quote",data.get("pc"))
    def persist(self):
        for s in self.store.symbols():
            q=self.quotes.get(s)
            if q: self.store.sample(s,q["price"],q["ts"])
    def line(self,s):
        q=self.quotes.get(s)
        if not q: return f"**{s}** · awaiting quote"
        p=q["price"]; pc=q.get("pc")
        change=f" • {(p/pc-1)*100:+.2f}% vs prior close" if pc else ""
        stale=" • older quote" if time.time()-q["ts"]>120 else ""
        return f"**{s}** · {cash(p)}{change} · {q['source']} {stamp(q['ts'])}{stale}"
    def chart(self,s):
        rows=self.store.query("SELECT price,ts FROM samples WHERE symbol=? ORDER BY minute DESC LIMIT 40",(s,))[::-1]
        if len(rows)<2:return f"**{s}** · collecting recorded quote history"
        values=[r[0] for r in rows]; low=min(values); high=max(values)
        spark="".join("▁▂▃▄▅▆▇█"[int((v-low)/(high-low)*7) if high>low else 3] for v in values)
        return f"**{s}** {spark}\n{cash(values[0])} → {cash(values[-1])} · {stamp(rows[0][1])} to {stamp(rows[-1][1])}"
    def portfolio(self):
        rows=self.store.query("SELECT * FROM holdings ORDER BY symbol")
        value=cost=0.; missing=0
        lines=[]
        for r in rows:
            s,shares,basis=r
            q=self.quotes.get(s)
            cost+=basis
            if q:
                v=shares*q["price"]; value+=v
                lines.append(f"**{s}** · {shares:g} shares · {cash(v)} · unrealized {cash(v-basis)} · {stamp(q['ts'])}")
            else:
                missing+=1; lines.append(f"**{s}** · {shares:g} shares · quote unavailable")
        header=f"Recorded cost basis: {cash(cost)}\n"
        if not missing:
            header+=f"Estimated holdings value: {cash(value)}\nUnrealized difference: {cash(value-cost)}"
            if rows and any(time.time()-self.quotes[r["symbol"]]["ts"]>120 for r in rows):header+="\nIncludes older quotes; check timestamps."
        else: header+=f"Partial quoted value: {cash(value)} · {missing} missing; total gain unavailable"
        return header,lines

class HQ(discord.Client):
    def __init__(self,store,market,guild_id):
        super().__init__(intents=discord.Intents(guilds=True),allowed_mentions=NO_MENTIONS)
        self.store=store; self.market=market
        self.target=discord.Object(id=guild_id)
        self.tree=app_commands.CommandTree(self)
        self.tree.interaction_check=self.allowed
        self.tree.on_error=self.on_command_error
        self.refresh_lock=asyncio.Lock()
        self.card_cache={}
        self.cache_news=[];self.cache_earnings=[];self.cache_profile=[]
        self.market_status="Provider status unavailable"
        self.stream_task=None
        self.register()
    @property
    def guild(self): return self.get_guild(self.target.id)
    async def allowed(self,i):
        if i.guild_id==self.target.id and i.guild and i.user.id==i.guild.owner_id:
            return True
        await i.response.send_message("Portfolio HQ is available to the server owner only.",ephemeral=True)
        return False
    async def on_command_error(self,i,error):
        cause=getattr(error,"original",error)
        msg=str(cause) if isinstance(cause,ValueError) else "Unable to complete command. Check bot logs and permissions."
        if not isinstance(cause,ValueError): LOG.warning("Command failed: %s",type(cause).__name__)
        await self.reply(i,msg)
    async def reply(self,i,msg):
        kwargs={"ephemeral":True,"allowed_mentions":NO_MENTIONS}
        if i.response.is_done(): await i.followup.send(msg[:1900],**kwargs)
        else: await i.response.send_message(msg[:1900],**kwargs)
    async def setup_hook(self):
        await self.market.start()
        synced=await self.tree.sync(guild=self.target)
        LOG.info("Registered %d guild commands",len(synced))
    async def on_ready(self):
        if not self.guild:
            LOG.warning("Configured guild unavailable. Check DISCORD_GUILD_ID.")
            return
        LOG.info("Ready in target server")
        if self.stream_task is None: self.stream_task=asyncio.create_task(self.market.stream())
        for loop in (self.quote_poll,self.update,self.research,self.daily_report):
            if not loop.is_running(): loop.start()
    async def close(self):
        for loop in (self.quote_poll,self.update,self.research,self.daily_report): loop.cancel()
        if self.stream_task:
            self.stream_task.cancel()
            await asyncio.gather(self.stream_task,return_exceptions=True)
        await self.market.close()
        await super().close()
    def channel(self,name):
        g=self.guild
        if not g:return None
        found=[c for c in g.text_channels if c.name==name]
        if len(found)!=1:return None
        c=found[0]
        # Require existing private channel, no other explicit grants.
        if c.overwrites_for(g.default_role).view_channel is not False:return None
        for target,over in c.overwrites.items():
            if over.view_channel is True and target.id not in (g.owner_id,self.user.id):
                return None
        if not c.permissions_for(g.me).send_messages or not c.permissions_for(g.me).embed_links:return None
        return c
    async def safe_to_post(self):
        if self.store.setting("updates","off")!="on" or not self.guild:return False
        try:
            g=await self.fetch_guild(self.target.id,with_counts=True)
            return g.approximate_member_count==2 and self.guild.member_count==2
        except discord.HTTPException:return False
    async def card(self,name,title,body,footer="Portfolio HQ • manual records and market data"):
        c=self.channel(name)
        if not c:return False
        e=dashboard_embed(name,title,body,footer)
        signature=e.to_dict()
        cached=self.card_cache.get(name)
        if cached and cached[0]==signature and time.monotonic()-cached[1]<600:return True
        try:
            mid=self.store.message(name)
            if mid:
                try:
                    m=await c.fetch_message(mid)
                    if m.author.id==self.user.id:
                        if m.embeds and m.embeds[0].to_dict()==e.to_dict():
                            self.card_cache[name]=(signature,time.monotonic());return True
                        await m.edit(embed=e,allowed_mentions=NO_MENTIONS)
                        self.card_cache[name]=(signature,time.monotonic());return True
                except discord.NotFound:pass
            # Recovery when a message was sent but the database write was interrupted.
            async for m in c.history(limit=30):
                if m.author.id==self.user.id and m.embeds and m.embeds[0].footer.text and m.embeds[0].footer.text.startswith("Portfolio HQ •"):
                    await m.edit(embed=e,allowed_mentions=NO_MENTIONS)
                    self.store.change("INSERT OR REPLACE INTO messages VALUES(?,?)",(name,m.id));self.card_cache[name]=(signature,time.monotonic());return True
            m=await c.send(embed=e,allowed_mentions=NO_MENTIONS)
            self.store.change("INSERT OR REPLACE INTO messages VALUES(?,?)",(name,m.id));self.card_cache[name]=(signature,time.monotonic());return True
        except discord.HTTPException:
            LOG.warning("Cannot update channel %s",name);return False
    def records(self,kind):
        rows=self.store.query("SELECT * FROM records WHERE kind=? ORDER BY day DESC,id DESC LIMIT 20",(kind,))
        return [f"#{r['id']} · {r['day']} · {safe(r['body'])}"+(f" · {cash(r['amount'])}" if r['amount'] is not None else "") for r in rows]
    def dashboards(self):
        header,positions=self.market.portfolio()
        cash_balance=float(self.store.setting("cash","0"))
        symbols=self.store.symbols()
        watch=[self.market.line(r[0]) for r in self.store.query("SELECT symbol FROM watch ORDER BY symbol")]
        alert_rows=self.store.query("SELECT * FROM alerts ORDER BY id DESC LIMIT 30")
        cards={
            "start-here":("Portfolio HQ | command center","**Overview**\n/portfolio · /status · /market_report\n\n**Records**\n/holding · /cash · /record · /records\n\n**Market information**\n/watch · /price · /chart · /alert\n\n**Settings**\n/updates · /help\n\nPrivate records are entered manually. Quotes may be delayed. Keep the server solo."),
            "portfolio-overview":("Portfolio snapshot",header+f"\nRecorded cash: {cash(cash_balance)}\n{self.market.state}\n{self.market_status}\n\n"+clipped([self.market.line(s) for s in symbols],2500)),
            "current-holdings":("Recorded holdings",clipped(positions)),
            "profits-and-losses":("Unrealized holdings difference",header+"\nExcludes realized gains, fees outside basis, cash flows and dividends. Missing quotes prevent a complete total."),
            "watchlist":("Watchlist",clipped(watch)),
            "price-alerts":("Quote thresholds",clipped([f"#{r['id']} · {r['symbol']} {r['direction']} {cash(r['level'])} · {'triggered' if r['triggered'] else 'waiting'}" for r in alert_rows])),
            "stock-charts":("Observed quote history",clipped([self.market.chart(s) for s in symbols])),
            "market-news":("Daily market report & company news",report_text(self.store)+"\n\n**Latest tracked company headlines**\n"+clipped(self.cache_news or ["No news loaded. Check tracked symbols or provider access."],2600)),
            "earnings-calendar":("Upcoming earnings",clipped(self.cache_earnings or ["No confirmed dates returned by provider."])),
            "company-research":("Company profiles and saved research",clipped(self.cache_profile+self.records("research"))),
        }
        for k,ch in RECORDS.items():
            if ch not in cards:
                body=clipped(self.records(k))
                if k in ("deposit","dividend"):
                    total=self.store.query("SELECT COALESCE(SUM(amount),0) FROM records WHERE kind=?",(k,))[0][0]
                    body=f"Total recorded: {cash(total)}\n\n"+body
                cards[ch]=(ch.replace("-"," ").title(),body)
        return cards
    @tasks.loop(minutes=3)
    async def quote_poll(self):
        try: await self.market.refresh_quotes()
        except Exception as e:LOG.warning("Quote poll %s",type(e).__name__)
    @tasks.loop(minutes=20)
    async def research(self):
        if not self.market.key:return
        try:
            syms=self.store.symbols()
            start=today(); end=start+timedelta(days=14)
            status=await self.market.get("stock/market-status",{"exchange":"US"})
            if isinstance(status,dict) and isinstance(status.get("isOpen"),bool):
                self.market_status="US market "+("open" if status["isOpen"] else "closed")+f" · checked {stamp(time.time())}"
            news=[];earn=[];profiles=[]
            for s in syms:
                data=await self.market.get("company-news",{"symbol":s,"from":str(start-timedelta(days=3)),"to":str(start)})
                if isinstance(data,list):
                    for item in data[:2]:
                        if not isinstance(item,dict):continue
                        url=item.get("url","")
                        if not isinstance(url,str) or not re.match(r"https://[^\s<>]+$",url):continue
                        news.append(f"**{s}** · {safe(str(item.get('headline','Headline'))[:180])}\n<{url[:500]}>")
                profile=await self.market.get("stock/profile2",{"symbol":s})
                if isinstance(profile,dict) and profile.get("name"):
                    profiles.append(f"**{s}** · {safe(profile['name'])} · {safe(profile.get('finnhubIndustry','Unknown sector'))}")
                calendar=await self.market.get("calendar/earnings",{"symbol":s,"from":str(start),"to":str(end)})
                if isinstance(calendar,dict):
                    for ev in (calendar.get("earningsCalendar") or [])[:2]:
                        if isinstance(ev,dict):earn.append(f"**{s}** · {safe(ev.get('date','date unavailable'))} · {safe(ev.get('hour','time unconfirmed'))} (provider estimate)")
            self.cache_news=news; self.cache_profile=profiles; self.cache_earnings=earn
        except Exception as e:LOG.warning("Research refresh %s",type(e).__name__)
    async def collect_daily_report(self,now):
        # Use Eastern market dates, including daylight saving. Do not reuse
        # the prior session's timestamp to create a report for a holiday.
        now=now.astimezone(ET)
        if not self.market.key or now.weekday()>=5 or (now.hour,now.minute)<(16,15):return False
        try:
            old=json.loads(self.store.setting("daily_market_report","{}"))
        except ValueError:
            old={}
        day=now.date().isoformat()
        if isinstance(old,dict) and old.get("day")==day:return False
        lines=[];covered=0
        for ticker,label in MARKET_REFERENCES.items():
            q=await self.market.get("quote",{"symbol":ticker})
            if not isinstance(q,dict):
                lines.append(f"**{ticker}** · {label} · unavailable");continue
            p,pc,t=q.get("c"),q.get("pc"),q.get("t")
            if not all(isinstance(x,(int,float)) and math.isfinite(x) and x>0 for x in (p,pc,t)):
                lines.append(f"**{ticker}** · {label} · incomplete quote");continue
            if t>now.timestamp()+60:
                lines.append(f"**{ticker}** · {label} · invalid quote timestamp");continue
            at=datetime.fromtimestamp(t,ET)
            if at.date()!=now.date() or (at.hour,at.minute)<(9,30):
                lines.append(f"**{ticker}** · {label} · no same-session quote");continue
            pct=(p/pc-1)*100
            if not math.isfinite(pct):
                lines.append(f"**{ticker}** · {label} · incomplete quote");continue
            covered+=1
            mark="🟢" if pct>0 else "🔴" if pct<0 else "⚪"
            lines.append(f"{mark} **{ticker}** · {label}\n{cash(p)} · {pct:+.2f}% vs prior close · {at:%I:%M %p} ET")
        if not covered:return False
        if covered<len(MARKET_REFERENCES):lines.append("Partial report: some provider quotes were unavailable.")
        self.store.set("daily_market_report",json.dumps({"day":day,"lines":lines,"covered":covered}))
        return True
    @tasks.loop(minutes=5)
    async def daily_report(self):
        try:await self.collect_daily_report(datetime.now(ET))
        except Exception as e:LOG.warning("Daily market report %s",type(e).__name__)
    @tasks.loop(seconds=30)
    async def update(self):
        try:
            self.market.persist()
            self.store.prune()
            if not await self.safe_to_post():return
            async with self.refresh_lock:
                # Threshold alerts are informational and only trigger on recent quotes.
                c=self.channel("price-alerts")
                if c:
                    for r in self.store.query("SELECT * FROM alerts WHERE triggered=0"):
                        q=self.market.quotes.get(r["symbol"])
                        if not q or time.time()-q["ts"]>120:continue
                        match=q["price"]>=r["level"] if r["direction"]=="above" else q["price"]<=r["level"]
                        if match:
                            try:
                                await c.send(f"Quote alert #{r['id']} · **{r['symbol']}** {cash(q['price'])} · {r['direction']} {cash(r['level'])} · {stamp(q['ts'])}",allowed_mentions=NO_MENTIONS)
                            except discord.HTTPException:continue
                            self.store.change("UPDATE alerts SET triggered=1 WHERE id=?",(r["id"],))
                cards=self.dashboards()
                for n,(title,body) in cards.items():
                    # Stable content means unchanged cards are not edited.
                    await self.card(n,title,body)
        except Exception as e:LOG.warning("Dashboard refresh %s",type(e).__name__)
    def register(self):
        cmd=lambda name,description:self.tree.command(name=name,description=description,guild=self.target)
        @cmd("help","List Portfolio HQ commands")
        async def help_(i:discord.Interaction):
            await self.reply(i,"**Portfolio HQ**\n/holding — set recorded shares and total cost (0 shares removes)\n/cash — set recorded cash\n/portfolio — estimated value and difference\n/watch — add/remove ticker\n/price — last quote and time\n/chart — recorded quote history\n/alert — one-time quote threshold\n/alert_remove — cancel threshold\n/record — add manual entry\n/records — view entries\n/record_remove — delete entry by ID\n/updates — enable or pause channel dashboards\n/status — feed and storage status\n/market_report — latest daily market snapshot. All replies are private.")
        @cmd("holding","Set your recorded shares and total cost basis manually")
        async def holding(i:discord.Interaction,ticker:str,shares:float,total_cost:float):
            self.store.holding(ticker,shares,total_cost);await self.reply(i,"Holding record updated.")
        @cmd("cash","Set the recorded cash balance")
        async def cash_(i:discord.Interaction,balance:float):
            self.store.set("cash",number(balance));await self.reply(i,"Cash record updated.")
        @cmd("portfolio","View estimated value of manually recorded holdings")
        async def portfolio(i:discord.Interaction):
            h,lines=self.market.portfolio();await self.reply(i,h+"\n"+clipped(lines,1400))
        @cmd("watch","Add or remove a stock from the informational watchlist")
        async def watch(i:discord.Interaction,ticker:str,add:bool=True):
            self.store.watch(ticker,add);await self.reply(i,"Watchlist updated.")
        @cmd("price","Show the latest observed stock quote")
        async def price(i:discord.Interaction,ticker:str):
            s=symbol(ticker)
            if s not in self.store.symbols():return await self.reply(i,"Add the symbol to the watchlist first.")
            await self.reply(i,self.market.line(s))
        @cmd("chart","Show the bot's recorded quote history")
        async def chart(i:discord.Interaction,ticker:str):
            await self.reply(i,self.market.chart(symbol(ticker)))
        @cmd("alert","Record a one-time informational quote threshold")
        @app_commands.choices(direction=[app_commands.Choice(name=x,value=x) for x in ("above","below")])
        async def alert(i:discord.Interaction,ticker:str,direction:str,level:float):
            aid=self.store.alert(ticker,direction,level);await self.reply(i,f"Threshold #{aid} saved. Requires updates enabled and a recent quote. No order will be placed.")
        @cmd("alert_remove","Remove a saved quote threshold")
        async def alert_remove(i:discord.Interaction,id:int):
            self.store.change("DELETE FROM alerts WHERE id=?",(id,));await self.reply(i,"Threshold removed if present.")
        @cmd("record","Add a dated manual journal or financial record")
        @app_commands.choices(kind=[app_commands.Choice(name=x,value=x) for x in RECORDS])
        async def record(i:discord.Interaction,kind:str,body:str,day:str="",amount:float|None=None):
            rid=self.store.record(kind,day or str(today()),body,amount);await self.reply(i,f"Record #{rid} saved.")
        @cmd("records","View recent entries for a record category")
        @app_commands.choices(kind=[app_commands.Choice(name=x,value=x) for x in RECORDS])
        async def records(i:discord.Interaction,kind:str):
            await self.reply(i,clipped(self.records(kind),1800))
        @cmd("record_remove","Remove one manual record by ID")
        async def record_remove(i:discord.Interaction,id:int):
            self.store.change("DELETE FROM records WHERE id=?",(id,));await self.reply(i,"Record removed if present.")
        @cmd("updates","Enable or pause private automatic dashboard updates")
        async def updates(i:discord.Interaction,enabled:bool):
            if enabled:
                await i.response.defer(ephemeral=True)
                g=await self.fetch_guild(self.target.id,with_counts=True)
                if g.approximate_member_count!=2 or self.guild.member_count!=2:
                    return await self.reply(i,"Keep only yourself and this bot in the server.")
                missing=[n for n in CHANNELS if not self.channel(n)]
                if missing:return await self.reply(i,"Fix private channel permissions (including Embed Links) or names: "+", ".join(missing))
            self.store.set("updates","on" if enabled else "off")
            await self.reply(i,"Updates enabled. Cards refresh within 30 seconds." if enabled else "Updates paused. Existing cards remain in Discord.")
        @cmd("market_report","Read the latest daily market snapshot")
        async def market_report(i:discord.Interaction):
            await self.reply(i,report_text(self.store))
        @cmd("status","Show connection and dashboard status")
        async def status(i:discord.Interaction):
            await self.reply(i,f"Portfolio HQ v{VERSION}\n{self.market.state}\nSocket connected: {self.market.socket_up}\nTracked symbols: {len(self.store.symbols())}/{MAX_SYMBOLS}\nUpdates: {self.store.setting('updates','off')}\n{self.market_status}\nQuotes may be delayed or unavailable.")

def main():
    token=os.environ.get("DISCORD_BOT_TOKEN","").strip()
    gid=os.environ.get("DISCORD_GUILD_ID","").strip()
    directory=os.environ.get("DATA_DIR","./data")
    if not token or not gid.isdigit():raise SystemExit("Set DISCORD_BOT_TOKEN and DISCORD_GUILD_ID in private variables.")
    # In Railway, refuse ephemeral storage by requiring the volume's mount path.
    if os.environ.get("RAILWAY_ENVIRONMENT_ID"):
        mount=os.environ.get("RAILWAY_VOLUME_MOUNT_PATH")
        if not mount or Path(directory).resolve()!=Path(mount).resolve() or not Path(mount).is_mount():
            raise SystemExit("Attach Railway volume at /data and set DATA_DIR=/data before starting.")
    logging.basicConfig(level=logging.INFO,format="%(levelname)s %(name)s: %(message)s")
    store=Store(Path(directory)/"portfolio.sqlite3")
    market=Market(store,os.environ.get("FINNHUB_API_KEY","").strip())
    HQ(store,market,int(gid)).run(token,log_handler=None)
if __name__=="__main__":main()
