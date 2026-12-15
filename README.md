# phone-server

Two small Python programs that run 24/7 on an old Android phone (Xiaomi Redmi 7, /e/OS) using Termux and a Debian proot:

- **AlertScript**: watches Nifty 50 and MCX Gold Petal for Supertrend flips and sends a push notification.
- **FlaskApp**: a password-protected page that logs in to Fyers once a day and saves the access token where the alert script can read it.

```
phone-server/
├── AlertScript/alert.py              # the alert script
├── FlaskApp/app.py                   # the token page and the option calendar
├── FlaskApp/templates/calendar.html  # the option calendar page
├── restart.sh                        # restarts both programs in tmux (see "Quick restart")
├── requirements.txt                  # Python packages (shared environment)
└── .gitignore                        # keeps *.json, .env, venv/ out of git
```

## How it works

### AlertScript (`AlertScript/alert.py`)

- Runs every 10 minutes (at :00, :10, :20, :30, :40, :50).
- Checks each market only while it is open, Monday to Friday, in IST:
  - Nifty 50: 09:15 to 15:30
  - MCX Gold Petal: 09:00 to 23:30 (change to 23:55 when MCX moves to its summer hours)
- Fetches the last 10 days of 60-minute candles from Fyers and computes Supertrend (length 10, multiplier 3).
- If the direction differs between the last two candles, it sends a Firebase push ("Trading Alert"). The candle still forming counts, and repeat alerts every 10 minutes are intentional.
- A failed Fyers fetch is retried up to 3 times (waits of 5 and 20 seconds). If it still fails, a "Script Failure Alert" push is sent.
- Some errors are **not** retried, because retrying cannot fix them: rate-limit errors (`-360`, `-429`) and token errors (`-8`, `-15`, `-16`, `-17`). They fail straight away and raise the failure alert.
- Every printed line is also sent to Telegram. If the Firebase push itself fails, the script stops, and the traceback is sent to Telegram.
- It reads the Fyers access token from Firestore, document `users/fyers`, field `apiKey`, on every run.

### FlaskApp (`FlaskApp/app.py`)

- Home page asks for a password, then shows whether a token was saved today.
- "Log in with Fyers" sends you to Fyers. After you sign in, Fyers redirects to `/callback`, and the app exchanges the code for an access token.
- The token is saved to Firestore (`users/fyers`, fields `apiKey` and `updated_at`) and shown in a box with a copy button.
- Fyers tokens are daily, and the refresh-token endpoint is disabled, so this login is needed **every morning before 09:00 IST**.

## Files that are not in the repo

These are git-ignored. Create them on the phone (copy with `scp` or use `nano`). Never commit them.

| File | Contents |
|---|---|
| `AlertScript/<firebase-key>.json` | Firebase service-account key. The filename is set in `alert.py`. |
| `AlertScript/telegram.json` | `{"token": "<bot token>", "chat_id": "<chat id>"}` |
| `FlaskApp/config.json` | `client_id`, `secret_key`, `redirect_uri`, `password`, `flask_secret`, `firebase_key` (path to the key file, e.g. `../AlertScript/<firebase-key>.json`) |

`redirect_uri` must be `http://<phone-ip>:5000/callback` and must match the redirect URI in the Fyers API dashboard exactly. Give the phone a fixed IP in your router.

## One-time phone setup

1. Install Termux and set up SSH from your laptop (host alias `termux`).
2. Install Debian: `pkg install proot-distro`, then `proot-distro install debian`.
3. Clone the repo in Termux: `git clone https://github.com/Vegeta787/phone-server.git ~/phone-server`
4. Inside Debian, create the shared environment and install packages:
   ```
   proot-distro login debian --bind ~/phone-server:/root/phone-server
   python3 -m venv /root/venvs/main
   source /root/venvs/main/bin/activate
   pip install -r /root/phone-server/requirements.txt
   ```
5. Copy the three git-ignored files above into place.
6. Keep the phone alive: run `termux-wake-lock`, limit charging (for example to 70%), and run `adb shell dumpsys deviceidle disable all` from a laptop with USB debugging on (this resets on reboot).

