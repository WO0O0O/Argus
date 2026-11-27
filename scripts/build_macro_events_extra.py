#!/usr/bin/env python3
"""Build (1) cause columns on context/btc_big_moves_2025.csv and (2) context/macro_events_extra_2025.csv.
Run AFTER scripts/find_btc_move_days.py. stdlib only. Curated rows below were researched from public pages
(treated as untrusted data); verified=Y only when the cited page itself gives date AND time of the trigger.
explained codes: Y=source ties move to a discrete trigger; D=diffuse/multi-factor attribution only;
C=coincident with a sourced scheduled release (no source attributes the move); N=unexplained.
"""
import csv, os, datetime as dt
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CTX = os.path.join(ROOT, "context")
SRC = os.path.join(ROOT, "data/raw/coinbase_btcusd_1m.csv")
BASE = os.path.join(CTX, "btc_big_moves_2025.csv")
EXTRA = os.path.join(CTX, "macro_events_extra_2025.csv")
UTC = dt.timezone.utc

# ---- curated causes for top moves: key (kind,start_utc) -> (cause,region,category,trigger_time_utc,source_url,verified,explained,note)
BLS_PPI_AUG = "https://www.bls.gov/news.release/archives/ppi_08142025.htm"
BLS_PPI_SEP = "https://www.bls.gov/news.release/archives/ppi_09102025.htm"
DEC_CEASE = "https://decrypt.co/326577/bitcoin-ethereum-xrp-spike-trump-says-iran-israel-ceasefire"
FORT = "https://fortune.com/crypto/2025/06/22/bitcoin-ethereum-iran-donald-trump-strikes-nuclear-sites"
WHALE = "https://decrypt-dispatch.beehiiv.com/p/a-whale-of-a-bitcoin-sale"
POWELL = "https://decrypt.co/336440/ethereum-bitcoin-jump-powell-hints-interest-rate-cut"
NPR_UDEID = "https://www.michiganpublic.org/politics-government/2025-06-23/iran-attacks-a-u-s-base-in-qatar"
ATH_JUL = "https://www.fxleaders.com/news/2025/07/10/bitcoin-hits-new-all-time-high-nears-114000/"
FXS_JUN13 = "https://www.fxstreet.com/cryptocurrencies/news/bitcoin-crashes-amid-middle-east-tensions-202506131212"
BLOCK_SEP25 = "https://www.theblock.co/post/372510/bitcoin-slips-below-109k-as-etf-outflows-mount-ahead-of-us-inflation-data"
BLOCK_SEP22 = "https://www.theblock.co/post/371560/crypto-liquidations-surpass-1-billion"
FX_AUG13 = "https://www.fxstreet.com/cryptocurrencies/news/breaking-bitcoin-hits-new-all-time-high-blows-past-123-200-as-soft-cpi-fuels-demand-202508132337"
FORKLOG_AUG25 = "https://forklog.com/en/news/bitcoin-slips-below-111300-as-whale-activity-surges"
VIET = "https://coinspectator.com/coindesk/2025/07/02/bitcoin-rebounds-toward-110k-presaging-what-could-be-a-volatile-july-2/"
CT_JUN17 = "https://cointelegraph.com/news/bitcoin-dips-reports-trump-summon-national-security-council"
FED_SEP17 = "https://www.federalreserve.gov/newsevents/pressreleases/monetary20250917a.htm"
KITCO = "https://www.kitco.com/news/off-the-wire/2025-06-21/trump-says-us-forces-bombed-iran-nuclear-sites-says-fordow-gone"
ROUNDTBL = "https://roundtable.io/tech/bitcoin-breaches-116k-in-fresh-all-time-high-as-markets-roar"
NF = ""  # no source

def C(cause, region, cat, t, url, ver, exp, note=""):
    return (cause, region, cat, t, url, ver, exp, note)

