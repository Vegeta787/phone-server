import json
import os
import secrets
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import firebase_admin
import pandas as pd
from firebase_admin import credentials, firestore
from flask import (Flask, redirect, render_template, render_template_string,
                   request, session, url_for)
from fyers_apiv3 import fyersModel

IST = ZoneInfo("Asia/Kolkata")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# config.json is git-ignored. Keys: client_id, secret_key, redirect_uri,
# password, flask_secret, firebase_key (path relative to this folder).
with open(os.path.join(BASE_DIR, "config.json")) as f:
    cfg = json.load(f)

app = Flask(__name__)
app.secret_key = cfg["flask_secret"]

try:
    firebase_admin.get_app()
except ValueError:
    cred = credentials.Certificate(os.path.join(BASE_DIR, cfg["firebase_key"]))
    firebase_admin.initialize_app(cred)

db = firestore.client()
# alert.py reads the "apiKey" field of this one document.
token_doc = db.collection("users").document("fyers")

fyers = None
current_token = None


def get_fyers():
    """Fyers client built from the token saved in Firestore (rebuilt when it changes)."""
    global fyers, current_token
    snap = token_doc.get()
    token = snap.to_dict().get("apiKey") if snap.exists else None
    if not token:
        raise RuntimeError("No token saved yet. Log in with Fyers first.")
    if token != current_token:
        fyers = fyersModel.FyersModel(
            client_id=cfg["client_id"], is_async=False, token=token, log_path=""
        )
        current_token = token
    return fyers


def optionchain(client, expiry=""):
    res = client.optionchain(data={
        "symbol": "NSE:NIFTY50-INDEX",
        "strikecount": 1,
        "timestamp": expiry,
        "greeks": "0",
    })
    if res.get("s") != "ok":
        raise RuntimeError(f"Fyers option chain failed: {res.get('message', res)}")
    return res


def ltp_for(df, strike, option_type):
    """Last price of one option, or None if that strike/type is not in the chain."""
    if df.empty or not {"strike_price", "option_type", "ltp"} <= set(df.columns):
        return None
    match = df.loc[(df["strike_price"] == strike) & (df["option_type"] == option_type), "ltp"]
    return match.iloc[0] if len(match) else None


def build_option_table(client, limit=7):
    """At-the-money call and put prices for the next `limit` Nifty expiries, as JSON."""
    time.sleep(2)
    response = optionchain(client)
    underlying_price = response["data"]["optionsChain"][0]["ltp"]
    atm_strike = round(underlying_price / 100) * 100

    rows = []
    for exp in response["data"]["expiryData"][:limit]:
        time.sleep(2)
        chain = optionchain(client, exp["expiry"])["data"]["optionsChain"]
        df = pd.DataFrame(chain)
        ce = ltp_for(df, atm_strike, "CE")
        pe = ltp_for(df, atm_strike, "PE")
        if ce is None or pe is None:
            print(f"Option calendar: no {atm_strike} row for {exp['date']} "
                  f"(CE found: {ce is not None}, PE found: {pe is not None})")
        rows.append({
            "Exp Date": exp["date"],
            "strikePrice": atm_strike,
            "CE_lastPrice": ce,
            "PE_lastPrice": pe,
        })
    columns = ["Exp Date", "strikePrice", "CE_lastPrice", "PE_lastPrice"]
    return pd.DataFrame(rows, columns=columns).to_json()


CACHE_SECONDS = 60
_cache = {"rows": None, "time": 0.0}
_cache_lock = threading.Lock()


def cached_option_table():
    """Return (table_json, fetched_at). Reuses the last result for CACHE_SECONDS.

    The lock is held while fetching, so simultaneous visitors wait for one
    fetch and share it instead of each calling Fyers.
    """
    with _cache_lock:
        if _cache["rows"] is None or time.time() - _cache["time"] >= CACHE_SECONDS:
            rows = build_option_table(get_fyers())
            _cache["rows"] = rows
            _cache["time"] = time.time()
        return _cache["rows"], _cache["time"]

TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Fyers token</title>
<style>
:root { color-scheme: light dark; --bg:#fbfbf9; --fg:#1d2321; --muted:#566059; --line:#cfd4cf;
        --accent:#1f5f4a; --on:#ffffff; --bad:#a32d2d; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#161a18; --fg:#e8ebe8; --muted:#a0aaa5; --line:#2f3733;
          --accent:#5bbf9a; --on:#10231b; --bad:#ef8c8c; }
}
body { margin:0; background:var(--bg); color:var(--fg);
       font:1rem/1.55 system-ui,-apple-system,"Segoe UI",sans-serif; }
main { max-width:26rem; margin:0 auto; padding:3rem 1.25rem; }
h1 { font-size:1.4rem; font-weight:650; margin:0 0 .5rem; }
p { margin:.25rem 0 1.25rem; color:var(--muted); }
p.status { color:var(--fg); }
p.error { color:var(--bad); }
form { display:flex; flex-direction:column; gap:.75rem; }
input { font:inherit; padding:.65rem .75rem; border:1px solid var(--line);
        border-radius:6px; background:transparent; color:inherit; }
textarea { font:.85rem/1.4 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; width:100%;
          box-sizing:border-box; padding:.65rem .75rem; border:1px solid var(--line);
          border-radius:6px; background:transparent; color:inherit; margin:0 0 .75rem; resize:vertical; }