## Running

### Quick restart

`restart.sh` restarts both programs in their tmux sessions (`alert` and `flask`). Set up a short command for it once, in Termux:

```
printf '#!/data/data/com.termux/files/usr/bin/bash\nexec bash ~/phone-server/restart.sh "$@"\n' > /data/data/com.termux/files/usr/bin/restart
chmod +x /data/data/com.termux/files/usr/bin/restart
```

Then, after `ssh termux`:

```
restart          # restart both
restart pull     # git pull first, then restart both
```

It stops the old sessions and any leftover processes, starts both again, waits 10 seconds, and prints `running` or `NOT RUNNING` for each. If a script stops, its session stays open on a Debian shell so you can `tmux attach -t alert` (or `flask`) and read the error. It does not start anything after a phone reboot, and it does not log in to Fyers.

### By hand

Each program runs in its own tmux session. Detach with `Ctrl+b`, then `d`.

**Alert script**
```
tmux new -s alert        # or: tmux attach -t alert
proot-distro login debian --bind ~/phone-server:/root/phone-server
source /root/venvs/main/bin/activate
cd /root/phone-server/AlertScript
python alert.py
```

**Flask app**
```
tmux new -s flask        # or: tmux attach -t flask
proot-distro login debian --bind ~/phone-server:/root/phone-server
source /root/venvs/main/bin/activate
cd /root/phone-server/FlaskApp
python app.py
```

Check what is running (in Termux):
```
tmux ls
pgrep -af alert.py
```

Nothing restarts automatically. After a phone reboot or a crash, start the sessions again.

## Updating

1. On the laptop: edit, then `git add`, `git commit`, `git push`. Run `git status` first and make sure no `.json` file is listed.
2. On the phone: `cd ~/phone-server && git pull`.
3. Restart: run `restart` (or `restart pull` to do steps 2 and 3 together), or attach to the session, press `Ctrl+C`, and start the program again by hand.

## Routine tasks

- **Every trading morning, before 09:00 IST:** open `http://<phone-ip>:5000`, enter the password, and log in with Fyers. Look for "Token saved".
- **Before the end of each month:** change `Gold_Sym` in `alert.py` to the next month's contract. The format is `GOLDPETAL27JANFUT` (two-digit year, three-letter month). Gold Petal expires on the last working day of the month, and liquidity moves to the next contract before then.

## Troubleshooting

| Message | Meaning |
|---|---|
| `Markets closed at: ...` | Normal outside market hours. |
| `... fetch failed (...), retrying` | A temporary Fyers error. It retries on its own. |
| `Job failed ...: Fyers history failed ...` | All 3 attempts failed. If the message mentions the token, log in again on the Flask page. |
| `Fyers history failed ... code -360` (or `-429`) | Fyers rate limit. It is not retried, and the next run is 10 minutes later. Check that nothing else is using your Fyers app, such as another script or an old copy running on your laptop. |
| `Fyers history failed ... code -8`, `-15`, `-16` or `-17` | The token is expired or invalid. Log in on the Flask page. |
| `Could not load the option calendar` | Usually no token saved yet, or the token has expired. Log in on the home page and try again. The message shows the Fyers reason. |
| `No access_token found in Firestore` | `users/fyers` has no token yet. Log in on the Flask page. |
| `Login not verified` on the Flask page | You opened the app at a different address than the `redirect_uri` host. Use `http://<phone-ip>:5000`, not `127.0.0.1`. |
| `Script crashed: ...` | The script stopped. Read the traceback on Telegram, fix it, and start the script again. |
| Printed times look wrong | Timestamps use IST. If they don't, check that `tzdata` is installed. |

## Security notes

- The repo is public. Never commit `*.json` files, `.env`, tokens, passwords or the Fyers secret key. Check `git status` before every commit.
- If a key is ever committed, treat it as leaked: revoke it in its console and create a new one. Deleting it in a later commit does not remove it from history.
- Set Firestore rules to deny all client access. The phone uses the Admin SDK, which ignores the rules.
- The Flask app listens on the whole local network, so keep its password strong and leave `debug=False`.