CAUSES = {
 ("daily","2025-06-23 00:00"): C("Trump announces Israel-Iran ceasefire on Truth Social after muted Iranian missile strike on US base at Al Udeid (Qatar); BTC rebounded from sub-100k low","Middle East","geopolitics_mideast","",DEC_CEASE,"N","Y","Trigger clock time not on cited page ('early Monday evening' US)."),
 ("daily","2025-07-10 00:00"): C("New all-time high (~113.8k then 116k); sources cite ETF inflows, institutional demand, short liquidations","Crypto","crypto_market","",ATH_JUL,"N","D","Diffuse attribution; no discrete trigger."),
 ("daily","2025-08-14 00:00"): C("Hot July PPI (+0.9% m/m, 3.3% y/y) released 08:30 ET; same day Bessent said US will not buy BTC for reserve","US","inflation","12:30",BLS_PPI_AUG,"Y","Y","BLS page prints 8:30 a.m. ET Thursday 14 Aug 2025. Attribution to PPI from The Block (theblock.co/post/366985)."),
 ("daily","2025-08-22 00:00"): C("Powell Jackson Hole speech signalled possible Sept cut ('may warrant adjusting our policy stance')","US","trump_fed","14:00",POWELL,"N","Y","Speech 10:00 ET not stated on federalreserve.gov page."),
 ("daily","2025-09-25 00:00"): C("Risk-off: BTC spot ETF outflows ~$258M, ~$1B long liquidations, caution before core PCE","Crypto","crypto_market","",BLOCK_SEP25,"N","D","Diffuse; no discrete trigger."),
 ("daily","2025-08-29 00:00"): C("unexplained","","","","","N","N","Sources only cite risk-off and >$530M liquidations. Coincident but unattributed: core PCE 12:30 UTC; Federal Circuit IEEPA ruling 29 Aug (time not found)."),
 ("daily","2025-07-02 00:00"): C("US-Vietnam trade deal announced (20% tariff, 40% transshipment) plus Senate passage of budget bill","US","trade_tariffs","",VIET,"N","Y","CoinDesk syndication; clock time not given."),
 ("daily","2025-08-19 00:00"): C("unexplained","","","","","N","N","Only 'profit-taking' and ~$576M liquidations cited; no trigger."),
 ("daily","2025-08-25 00:00"): C("Continued large-holder (whale) selling after 24 Aug 24,000 BTC sale; BTC below 111.3k","Crypto","crypto_market","",FORKLOG_AUG25,"N","D","Forklog says sales were spread over days. Trump announced Cook firing late 25 Aug US time (after this UTC day's main drop); not attributed."),
 ("daily","2025-06-12 00:00"): C("unexplained","","","","","N","N","Israeli strikes on Iran began in the early hours of 13 Jun (see 13 Jun 00:00 hour); no source found for this day's drop."),
 ("daily","2025-08-13 00:00"): C("Soft July CPI (2.7% vs 2.8% expected, released 12 Aug) and Bessent call for 50bp cut pushed BTC to new ATH ~123.2k+","US","inflation","",FX_AUG13,"N","Y","Sources disagree whether Bessent spoke Tue 12 or Wed 13 Aug."),
 ("daily","2025-08-10 00:00"): C("unexplained","","","","","N","N","Weekend; no source found."),
 ("daily","2025-07-22 00:00"): C("unexplained","","","","","N","N","No source found (Japan-US deal announced late 22 Jul US time, not attributed by any source)."),
 ("daily","2025-09-22 00:00"): C("Long-liquidation cascade (~$1.7B/24h, 404k traders) as BTC slid; no exogenous news cited","Crypto","crypto_market","",BLOCK_SEP22,"N","D","The Block published 07:36 UTC."),
 ("daily","2025-09-10 00:00"): C("Soft August PPI (-0.1% m/m) released 08:30 ET lifted rate-cut odds","US","inflation","12:30",BLS_PPI_SEP,"Y","Y","BLS page prints 8:30 a.m. ET Wed 10 Sep 2025. Attribution: Cointelegraph/Benzinga (BTC ~114k)."),
 ("hourly","2025-08-24 19:00"): C("Whale sold ~24,000 BTC (~$2.7B) in apparent single order; BTC -3.74% in <10 min; $623M leveraged positions wiped","Crypto","crypto_market","",WHALE,"N","Y","Page: 'Sunday afternoon' (no clock time/zone); largest 1-min candle in data is 19:37 UTC. Forklog says sales spanned several days."),
 ("hourly","2025-08-22 14:00"): C("Powell Jackson Hole speech hints at Sept cut","US","trump_fed","14:00",POWELL,"N","Y","Fed page gives date not time."),
 ("hourly","2025-07-10 21:00"): C("Fresh all-time high run through 116k","Crypto","crypto_market","",ROUNDTBL,"N","D","No discrete trigger."),
 ("hourly","2025-08-14 12:00"): C("Hot July PPI released 12:30 UTC","US","inflation","12:30",BLS_PPI_AUG,"Y","Y","Largest 1-min candle 12:34 UTC."),
 ("hourly","2025-06-22 13:00"): C("Weekend reaction to US strikes on Fordow/Natanz/Isfahan; BTC broke below $100k","Middle East","geopolitics_mideast","",FORT,"N","Y","Fortune published 12:08 ET (16:08 UTC) already citing sub-100k."),
 ("hourly","2025-07-09 19:00"): C("unexplained","","","","","N","N",""),
 ("hourly","2025-06-13 00:00"): C("Israel launches strikes on Iran (Operation Rising Lion); BTC dropped to ~103.2k","Middle East","geopolitics_mideast","",FXS_JUN13,"N","Y","FXStreet published 12:12 GMT 13 Jun; strike clock time not on page. Largest 1-min candle 00:02 UTC."),
 ("hourly","2025-07-15 14:00"): C("unexplained","","","","","N","N","US CPI was 12:30 UTC (1.5h earlier); not attributed."),
 ("hourly","2025-09-05 14:00"): C("unexplained","","","","","N","N","August NFP (+22k) was 12:30 UTC (1.5h earlier); not attributed."),
 ("hourly","2025-09-02 13:00"): C("unexplained","","","","","N","N",""),
 ("hourly","2025-06-23 22:00"): C("Trump announces Israel-Iran ceasefire on Truth Social","Middle East","geopolitics_mideast","",DEC_CEASE,"N","Y","Page says 'early Monday evening'; largest 1-min candle 22:05 UTC."),
 ("hourly","2025-06-23 17:00"): C("Coincident with Iranian missile attack on Al Udeid and Trump's 'weak response' posts (attack 'earlier Monday' per NPR page published 17:17 UTC)","Middle East","geopolitics_mideast","",NPR_UDEID,"N","C","No clock times on page."),
 ("hourly","2025-07-22 14:00"): C("unexplained","","","","","N","N","Single 1-min candle 14:50 UTC of 1.88% range; no source."),
 ("hourly","2025-06-22 14:00"): C("Weekend reaction to US strikes on Iran; BTC sub-100k","Middle East","geopolitics_mideast","",FORT,"N","Y",""),
 ("hourly","2025-09-25 17:00"): C("unexplained","","","","","N","N","See 25 Sep daily row (ETF outflows/liquidations)."),
 ("hourly","2025-06-20 14:00"): C("unexplained","","","","","N","N",""),
 ("hourly","2025-06-22 22:00"): C("unexplained","","","","","N","N","Sunday 18:00 ET; no source."),
 ("hourly","2025-06-23 16:00"): C("Coincident with Iranian missile attack on Al Udeid (Qatar)","Middle East","geopolitics_mideast","",NPR_UDEID,"N","C","NPR page published 17:17 UTC says attack was 'earlier Monday'; no clock time."),
 ("hourly","2025-09-22 06:00"): C("Long-liquidation cascade (~$1.09B in last 4h per The Block)","Crypto","crypto_market","",BLOCK_SEP22,"N","D","Largest 1-min candle 06:02 UTC."),
 ("hourly","2025-08-29 13:00"): C("Coincident with July core PCE release (12:30 UTC)","US","inflation","12:30","","N","C","BEA page not fetched; no source attributes the move."),
 ("hourly","2025-07-18 14:00"): C("unexplained","","","","","N","N",""),
 ("hourly","2025-06-21 21:00"): C("unexplained","","","","","N","N","Hours before Trump announced US strikes (~23:50 UTC per one blog); no source for this hour."),
 ("hourly","2025-06-23 13:00"): C("unexplained","","","","","N","N",""),
 ("hourly","2025-08-01 14:00"): C("unexplained","","","","","N","N","July NFP (+73k, -258k revisions) was 12:30 UTC per BLS page; 1.5h earlier."),
 ("hourly","2025-08-01 13:00"): C("Coincident with weak July NFP (+73k; May/June revised -258k) released 12:30 UTC; 30 min before this hour","US","labour","12:30","https://www.bls.gov/news.release/archives/empsit_08012025.htm","N","C","BLS page gives release time; no source attributes this hour's move (also tariff deadline day)."),
 ("hourly","2025-08-13 13:00"): C("BTC pushing to new ATH ~123k after soft CPI (12 Aug) and Bessent 50bp comments","US","inflation","",FX_AUG13,"N","D",""),
 ("hourly","2025-08-11 02:00"): C("unexplained","","","","","N","N",""),
 ("hourly","2025-08-25 19:00"): C("Continued whale selling; BTC below 111.3k","Crypto","crypto_market","",FORKLOG_AUG25,"N","D",""),
 ("hourly","2025-07-22 01:00"): C("unexplained","","","","","N","N",""),
 ("hourly","2025-06-22 20:00"): C("unexplained","","","","","N","N",""),
 ("hourly","2025-08-05 14:00"): C("unexplained","","","","","N","N",""),
 ("hourly","2025-08-01 00:00"): C("unexplained","","","","","N","N",""),
 ("hourly","2025-08-25 20:00"): C("unexplained","","","","","N","N","Rebound hour after 19:00 drop."),
 ("hourly","2025-06-22 00:00"): C("Trump announces US strikes on Fordow, Natanz, Isfahan (Truth Social, Saturday evening ET)","Middle East","geopolitics_mideast","",KITCO,"N","Y","Announcement ~23:50 UTC 21 Jun per one blog only; Reuters/Kitco page gives no clock time. Largest 1-min candle 00:03 UTC."),
 ("hourly","2025-07-14 03:00"): C("unexplained","","","","","N","N","Price crossed 120,000 at ~03:42 UTC; no trigger sourced."),
 ("hourly","2025-08-19 14:00"): C("unexplained","","","","","N","N",""),
 ("hourly","2025-09-17 18:00"): C("FOMC cuts 25bp to 4.00-4.25% at 2:00 pm EDT (Miran dissents for 50bp)","US","central_bank","18:00",FED_SEP17,"N","C","Fed page gives release time; no source attributes this hour's move."),
 ("hourly","2025-06-16 22:00"): C("Trump leaves G7 early, posts 'Everyone should immediately evacuate Tehran!'","Middle East","geopolitics_mideast","",CT_JUN17,"N","Y","Cointelegraph (17 Jun) says 'Monday night', no clock time."),
 ("hourly","2025-07-01 14:00"): C("unexplained","","","","","N","N",""),
 ("hourly","2025-06-20 17:00"): C("unexplained","","","","","N","N",""),
}

