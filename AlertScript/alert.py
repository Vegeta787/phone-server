import firebase_admin
import schedule
import time
import pandas as pd
import pandas_ta as ta
import builtins
import json
import requests
import traceback
from fyers_apiv3 import fyersModel
from firebase_admin import credentials, firestore, messaging
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo


Gold_Sym = "GOLDPETAL27JANFUT"
client_id = "4ZSQW7U8HP-100"

with open('./telegram.json') as f:
    _tg = json.load(f)
TG_URL = f"https://api.telegram.org/bot{_tg['token']}/sendMessage"
TG_CHAT_ID = _tg['chat_id']
SKIP_TELEGRAM = ()   # line prefixes to keep out of Telegram, e.g. ("Markets closed",)

def print(*args, **kwargs):
    builtins.print(*args, **kwargs)
    text = " ".join(str(a) for a in args)
    if text.startswith(SKIP_TELEGRAM):
        return
    try:
        requests.post(TG_URL, data={"chat_id": TG_CHAT_ID, "text": text[:4000]}, timeout=10)
    except Exception as e:
        builtins.print(f"Telegram send failed: {type(e).__name__}")


fyers = None
current_token = None

IST = ZoneInfo("Asia/Kolkata")
NIFTY_HOURS = (dtime(9, 15), dtime(15, 30))
GOLD_HOURS = (dtime(9, 0), dtime(23, 30))

def is_open(hours):
    now = datetime.now(IST)
    if now.weekday() >= 5:      # Saturday / Sunday
        return False
    return hours[0] <= now.time() < hours[1]

# Reuse the default app if this cell has already run.
try:
    app = firebase_admin.get_app()
except ValueError:
    cred = credentials.Certificate('./tradealert-2099f-firebase-adminsdk-fbsvc-8483b5aba2.json')
    app = firebase_admin.initialize_app(cred)

Signal_flip_message = messaging.Message(
    data={
        "caller_name": "Trading Alert"
    },
    fid='eO7egVH4TDm7nXxDF-8fAb',
    android=messaging.AndroidConfig(priority='high')
)

Error_message = messaging.Message(
    data={
        "caller_name": "Script Failure Alert"
    },
    fid='eO7egVH4TDm7nXxDF-8fAb',
    android=messaging.AndroidConfig(priority='high')
)

db = firestore.client()


def safe_send(msg, label="notification"):
    """Send an FCM message without ever raising. Returns True on success."""
    try:
        messaging.send(msg)
        return True
    except messaging.UnregisteredError:
        # 404 / NotRegistered: the device ID in the message is no longer valid.
        print(f"FCM {label} failed: device ID is not registered anymore, update it in the script")
    except Exception as e:
        print(f"FCM {label} failed: {type(e).__name__}: {e}")
    return False


def get_token():
    snap = db.collection("users").document("fyers").get()
    return snap.to_dict().get("apiKey") if snap.exists else None

def get_fyers():
    """Return a Fyers client built from the latest token in Firestore."""
    global fyers, current_token
    token = get_token()
    if not token:
        raise RuntimeError("No access_token found in Firestore")
    if token != current_token:
        fyers = fyersModel.FyersModel(
            client_id=client_id, is_async=False, token=token, log_path=""
        )
        current_token = token
        print(f"Fyers client rebuilt at {datetime.now(IST)}")
    return fyers

RETRY_WAITS = (5, 20)   # seconds to wait before the 2nd and 3rd attempt
RATE_LIMIT_CODES = (-360, -429)
AUTH_ERROR_CODES = (-8, -15, -16, -17)
NO_RETRY_CODES = RATE_LIMIT_CODES + AUTH_ERROR_CODES   # retrying cannot fix these

def fetch_candles(client, data):
    last = None
    for attempt in range(len(RETRY_WAITS) + 1):
        res = client.history(data=data)
        if res.get("s") == "ok" and "candles" in res:
            return res["candles"]
        last = res
        if res.get("code") in NO_RETRY_CODES:
            break
        if attempt < len(RETRY_WAITS):
            print(f"{data['symbol']} fetch failed ({res.get('code')}), retrying")
            time.sleep(RETRY_WAITS[attempt])
    raise RuntimeError(f"Fyers history failed for {data['symbol']}: {last}")

def job():
    nifty_open = is_open(NIFTY_HOURS)
    gold_open = is_open(GOLD_HOURS)
    if not (nifty_open or gold_open):
        print(f"Markets closed at: {datetime.now(IST)}")
        return

    now = int(time.time())
    ten_days_ago = now - 10 * 86400

    Nifty_Signal_Flip = False
    Gold_Signal_Flip = False

    try:
        client = get_fyers()

        if nifty_open:
            Nifty_data = {
                "symbol":"NSE:NIFTY50-INDEX",
                "resolution":"60",
                "date_format":"0",
                "range_from":ten_days_ago,
                "range_to":now,
                "cont_flag":"1"
            }
            Nifty_candles = fetch_candles(client, Nifty_data)
            Nifty_df = pd.DataFrame(Nifty_candles, columns=['Epoch', 'Open', 'High', 'Low', 'Close', 'Vol'])
            Nifty_df["TimeStamp"] = (pd.to_datetime(Nifty_df["Epoch"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata"))
            Nifty_df.drop_duplicates(inplace=True)
            Nifty_df.ta.supertrend(high='High', low='Low', close='Close', length=10, multiplier=3, append=True)
            Nifty_Signal_Flip = Nifty_df.iloc[-1]['SUPERTd_10_3'].item() != Nifty_df.iloc[-2]['SUPERTd_10_3'].item()

        time.sleep(2)

        if gold_open:
            Gold_data = {
                "symbol":f"MCX:{Gold_Sym}",
                "resolution":"60",
                "date_format":"0",
                "range_from":ten_days_ago,
                "range_to":now,
                "cont_flag":"1"
            }
            Gold_candles = fetch_candles(client, Gold_data)
            Gold_df = pd.DataFrame(Gold_candles, columns=['Epoch', 'Open', 'High', 'Low', 'Close', 'Vol'])
            Gold_df["TimeStamp"] = (pd.to_datetime(Gold_df["Epoch"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata"))
            Gold_df.drop_duplicates(inplace=True)
            Gold_df.ta.supertrend(high='High', low='Low', close='Close', length=10, multiplier=3, append=True)
            Gold_Signal_Flip = Gold_df.iloc[-1]['SUPERTd_10_3'].item() != Gold_df.iloc[-2]['SUPERTd_10_3'].item()

        if Nifty_Signal_Flip or Gold_Signal_Flip:
            print(f"Signal Fliped at: {datetime.now(IST)}")
            safe_send(Signal_flip_message, "signal flip alert")
            print('Successfully sent Alert for Signal Flip')
        else:
            print(f"Nothing at: {datetime.now(IST)}")

    except Exception as e:
        print(f"Job failed at {datetime.now(IST)}: {e}")
        safe_send(Error_message, "job failure alert")
        print('Successfully sent message for Job Failure')


schedule.clear()

schedule.every().hour.at(":00").do(job)
schedule.every().hour.at(":10").do(job)
schedule.every().hour.at(":20").do(job)
schedule.every().hour.at(":30").do(job)
schedule.every().hour.at(":40").do(job)
schedule.every().hour.at(":50").do(job)

print(f"Script started at {datetime.now(IST)}")

# Keep the scheduler alive no matter what a single run does.
while True:
    try:
        schedule.run_pending()
    except Exception:
        print("Scheduler error (continuing):\n" + traceback.format_exc())
    time.sleep(2)