.btn, button { font:inherit; font-weight:600; padding:.7rem 1rem; border:0; border-radius:6px;
               background:var(--accent); color:var(--on); cursor:pointer;
               text-align:center; text-decoration:none; display:inline-block; }
a.plain { color:var(--muted); }
:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }
</style>
</head>
<body>
<main>
{% if view == "password" %}
  <h1>Fyers token</h1>
  <p>Enter the password to continue.</p>
  {% if error %}<p class="error">{{ error }}</p>{% endif %}
  <form method="post" action="{{ url_for('home') }}">
    <input type="password" name="password" autocomplete="current-password" autofocus required>
    <button type="submit">Continue</button>
  </form>
{% elif view == "home" %}
  <h1>Fyers token</h1>
  <p class="status">{{ status }}</p>
  <a class="btn" href="{{ url_for('login') }}">Log in with Fyers</a>
  <p style="margin-top:1.5rem"><a class="plain" href="{{ url_for('calendar') }}">Open the option calendar</a></p>
{% else %}
  <h1>{{ title }}</h1>
  <p class="{{ 'status' if ok else 'error' }}">{{ message }}</p>
  {% if token %}
  <textarea id="token" rows="4" readonly>{{ token }}</textarea>
  <button type="button" id="copy">Copy token</button>
  <p id="copied" role="status"></p>
  <script>
  document.getElementById("copy").addEventListener("click", async function () {
    var box = document.getElementById("token");
    var note = document.getElementById("copied");
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(box.value);
      } else {
        box.select();
        if (!document.execCommand("copy")) { throw new Error("copy failed"); }
      }
      note.textContent = "Copied.";
    } catch (e) {
      note.textContent = "Could not copy. Select the text and copy it by hand.";
    }
  });
  </script>
  {% endif %}
  <a class="plain" href="{{ url_for('home') }}">Back</a>
{% endif %}
</main>
</body>
</html>"""


def logged_in():
    return session.get("ok") is True


def result(ok, title, message, token=None):
    return render_template_string(TEMPLATE, view="result", ok=ok, title=title,
                                  message=message, token=token)


def token_status():
    snap = token_doc.get()
    saved = snap.to_dict().get("updated_at") if snap.exists else None
    if not saved:
        return "No token saved yet."
    saved_at = datetime.fromisoformat(saved)
    when = saved_at.strftime("%d %b %Y, %H:%M")
    if saved_at.date() == datetime.now(IST).date():
        return f"Token saved today at {saved_at.strftime('%H:%M')}."
    return f"No token saved today. The last one was saved on {when}."


@app.route("/", methods=["GET", "POST"])
def home():
    error = None
    if request.method == "POST":
        if secrets.compare_digest(request.form.get("password", ""), cfg["password"]):
            session["ok"] = True
            return redirect(url_for("home"))
        error = "Wrong password."
    if not logged_in():
        return render_template_string(TEMPLATE, view="password", error=error)
    return render_template_string(TEMPLATE, view="home", status=token_status())


def new_fyers_session(state):
    return fyersModel.SessionModel(
        client_id=cfg["client_id"],
        secret_key=cfg["secret_key"],
        redirect_uri=cfg["redirect_uri"],
        response_type="code",
        grant_type="authorization_code",
        state=state,
    )


@app.route("/login")
def login():
    if not logged_in():
        return redirect(url_for("home"))
    state = secrets.token_urlsafe(16)
    session["state"] = state
    return redirect(new_fyers_session(state).generate_authcode())


@app.route("/callback")
def callback():
    if not logged_in():
        return redirect(url_for("home"))

    expected = session.pop("state", None)
    if not expected or request.args.get("state") != expected:
        return result(False, "Login not verified",
                      "This login did not start from this page. Start again from the home page.")

    auth_code = request.args.get("auth_code")
    if not auth_code:
        return result(False, "Login failed",
                      request.args.get("message") or "Fyers did not return a login code.")

    try:
        fy = new_fyers_session(expected)
        fy.set_token(auth_code)
        resp = fy.generate_token()
        if resp.get("s") != "ok" or not resp.get("access_token"):
            return result(False, "Fyers refused the code",
                          str(resp.get("message", "Unknown error")) + ". Start the login again.")
        token_doc.set({
            "apiKey": resp["access_token"],
            "updated_at": datetime.now(IST).isoformat(),
        })
    except Exception as e:
        print(f"Token save failed: {type(e).__name__}: {e}")
        return result(False, "Could not save the token", f"{type(e).__name__}. Check the server log.")

    return result(True, "Token saved",
                  "The alert script will pick it up within 10 minutes.",
                  token=resp["access_token"])


@app.route("/calendar")
def calendar():
    if not logged_in():
        return redirect(url_for("home"))
    try:
        rows, fetched_at = cached_option_table()
    except Exception as e:
        print(f"Option calendar failed: {type(e).__name__}: {e}")
        return result(False, "Could not load the option calendar", str(e))
    updated = datetime.fromtimestamp(fetched_at, IST).strftime("%H:%M:%S")
    return render_template("calendar.html", rows=rows, updated=updated)


if __name__ == "__main__":
    # Flask's built-in server. Keep debug=False: debug mode exposes a console
    # that can run code, and this app is reachable from the whole network.
    app.run(host="0.0.0.0", port=5000, debug=False)