# ---- curated extra events: date,time,region,event,category,impact,actual,url,verified
E = []
def ev(d,t,r,e,c,i,a,u,v="N"): E.append((d,t,r,e,c,i,a,u,v))
ev("2025-06-13","","Middle East","Israel launches Operation Rising Lion strikes on Iran nuclear/missile sites and leadership (early hours local; clock time not on cited page)","geopolitics_mideast","high","BTC ~103.2k; oil spiked up to 9% intraday, settled +5.6% (FXStreet 12:12 GMT)",FXS_JUN13)
ev("2025-06-13","","Middle East","Brent/WTI jump up to 9% intraday on Israel-Iran strikes, close +5.6%","energy_oil","high","spike up to 9%, settled +5.6% (per FXStreet; no time)",FXS_JUN13)
ev("2025-06-16","","Middle East","Trump leaves G7 early, posts 'Everyone should immediately evacuate Tehran!'; NSC readiness reported","geopolitics_mideast","high","BTC 108.8k to 106.4k over a few hours; ~$400M liquidations (Cointelegraph, 17 Jun)",CT_JUN17)
ev("2025-06-21","","Middle East","US strikes Fordow, Natanz, Isfahan; Trump announces on Truth Social (Saturday evening ET; one blog says 7:50 pm ET, unconfirmed) and addresses nation at 10 pm ET (AP/KUER)","geopolitics_mideast","high","BTC fell below $100k Sunday (~99.3k per Fortune)",KITCO)
ev("2025-06-23","","Middle East","Iran fires missiles at US Al Udeid base in Qatar, 'earlier Monday'; Trump says warned in advance, no casualties","geopolitics_mideast","high","Pentagon: no casualties",NPR_UDEID)
ev("2025-06-23","","Middle East","Trump announces Complete and Total Israel-Iran ceasefire on Truth Social ('early Monday evening' US); phased start, war ended at 24th hour","geopolitics_mideast","high","BTC +~5% on day to ~105.5k (Decrypt)",DEC_CEASE)
ev("2025-06-24","","Middle East","Oil falls to lowest since 11 Jun as Israel-Iran ceasefire appears to hold","energy_oil","high","Brent -3.8% to ~68.79 early Asia (Reuters-based)","https://gulfnews.com/business/energy/oil-prices-tumble-down-as-iran-israel-ceasefire-appears-to-be-holding-1.500175619")
ev("2025-07-01","","US","Senate passes One Big Beautiful Bill Act 50-50 with VP Vance tiebreak (cited page undated; date from memory)","us_fiscal","high","BTC topped 109k after (The Defiant)","https://thedefiant.io/news/markets/bitcoin-tops-usd109-000-after-senate-passes-trump-s-big-beautiful-bill")
ev("2025-07-02","","Vietnam/US","Trump announces US-Vietnam trade deal: 20% tariff, 40% on transshipped goods","trade_tariffs","med","BTC ~109.5k, +3.5% 24h (CoinDesk)",VIET)
ev("2025-07-05","","Global","OPEC+ eight countries agree 548 kb/d production adjustment for August (meeting 5 Jul; no time on page)","energy_oil","med","548 kb/d; next meeting 3 Aug","https://www.opec.org/pr-detail/569-5-july-2025.html")
ev("2025-07-06","","Red Sea","Houthis attack and sink bulk carrier Magic Seas (~51nm SW of Hodeidah); first attacks in ~9 months","geopolitics_mideast","med","crew rescued (counts vary)","https://www.navalnews.com/?p=75247")
ev("2025-07-07","","Red Sea","Houthis attack Eternity C (sank morning 9 Jul per UKMTO); crew missing/killed (counts vary)","geopolitics_mideast","med","casualty figures preliminary","https://www.navalnews.com/?p=75247")
ev("2025-07-10","","Crypto","BTC new all-time high ~113.8k then 116k; sources cite ETF inflows, institutional demand, short liquidations","crypto_market","high","ATH 113,784.6 (one source)",ATH_JUL)
ev("2025-07-14","","Russia/Ukraine","Trump gives Russia 50 days to agree ceasefire or face ~100% secondary tariffs (Oval Office with NATO's Rutte)","geopolitics_russia_ukraine","high","","https://kyivindependent.com/trump-meets-rutte-makes-russia-announcement/")
ev("2025-07-14","","US","House 'Crypto Week' begins (GENIUS, CLARITY, anti-CBDC bills); BTC passes 120k same day","crypto_regulation","high","BTC >120k first time 14 Jul","https://www.euronews.com/business/2025/07/11/bitcoin-reaches-new-record-high-ahead-of-us-houses-crypto-week")
ev("2025-07-16","","US","Reports Trump may fire Powell (draft letter shown to GOP lawmakers 15 Jul per NYT; Bloomberg 16 Jul); Trump then says 'not planning'","trump_fed","high","BTC rose to ~119.5k, not a dip (Decrypt)","https://decrypt.co/330418/bitcoin-wavers-trump-says-not-planning-fire-fed-chair")
ev("2025-07-16","","Crypto","BigONE exchange hack ~$27-28M","security_hack","low","","https://www.theblock.co/post/365182/july-crypto-hacks-peckshield")
ev("2025-07-19","","Crypto","CoinDCX (India) hack ~$44M","security_hack","low","","https://www.theblock.co/post/365182/july-crypto-hacks-peckshield")
ev("2025-07-23","","Japan/US","Trump announces US-Japan trade deal: 15% tariff incl. autos, $550B Japan investment fund (US evening 22 Jul / Asia 23 Jul; sources differ)","trade_tariffs","med","Nikkei +3.75% (reported)","https://www.fxstreet.com/analysis/president-trump-announced-japan-trade-deal-with-15-tariff-on-us-imports-including-key-auto-sector-202507230652")
ev("2025-07-24","","US","Trump tours Fed HQ renovation with Powell; public dispute over cost ($3.1B vs $2.5B)","trump_fed","med","","https://www.adn.com/nation-world/2025/07/24/trump-and-powell-bicker-over-fed-building-renovations-as-president-ratchets-up-pressure-campaign/")
ev("2025-07-24","","Crypto","WOO X hack ~$12-14M (employee phishing)","security_hack","low","","https://www.theblock.co/post/365182/july-crypto-hacks-peckshield")
ev("2025-07-25","","Crypto","Galaxy Digital moves ~30,000 BTC from dormant 80,201 BTC whale to exchanges (Friday); on-chain analysts see sales","crypto_market","med","","https://www.theblock.co/news/markets/2025-07-25-whale-sells-billions-bitcoin-galaxy-364271")
ev("2025-07-28","","Russia/Ukraine","Trump shortens Russia deadline from 50 days to 10-12 days (Scotland); date 28 or 29 Jul per sources","geopolitics_russia_ukraine","med","","https://en.orda.kz/stephen-witkoff-visits-moscow-in-push-for-ukraine-ceasefire-as-trumps-deadline-approaches-7701")
ev("2025-08-03","","Global","OPEC+ eight countries agree 547 kb/d adjustment for September (virtual; no time on page); completes 2.2m bpd unwind","energy_oil","med","547 kb/d; next meeting 7 Sep","https://www.opec.org/pr-detail/572-03-august-2025.html")
ev("2025-08-06","","India/Russia","Executive order adds 25% tariff on India over Russian oil purchases (effective 27 Aug), lifting combined to 50%","trade_tariffs","high","","https://www.presidency.ucsb.edu/documents/white-house-fact-sheet-president-donald-j-trump-addresses-threats-the-united-states-the")
ev("2025-08-06","","Russia/Ukraine","Witkoff meets Putin in Moscow (~3h) ahead of Trump deadline; Trump: 'great progress'","geopolitics_russia_ukraine","med","","https://novayagazeta.eu/en/articles/2025/08/06/trump-envoy-witkoff-arrives-in-moscow-for-talks-as-ukraine-ceasefire-deadline-looms-en-news")
ev("2025-08-08","","Middle East","Israeli security cabinet approves plan to take control of Gaza City (early hours Friday)","geopolitics_mideast","med","","https://www.cbc.ca/lite/story/1.7603048")
ev("2025-08-11","","China/US","Executive order extends 10% China reciprocal-tariff truce to 10 Nov (EO 14334); previous suspension expired 12 Aug","trade_tariffs","high","","https://www.whitehouse.gov/presidential-actions/2025/08/further-modifying-reciprocal-tariff-rates-to-reflect-ongoing-discussions-with-the-peoples-republic-of-china")
ev("2025-08-12","","US","Bessent urges 50bp Fed cut on Fox Business (sources differ: Tue 12 or Wed 13 Aug); soft July CPI same day","trump_fed","med","BTC new ATH >123.2k on 13 Aug",FX_AUG13)
ev("2025-08-14","","US","Bessent (Fox Business): US will not buy BTC for Strategic Bitcoin Reserve; later says Treasury exploring budget-neutral routes","crypto_regulation","med","BTC fell with hot PPI same day (~117.7k)","https://decrypt.co/335246/treasury-secretary-bessent-u-s-not-purchasing-bitcoin")
ev("2025-08-15","","Russia/Ukraine","Trump-Putin summit in Anchorage ends without deal; Trump: 'great progress', no ceasefire","geopolitics_russia_ukraine","high","","https://abc7.com/post/trump-putin-meeting-leaders-meet-alaska-high-stakes-summit-russia-ukraine-war/17543904/")
ev("2025-08-18","","Russia/Ukraine","Zelensky and European leaders meet Trump at White House; US to back security guarantees; Trump phones Putin","geopolitics_russia_ukraine","med","","https://www.ksat.com/news/politics/2025/08/18/zelenskyy-brings-europes-top-leaders-with-him-to-meet-trump-on-ending-russias-war/")
ev("2025-08-22","","Middle East","IPC confirms famine in Gaza City (first in Middle East); Israel rejects","geopolitics_mideast","low","","https://aljazeera.com/news/2025/8/22/what-has-led-to-a-famine-being-confirmed-in-gaza")
ev("2025-08-24","","Crypto","Whale sells ~24,000 BTC (~$2.7B) Sunday afternoon US; BTC -3.74% in <10 min; $623M liquidations (Forklog: sales spread over days)","crypto_market","high","",WHALE)
ev("2025-08-25","","US","Trump announces removal of Fed Governor Lisa Cook 'for cause' via Truth Social letter (Monday night); Cook: 'I will not resign'","trump_fed","high","","https://www.fox35orlando.com/news/trump-says-hes-firing-fed-governor-lisa-cook")
ev("2025-08-29","","US","Federal Circuit (en banc, 7-4) rules IEEPA reciprocal/trafficking tariffs unlawful; tariffs stay in place pending Supreme Court (govt has until 14 Oct)","trade_tariffs","high","V.O.S. Selections v. Trump, No. 25-1812","https://www.cassidylevy.com/?p=2661")
ev("2025-09-07","","Global","OPEC+ eight countries agree 137 kb/d adjustment for October (virtual; no time on page)","energy_oil","med","137 kb/d; next meeting 5 Oct","https://opec.org/pr-detail/243573-07-september-2025.html")
ev("2025-09-09","","Middle East","Israel strikes Hamas leaders in Doha, Qatar (Tuesday morning); Trump 'not thrilled', assures Qatar","geopolitics_mideast","high","","https://www.cbsnews.com/amp/news/israel-attack-doha-qatar-hamas-leadership")
ev("2025-09-10","","Russia/Ukraine","Russian drones enter Polish airspace during mass strike on Ukraine; Polish/NATO jets shoot some down; Poland invokes Article 4","geopolitics_russia_ukraine","high","","https://www.npr.org/2025/09/10/nx-s1-5537110/nato-shoots-down-russian-drones-over-poland")
ev("2025-09-15","","US","Senate confirms Stephen Miran to Fed Board (48-47); DC Circuit lets Cook stay in post","trump_fed","med","","https://www.centralbanking.com/central-banks/governance/7973693/senate-confirms-miran-while-court-allows-cook-to-stay")
ev("2025-09-19","","China/US","Trump-Xi phone call: progress on TikTok, plan to meet at APEC","trade_tariffs","med","","https://www.kpbs.org/news/international/2025/09/19/trump-says-talk-with-chinas-xi-yielded-progress-including-on-tiktok")
ev("2025-09-19","","US","House passes stopgap funding bill 217-212 (to 21 Nov); Senate did not pass it per a partisan press release; shutdown deadline 12:01 am 1 Oct","us_fiscal","med","","https://spacepolicyonline.com/news/shutdown-showdown-september-2025-the-state-of-play-10-days-out/")
ev("2025-09-19","","Europe","Three Russian MiG-31s violate Estonian airspace ~12 min; Estonia requests NATO Article 4","geopolitics_russia_ukraine","med","","https://news.err.ee/1609806488/estonia-requests-nato-article-4-discussions-following-russian-airspace-violations")
ev("2025-09-25","","Crypto","BTC spot ETFs -$258M, ETH ETFs -$251M; ~$1B 24h liquidations; BTC touches 108.65k ahead of core PCE","crypto_market","med","",BLOCK_SEP25)

# ---- price helpers
px = {}
with open(SRC) as f:
    for r in csv.DictReader(f):
        px[int(r["ts_utc_epoch"])] = float(r["close"])
tmax = max(px)
def at(ts):
    for k in range(0, 180, 60):  # nearest earlier minute within 3 min
        if ts - k in px: return px[ts - k]
    return None
def pct24(date, time):
    h, m = (time or "00:00").split(":")
    t = int(dt.datetime.strptime(date, "%Y-%m-%d").replace(hour=int(h), minute=int(m), tzinfo=UTC).timestamp())
    a, b = at(t), at(t + 86400)
    if a is None or b is None or t + 86400 > tmax: return ""
    return f"{(b - a) / a * 100:.2f}"

# ---- merge causes into btc_big_moves_2025.csv
with open(BASE) as f:
    base = [r for r in csv.reader(f)]
hdr = base[0][:9]; rows = base[1:]
for r in rows: del r[9:]
ext = ["cause","region","category","trigger_time_utc","source_url","verified","explained","note"]
out = []; missing = []
tops_d, tops_h = [], []
for r in rows:
    key = (r[0], r[1]); c = CAUSES.get(key)
    if c is None: missing.append(key); c = C("unexplained","","","","","N","N","not researched")
    out.append(r + list(c))
    ts = int(dt.datetime.strptime(r[1], "%Y-%m-%d %H:%M").replace(tzinfo=UTC).timestamp())
    (tops_d if r[0] == "daily" else tops_h).append((r[1][:10], ts))
with open(BASE, "w", newline="") as f:
    w = csv.writer(f); w.writerow(hdr + ext); w.writerows(out)
print("big moves rows", len(out), "missing causes", missing)
for kind in ("daily","hourly"):
    sub = [o for o in out if o[0] == kind]
    cnt = {k: sum(1 for o in sub if o[-2] == k) for k in "YDCN"}
    print(kind, len(sub), "explained codes", cnt, "verified Y", sum(1 for o in sub if o[-3] == "Y"))

# ---- extra events
top_days = {d for d, _ in tops_d}
def in_top(date, time):
    if date in top_days: return "Y"
    if time:
        h, m = time.split(":")
        t = int(dt.datetime.strptime(date, "%Y-%m-%d").replace(hour=int(h), minute=int(m), tzinfo=UTC).timestamp())
        if any(b - 3600 <= t < b + 7200 for _, b in tops_h): return "Y"
    return "N"
with open(EXTRA, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["date_utc","time_utc","region","event","category","impact","actual_vs_expected_if_known","source_url","verified","btc_move_pct_24h","in_top_moves"])
    for e in sorted(E):
        w.writerow(list(e) + [pct24(e[0], e[1]), in_top(e[0], e[1])])
print("extra events", len(E))
